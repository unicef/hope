from django.core.files.base import ContentFile, File
from django.core.files.storage import default_storage
import pytest
from pytest_mock import MockerFixture

from extras.test_utils.factories.household import IndividualFactory
from extras.test_utils.factories.payment import (
    AccountAttachmentFactory,
    AccountFactory,
    AccountTypeFactory,
    DeliveryMechanismFactory,
)
from hope.models import AccountAttachment, AccountType, Individual
from hope.one_time_scripts.migrate_id_wallet_images_to_account_attachments import (
    migrate_id_wallet_images_to_account_attachments,
    rollback_id_wallet_images_migration,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("mock_elasticsearch")]


@pytest.fixture
def wallet_account_type() -> AccountType:
    account_type = AccountTypeFactory(key="mobile")
    DeliveryMechanismFactory(code="transfer_to_digital_wallet", account_type=account_type)
    return account_type


@pytest.fixture
def isolated_storage(settings, tmp_path) -> None:
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path)},
        },
    }


@pytest.fixture
def stored_image() -> str:
    return default_storage.save("id_wallet.jpg", ContentFile(b"id-wallet-image"))


def test_flex_image_copied_to_attachment_on_wallet_account(wallet_account_type: AccountType, stored_image: str) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image, "other_i_f": "keep"})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    attachment = AccountAttachment.objects.get(account=account)
    individual.refresh_from_db()
    assert attachment.title == "ID and wallet image"
    assert attachment.extra is True
    assert default_storage.exists(attachment.file.name)
    assert attachment.file.read() == b"id-wallet-image"
    assert default_storage.exists(stored_image)
    assert individual.flex_fields == {"other_i_f": "keep"}


def test_existing_wallet_number_attachment_kept_next_to_id_wallet_image(
    wallet_account_type: AccountType, stored_image: str
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    wallet_number_image = AccountAttachmentFactory(account=account, title="Wallet number image")

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    wallet_number_image.refresh_from_db()
    id_wallet_image = AccountAttachment.objects.get(account=account, title="ID and wallet image")
    assert AccountAttachment.objects.filter(account=account).count() == 2
    assert wallet_number_image.extra is False
    assert id_wallet_image.extra is True


def test_flex_field_untouched_when_individual_has_no_wallet_account(
    wallet_account_type: AccountType, stored_image: str
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert not AccountAttachment.objects.exists()
    assert individual.flex_fields == {"id_wallet_image_i_f": stored_image}


def test_individual_with_unrelated_account_type_is_skipped(wallet_account_type: AccountType, stored_image: str) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    AccountFactory(individual=individual, account_type=AccountTypeFactory(key="bank"))

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert not AccountAttachment.objects.exists()
    assert individual.flex_fields == {"id_wallet_image_i_f": stored_image}


def test_rerun_does_not_duplicate_attachments(wallet_account_type: AccountType, stored_image: str) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)

    migrate_id_wallet_images_to_account_attachments(dry_run=False)
    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    assert AccountAttachment.objects.filter(account=account).count() == 1


def test_missing_source_file_leaves_flex_field_in_place(wallet_account_type: AccountType) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": "gone.jpg"})
    AccountFactory(individual=individual, account_type=wallet_account_type)

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert not AccountAttachment.objects.exists()
    assert individual.flex_fields == {"id_wallet_image_i_f": "gone.jpg"}


def test_pending_individual_is_migrated(wallet_account_type: AccountType, stored_image: str) -> None:
    individual = IndividualFactory(
        flex_fields={"id_wallet_image_i_f": stored_image}, rdi_merge_status=Individual.PENDING
    )
    account = AccountFactory(
        individual=individual, account_type=wallet_account_type, rdi_merge_status=Individual.PENDING
    )

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert AccountAttachment.objects.filter(account=account).exists()
    assert individual.flex_fields == {}


def test_one_failing_record_does_not_stop_the_run(wallet_account_type: AccountType, stored_image: str) -> None:
    failing_individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    failing_account = AccountFactory(individual=failing_individual, account_type=wallet_account_type)
    AccountAttachmentFactory.create_batch(AccountAttachment.FILE_LIMIT, account=failing_account, title="other")
    healthy_individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    healthy_account = AccountFactory(individual=healthy_individual, account_type=wallet_account_type)

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    failing_individual.refresh_from_db()
    healthy_individual.refresh_from_db()
    assert failing_individual.flex_fields == {"id_wallet_image_i_f": stored_image}
    assert healthy_individual.flex_fields == {}
    assert AccountAttachment.objects.get(account=healthy_account).title == "ID and wallet image"


def test_failed_attachment_creation_removes_the_copied_file(
    isolated_storage: None, wallet_account_type: AccountType, stored_image: str
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    AccountAttachmentFactory.create_batch(AccountAttachment.FILE_LIMIT, account=account, title="other")
    program = individual.program
    attachment_dir = (
        f"{program.start_date.year}/ba/{individual.business_area_id}/programs/{program.pk}"
        f"/individuals/{individual.pk}/accounts/{account.pk}"
    )
    names_before = set(default_storage.listdir(attachment_dir)[1])

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert individual.flex_fields == {"id_wallet_image_i_f": stored_image}
    assert default_storage.exists(stored_image)
    assert set(default_storage.listdir(attachment_dir)[1]) == names_before


def test_flex_change_saved_during_the_copy_is_kept(
    wallet_account_type: AccountType, stored_image: str, mocker: MockerFixture
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image, "other_i_f": "old"})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    open_file = default_storage.open

    def open_after_concurrent_update(name: str) -> File:
        Individual.all_objects.filter(pk=individual.pk).update(
            flex_fields={"id_wallet_image_i_f": stored_image, "other_i_f": "new"}
        )
        return open_file(name)

    mocker.patch.object(default_storage, "open", side_effect=open_after_concurrent_update)

    migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert AccountAttachment.objects.filter(account=account).count() == 1
    assert individual.flex_fields == {"other_i_f": "new"}


def test_image_replaced_during_the_copy_is_not_migrated(
    wallet_account_type: AccountType, stored_image: str, mocker: MockerFixture, capsys: pytest.CaptureFixture
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    AccountFactory(individual=individual, account_type=wallet_account_type)
    open_file = default_storage.open

    def open_after_concurrent_update(name: str) -> File:
        Individual.all_objects.filter(pk=individual.pk).update(flex_fields={"id_wallet_image_i_f": "newer.jpg"})
        return open_file(name)

    mocker.patch.object(default_storage, "open", side_effect=open_after_concurrent_update)

    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert rows == []
    assert not AccountAttachment.objects.exists()
    assert individual.flex_fields == {"id_wallet_image_i_f": "newer.jpg"}
    assert "Done. dry_run=False migrated=0 skipped=0 failed=1" in capsys.readouterr().out


@pytest.mark.django_db(transaction=True)
def test_cache_error_after_commit_keeps_the_copied_file_and_the_rollback_row(
    wallet_account_type: AccountType, stored_image: str, mocker: MockerFixture, capsys: pytest.CaptureFixture
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    mocker.patch("hope.api.caches.cache.incr", side_effect=ConnectionError("redis is down"))

    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)

    attachment = AccountAttachment.objects.get(account=account)
    individual.refresh_from_db()
    assert rows == [(str(individual.pk), str(attachment.pk), stored_image)]
    assert default_storage.exists(attachment.file.name)
    assert individual.flex_fields == {}
    assert f"[WARN] {individual.pk}: migrated, but a post-commit hook failed: redis is down" in capsys.readouterr().out


def test_dry_run_leaves_flex_field_and_creates_no_attachment(
    wallet_account_type: AccountType, stored_image: str, capsys: pytest.CaptureFixture
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)

    rows = migrate_id_wallet_images_to_account_attachments()

    individual.refresh_from_db()
    output = capsys.readouterr().out
    assert rows == []
    assert not AccountAttachment.objects.exists()
    assert individual.flex_fields == {"id_wallet_image_i_f": stored_image}
    assert f"[DRY RUN] {individual.pk}: would move '{stored_image}' to account {account.pk}" in output
    assert "Done. dry_run=True migrated=1 skipped=0 failed=0" in output


def test_dry_run_reports_record_that_would_fail_validation(
    wallet_account_type: AccountType, stored_image: str, capsys: pytest.CaptureFixture
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    AccountAttachmentFactory.create_batch(AccountAttachment.FILE_LIMIT, account=account, title="other")

    migrate_id_wallet_images_to_account_attachments()

    output = capsys.readouterr().out
    assert f"[DRY RUN][ERROR] {individual.pk}: '{stored_image}' would fail" in output
    assert "Done. dry_run=True migrated=0 skipped=0 failed=1" in output


def test_migration_returns_and_prints_rollback_row(
    wallet_account_type: AccountType, stored_image: str, capsys: pytest.CaptureFixture
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)

    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)

    attachment = AccountAttachment.objects.get(account=account)
    expected_row = (str(individual.pk), str(attachment.pk), stored_image)
    assert rows == [expected_row]
    assert f"[MIGRATED] {expected_row!r}" in capsys.readouterr().out


def test_rollback_restores_flex_field_and_deletes_attachment(
    isolated_storage: None, wallet_account_type: AccountType, stored_image: str
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image, "other_i_f": "keep"})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    wallet_number_image = AccountAttachmentFactory(account=account, title="Wallet number image")
    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)
    copied_name = AccountAttachment.objects.get(account=account, title="ID and wallet image").file.name

    rollback_id_wallet_images_migration(rows, dry_run=False)

    individual.refresh_from_db()
    assert individual.flex_fields == {"id_wallet_image_i_f": stored_image, "other_i_f": "keep"}
    assert list(AccountAttachment.objects.filter(account=account)) == [wallet_number_image]
    assert not default_storage.exists(copied_name)
    assert default_storage.exists(stored_image)


def test_rollback_dry_run_changes_nothing(
    wallet_account_type: AccountType, stored_image: str, capsys: pytest.CaptureFixture
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)

    rollback_id_wallet_images_migration(rows)

    individual.refresh_from_db()
    assert individual.flex_fields == {}
    assert AccountAttachment.objects.filter(account=account).count() == 1
    assert "Done. dry_run=True restored=1 skipped=0" in capsys.readouterr().out


def test_rollback_keeps_attachment_when_flex_field_already_set(
    wallet_account_type: AccountType, stored_image: str
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)
    individual.flex_fields = {"id_wallet_image_i_f": "newer.jpg"}
    individual.save(update_fields=["flex_fields"])

    rollback_id_wallet_images_migration(rows, dry_run=False)

    individual.refresh_from_db()
    assert individual.flex_fields == {"id_wallet_image_i_f": "newer.jpg"}
    assert AccountAttachment.objects.filter(account=account).count() == 1


def test_rollback_keeps_attachment_when_source_file_missing(
    isolated_storage: None, wallet_account_type: AccountType, stored_image: str
) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})
    account = AccountFactory(individual=individual, account_type=wallet_account_type)
    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)
    default_storage.delete(stored_image)

    rollback_id_wallet_images_migration(rows, dry_run=False)

    individual.refresh_from_db()
    assert individual.flex_fields == {}
    assert AccountAttachment.objects.filter(account=account).count() == 1


def test_rollback_skips_row_whose_attachment_does_not_exist(
    wallet_account_type: AccountType, stored_image: str, capsys: pytest.CaptureFixture
) -> None:
    individual = IndividualFactory(flex_fields={})

    rollback_id_wallet_images_migration([(str(individual.pk), "0", stored_image)], dry_run=False)

    individual.refresh_from_db()
    assert individual.flex_fields == {}
    assert "Done. dry_run=False restored=0 skipped=1" in capsys.readouterr().out


def test_nothing_migrated_when_digital_wallet_delivery_mechanism_missing(stored_image: str) -> None:
    individual = IndividualFactory(flex_fields={"id_wallet_image_i_f": stored_image})

    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)

    individual.refresh_from_db()
    assert rows == []
    assert individual.flex_fields == {"id_wallet_image_i_f": stored_image}

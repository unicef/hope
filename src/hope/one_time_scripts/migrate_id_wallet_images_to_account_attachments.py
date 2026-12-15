"""Move USDC ID and wallet images off Individual.flex_fields onto the wallet account.

Every ``id_wallet_image_i_f`` flex value is copied to an AccountAttachment on that individual's
digital wallet account, marked ``extra`` because the picture also shows the ID, and the flex key
is dropped. The copy is written through the model field, so it lands under the structured
``AccountAttachment.file`` upload path. The source file is left in storage; only the flex key is
removed.

Run from Django shell:
    from hope.one_time_scripts.migrate_id_wallet_images_to_account_attachments import (
        migrate_id_wallet_images_to_account_attachments,
        rollback_id_wallet_images_migration,
    )
    migrate_id_wallet_images_to_account_attachments()  # dry run: validates and prints, writes nothing
    rows = migrate_id_wallet_images_to_account_attachments(dry_run=False)

Every moved image is printed as a ``[MIGRATED] (individual id, attachment id, flex value)`` line and
returned in ``rows``. To undo, pass the rows back (or the tuples copied from the output):
    rollback_id_wallet_images_migration(rows)  # dry run
    rollback_id_wallet_images_migration(rows, dry_run=False)
"""

import os

from django.core.exceptions import ValidationError
from django.core.files.storage import default_storage
from django.db import transaction

from hope.models import Account, AccountAttachment, DeliveryMechanism, Individual

ID_WALLET_IMAGE_FIELD = "id_wallet_image_i_f"
ID_WALLET_IMAGE_TITLE = "ID and wallet image"
DIGITAL_WALLET_DELIVERY_MECHANISM_CODE = "transfer_to_digital_wallet"

MigratedRow = tuple[str, str, str]


def migrate_id_wallet_images_to_account_attachments(*, dry_run: bool = True) -> list[MigratedRow]:
    rows: list[MigratedRow] = []
    delivery_mechanism = DeliveryMechanism.objects.filter(code=DIGITAL_WALLET_DELIVERY_MECHANISM_CODE).first()
    if not delivery_mechanism or not delivery_mechanism.account_type_id:
        print(f"Delivery mechanism '{DIGITAL_WALLET_DELIVERY_MECHANISM_CODE}' has no account type.")
        return rows

    individuals = Individual.all_objects.filter(flex_fields__has_key=ID_WALLET_IMAGE_FIELD).only("id", "flex_fields")
    migrated = skipped = failed = 0

    for individual in individuals.iterator(chunk_size=500):
        source_name = individual.flex_fields.get(ID_WALLET_IMAGE_FIELD)
        account = Account.all_objects.filter(
            individual_id=individual.pk, account_type_id=delivery_mechanism.account_type_id
        ).first()

        if not account:
            print(f"[SKIP] {individual.pk}: no digital wallet account, flex field left untouched")
            skipped += 1
            continue
        if not source_name or not default_storage.exists(source_name):
            print(f"[SKIP] {individual.pk}: source file '{source_name}' missing from storage")
            skipped += 1
            continue
        if dry_run:
            try:
                AccountAttachment(account=account, title=ID_WALLET_IMAGE_TITLE, extra=True, file=source_name).clean()
            except ValidationError as e:
                print(f"[DRY RUN][ERROR] {individual.pk}: '{source_name}' would fail: {e}")
                failed += 1
                continue
            print(f"[DRY RUN] {individual.pk}: would move '{source_name}' to account {account.pk}")
            migrated += 1
            continue
        attachment = AccountAttachment(account=account, title=ID_WALLET_IMAGE_TITLE, extra=True)
        try:
            with default_storage.open(source_name) as source:
                # The field applies upload_to; save=False leaves the DB insert to the transaction below.
                attachment.file.save(os.path.basename(source_name), source, save=False)
            with transaction.atomic():
                # The row from the iterator was read when the run started; anything saved since would be lost.
                locked_individual = Individual.all_objects.select_for_update().get(pk=individual.pk)
                if locked_individual.flex_fields.get(ID_WALLET_IMAGE_FIELD) != source_name:
                    raise ValueError("flex field changed during the run")
                attachment.save()
                _drop_flex_field(locked_individual)
        except Exception as e:  # noqa: BLE001 - one bad record must not stop the run
            # on_commit hooks run after the commit, so an error does not always mean a rollback.
            if not AccountAttachment.objects.filter(pk=attachment.pk).exists():
                if copied_name := attachment.file.name:
                    default_storage.delete(copied_name)
                print(f"[ERROR] {individual.pk}: failed to migrate '{source_name}': {e}")
                failed += 1
                continue
            print(f"[WARN] {individual.pk}: migrated, but a post-commit hook failed: {e}")

        row = (str(individual.pk), str(attachment.pk), source_name)
        rows.append(row)
        print(f"[MIGRATED] {row!r}")
        migrated += 1

    print(f"Done. dry_run={dry_run} migrated={migrated} skipped={skipped} failed={failed}")
    return rows


def rollback_id_wallet_images_migration(rows: list[MigratedRow], *, dry_run: bool = True) -> None:
    restored = skipped = 0

    for individual_id, attachment_id, source_name in rows:
        attachment = AccountAttachment.objects.filter(
            pk=attachment_id, account__individual_id=individual_id, title=ID_WALLET_IMAGE_TITLE
        ).first()
        if not attachment:
            print(f"[SKIP] {individual_id}: attachment {attachment_id} not found")
            skipped += 1
            continue
        if Individual.all_objects.filter(pk=individual_id, flex_fields__has_key=ID_WALLET_IMAGE_FIELD).exists():
            print(f"[SKIP] {individual_id}: flex field already set, attachment {attachment_id} kept")
            skipped += 1
            continue
        if not default_storage.exists(source_name):
            print(f"[SKIP] {individual_id}: source file '{source_name}' missing, attachment {attachment_id} kept")
            skipped += 1
            continue
        if dry_run:
            print(f"[DRY RUN] {individual_id}: would restore '{source_name}' and delete attachment {attachment_id}")
            restored += 1
            continue

        with transaction.atomic():
            individual = Individual.all_objects.select_for_update().get(pk=individual_id)
            individual.flex_fields[ID_WALLET_IMAGE_FIELD] = source_name
            individual.save(update_fields=["flex_fields"])
            attachment.delete()
        attachment.file.delete(save=False)
        print(f"[RESTORED] {individual_id}: '{source_name}', attachment {attachment_id} deleted")
        restored += 1

    print(f"Done. dry_run={dry_run} restored={restored} skipped={skipped}")


def _drop_flex_field(individual: Individual) -> None:
    del individual.flex_fields[ID_WALLET_IMAGE_FIELD]
    individual.save(update_fields=["flex_fields"])

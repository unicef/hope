import base64
import datetime
import json
from typing import Any

from django.core.files.storage import default_storage
from django.utils import timezone
import pytest

from extras.test_utils.factories.account import UserFactory
from extras.test_utils.factories.aurora import OrganizationFactory, ProjectFactory, RecordFactory, RegistrationFactory
from extras.test_utils.factories.core import BusinessAreaFactory, DataCollectingTypeFactory
from extras.test_utils.factories.geo import CountryFactory
from extras.test_utils.factories.household import DocumentFactory, DocumentTypeFactory, IndividualFactory
from extras.test_utils.factories.payment import (
    AccountFactory,
    AccountTypeFactory,
    DeliveryMechanismFactory,
    FinancialInstitutionFactory,
)
from extras.test_utils.factories.program import ProgramFactory
from hope.apps.core.utils import IDENTIFICATION_TYPE_TO_KEY_MAPPING
from hope.apps.household.const import HEAD, IDENTIFICATION_TYPE_NATIONAL_ID, ROLE_PRIMARY
from hope.contrib.aurora.models import Record
from hope.contrib.aurora.services.nigeria_digital_currency_registration_service import (
    NigeriaDigitalCurrencyRegistrationService,
)
from hope.models import (
    AccountAttachment,
    DataCollectingType,
    DeliveryMechanism,
    FinancialInstitution,
    PendingAccount,
    PendingDocument,
    PendingHousehold,
    PendingIndividual,
    PendingIndividualRoleInHousehold,
    Program,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("mock_elasticsearch")]


@pytest.fixture
def business_area() -> Any:
    return BusinessAreaFactory(slug="some-nigeria-slug")


@pytest.fixture
def data_collecting_type(business_area: Any) -> DataCollectingType:
    data_collecting_type = DataCollectingTypeFactory(label="SomeFull", code="some_full")
    data_collecting_type.limit_to.add(business_area)
    return data_collecting_type


@pytest.fixture
def program(business_area: Any, data_collecting_type: DataCollectingType) -> Program:
    return ProgramFactory(
        status=Program.ACTIVE,
        business_area=business_area,
        data_collecting_type=data_collecting_type,
    )


@pytest.fixture
def organization(business_area: Any) -> Any:
    return OrganizationFactory(business_area=business_area, slug=business_area.slug)


@pytest.fixture
def project(organization: Any, program: Program) -> Any:
    return ProjectFactory(name="nigeria_digital_currency_project", organization=organization, programme=program)


@pytest.fixture
def registration(project: Any) -> Any:
    return RegistrationFactory(name="nigeria_digital_currency_form", project=project)


@pytest.fixture
def user() -> Any:
    return UserFactory()


@pytest.fixture
def nigeria_country() -> Any:
    return CountryFactory(name="Nigeria", short_name="Nigeria", iso_code2="NG", iso_code3="NGA", iso_num="0566")


@pytest.fixture
def national_id_document_type() -> Any:
    return DocumentTypeFactory(
        key=IDENTIFICATION_TYPE_TO_KEY_MAPPING[IDENTIFICATION_TYPE_NATIONAL_ID],
        label=IDENTIFICATION_TYPE_NATIONAL_ID,
    )


@pytest.fixture
def generic_crypto_fi() -> FinancialInstitution:
    return FinancialInstitutionFactory(
        name="Generic Crypto",
        type=FinancialInstitution.FinancialInstitutionType.OTHER,
        country=None,
    )


@pytest.fixture
def digital_wallet_delivery_mechanism(generic_crypto_fi: FinancialInstitution) -> DeliveryMechanism:
    return DeliveryMechanismFactory(
        code="transfer_to_digital_wallet",
        name="Transfer to Digital Wallet",
        transfer_type=DeliveryMechanism.TransferType.DIGITAL,
        account_type=AccountTypeFactory(key="crypto", label="Crypto"),
    )


@pytest.fixture
def merged_national_id_in_program(program: Program, nigeria_country: Any, national_id_document_type: Any) -> Any:
    return DocumentFactory(
        program=program,
        type=national_id_document_type,
        country=nigeria_country,
        document_number="12345678901",
    )


@pytest.fixture
def merged_national_id_in_other_program(nigeria_country: Any, national_id_document_type: Any) -> Any:
    return DocumentFactory(
        type=national_id_document_type,
        country=nigeria_country,
        document_number="12345678901",
    )


@pytest.fixture
def second_record_with_same_national_id(registration: Any, submission_timestamp: datetime.datetime) -> Record:
    return RecordFactory(
        registration=registration.source_id,
        timestamp=submission_timestamp,
        source_id=2,
        fields={
            "consent": [{"consent_h_c": ["1"]}],
            "individual_details": [
                {
                    "given_name_i_c": "Chidi",
                    "family_name_i_c": "Eze",
                    "birth_date": "1985-08-08",
                    "gender_i_c": "male",
                    "phone_no_i_c": "08039876543",
                    "national_id_no_i_c": "12345678901",
                    "wallet_address_i_c": "0x1111111111111111111111111111111111111111",
                    "wallet_name_i_c": "Trust",
                    "accunt_linked_to_walled_i_f": "n",
                }
            ],
        },
        files=json.dumps({}).encode(),
    )


@pytest.fixture
def wallet_account_in_program(program: Program, digital_wallet_delivery_mechanism: DeliveryMechanism) -> Any:
    return AccountFactory(
        individual=IndividualFactory(program=program, business_area=program.business_area),
        account_type=digital_wallet_delivery_mechanism.account_type,
        number="0xABCDEF0123456789ABCDEF0123456789ABCDEF01",
    )


@pytest.fixture
def wallet_account_in_other_program(digital_wallet_delivery_mechanism: DeliveryMechanism) -> Any:
    return AccountFactory(
        account_type=digital_wallet_delivery_mechanism.account_type,
        number="0xABCDEF0123456789ABCDEF0123456789ABCDEF01",
    )


@pytest.fixture
def second_record_with_same_wallet_address_in_lower_case(
    registration: Any, submission_timestamp: datetime.datetime
) -> Record:
    return RecordFactory(
        registration=registration.source_id,
        timestamp=submission_timestamp,
        source_id=2,
        fields={
            "consent": [{"consent_h_c": ["1"]}],
            "individual_details": [
                {
                    "given_name_i_c": "Chidi",
                    "family_name_i_c": "Eze",
                    "birth_date": "1985-08-08",
                    "gender_i_c": "male",
                    "phone_no_i_c": "08039876543",
                    "national_id_no_i_c": "98765432109",
                    "wallet_address_i_c": "0xabcdef0123456789abcdef0123456789abcdef01",
                    "wallet_name_i_c": "Trust",
                    "accunt_linked_to_walled_i_f": "n",
                }
            ],
        },
        files=json.dumps({}).encode(),
    )


@pytest.fixture
def submission_timestamp() -> datetime.datetime:
    return timezone.make_aware(datetime.datetime(2026, 12, 10))


@pytest.fixture
def record(registration: Any, submission_timestamp: datetime.datetime) -> Record:
    return RecordFactory(
        registration=registration.source_id,
        timestamp=submission_timestamp,
        source_id=1,
        fields={
            "consent": [{"consent_h_c": ["1"]}],
            "individual_details": [
                {
                    "given_name_i_c": "Amina",
                    "middle_name_i_c": "Ngozi",
                    "family_name_i_c": "Okafor",
                    "birth_date": "1990-05-12",
                    "gender_i_c": "female",
                    "phone_no_i_c": "08031234567",
                    "national_id_no_i_c": "12345678901",
                    "wallet_address_i_c": "0xABCDEF0123456789ABCDEF0123456789ABCDEF01",
                    "wallet_name_i_c": "MetaMask",
                    "wallet_app_image_i_f": "d2FsbGV0X2FwcF9pbWFnZQ==",
                    "wallet_num_image_i_f": "d2FsbGV0X251bV9pbWFnZQ==",
                    "id_wallet_image_i_f": "aWRfd2FsbGV0X2ltYWdl",
                    "accunt_linked_to_walled_i_f": "y",
                    "role_i_c": "primary",
                    "relationship_i_c": "",
                }
            ],
        },
        files=json.dumps({}).encode(),
    )


def test_creates_household_of_one_in_nigeria(
    registration: Any,
    user: Any,
    program: Program,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
    submission_timestamp: datetime.datetime,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    household = PendingHousehold.objects.get(registration_data_import=rdi)
    assert household.program == program
    assert household.country == nigeria_country
    assert household.country_origin == nigeria_country
    assert household.consent is True
    assert household.size == 1
    assert household.first_registration_date == submission_timestamp
    assert household.last_registration_date == submission_timestamp


def test_individual_core_fields_mapped(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert individual.given_name == "Amina"
    assert individual.middle_name == "Ngozi"
    assert individual.family_name == "Okafor"
    assert individual.full_name == "Amina Ngozi Okafor"
    assert str(individual.birth_date) == "1990-05-12"
    assert individual.estimated_birth_date is False
    assert individual.sex == "FEMALE"
    assert str(individual.first_registration_date) == "2026-12-10"


def test_full_name_skips_missing_middle_name(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"][0]["middle_name_i_c"] = ""
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert individual.full_name == "Amina Okafor"


def test_individual_is_head_and_primary_collector_without_hidden_field_values(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"][0].pop("role_i_c")
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    household = PendingHousehold.objects.get(registration_data_import=rdi)
    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert individual.relationship == HEAD
    assert household.head_of_household == individual
    assert PendingIndividualRoleInHousehold.objects.filter(
        household=household, individual=individual, role=ROLE_PRIMARY
    ).exists()


@pytest.mark.parametrize(
    "phone_no",
    [
        pytest.param("08031234567", id="leading-zero"),
        pytest.param("8031234567", id="no-leading-zero"),
        pytest.param("+2348031234567", id="country-code"),
        pytest.param("2348031234567", id="country-code-without-plus"),
        pytest.param("002348031234567", id="international-00-prefix"),
    ],
)
def test_phone_number_stored_with_country_code(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
    phone_no: str,
) -> None:
    record.fields["individual_details"][0]["phone_no_i_c"] = phone_no
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert individual.phone_no == "+2348031234567"
    assert individual.phone_no_valid is True


def test_badly_typed_phone_number_imported_and_marked_invalid(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"][0]["phone_no_i_c"] = "123"
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert individual.phone_no == "+234123"
    assert individual.phone_no_valid is False


def test_missing_phone_number_stored_empty(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"][0].pop("phone_no_i_c")
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert individual.phone_no == ""


def test_creates_national_id_document_for_nigeria(
    registration: Any,
    user: Any,
    program: Program,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    document = PendingDocument.objects.get(individual=individual)
    assert document.document_number == "12345678901"
    assert document.type == national_id_document_type
    assert document.country == nigeria_country
    assert document.program == program
    assert not document.photo


def test_no_document_when_national_id_missing(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"][0].pop("national_id_no_i_c")
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert not PendingDocument.objects.filter(individual=individual).exists()


def test_wallet_stored_on_digital_wallet_account(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    generic_crypto_fi: FinancialInstitution,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    account = PendingAccount.objects.get(individual=individual)
    assert account.account_type == digital_wallet_delivery_mechanism.account_type
    assert account.financial_institution == generic_crypto_fi
    assert account.number == "0xABCDEF0123456789ABCDEF0123456789ABCDEF01"
    assert account.data == {
        "wallet_address": "0xABCDEF0123456789ABCDEF0123456789ABCDEF01",
        "wallet_name": "MetaMask",
        "linked_to_bank": "y",
    }


def test_wallet_images_stored_as_account_attachments(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    account = PendingAccount.objects.get(individual__registration_data_import=rdi)
    wallet_app_image = AccountAttachment.objects.get(account=account, title="Wallet app image")
    wallet_number_image = AccountAttachment.objects.get(account=account, title="Wallet number image")
    id_wallet_image = AccountAttachment.objects.get(account=account, title="ID and wallet image")
    assert AccountAttachment.objects.filter(account=account).count() == 3
    assert wallet_app_image.file.read() == b"wallet_app_image"
    assert wallet_number_image.file.read() == b"wallet_num_image"
    assert id_wallet_image.file.read() == b"id_wallet_image"
    assert wallet_app_image.extra is True
    assert wallet_number_image.extra is False
    assert id_wallet_image.extra is True
    assert PendingIndividual.objects.get(registration_data_import=rdi).flex_fields == {}
    assert default_storage.exists(wallet_app_image.file.name)


def test_only_present_wallet_images_attached(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"][0].pop("wallet_app_image_i_f")
    record.fields["individual_details"][0].pop("id_wallet_image_i_f")
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    attachment = AccountAttachment.objects.get(account__individual__registration_data_import=rdi)
    assert attachment.title == "Wallet number image"


def test_no_account_and_no_attachments_when_wallet_address_missing(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
    settings: Any,
    tmp_path: Any,
) -> None:
    settings.MEDIA_ROOT = str(tmp_path)
    record.fields["individual_details"][0].pop("wallet_address_i_c")
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert not PendingAccount.objects.filter(individual=individual).exists()
    assert not AccountAttachment.objects.exists()
    assert list(tmp_path.iterdir()) == []


def test_detail_id_links_household_and_individual_to_source_record(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    household = PendingHousehold.objects.get(registration_data_import=rdi)
    individual = PendingIndividual.objects.get(registration_data_import=rdi)
    assert record.status == Record.STATUS_IMPORTED
    assert household.detail_id == str(record.source_id)
    assert individual.detail_id == str(record.source_id)


def test_rejects_record_with_more_than_one_individual(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"].append(
        {
            "given_name_i_c": "Chidi",
            "family_name_i_c": "Okafor",
            "birth_date": "1985-08-08",
            "gender_i_c": "male",
            "wallet_address_i_c": "0x1111111111111111111111111111111111111111",
        }
    )
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.status == Record.STATUS_ERROR
    assert "exactly one individual" in record.error_message
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_rejects_record_with_no_individuals(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields.pop("individual_details")
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.status == Record.STATUS_ERROR
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_invalid_birth_date_rejects_record_and_leaves_no_files(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
    settings: Any,
    tmp_path: Any,
) -> None:
    settings.MEDIA_ROOT = str(tmp_path)
    record.fields["individual_details"][0]["birth_date"] = "1990-99-99"
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.status == Record.STATUS_ERROR
    assert "individual nr 1" in record.error_message
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()
    assert list(tmp_path.iterdir()) == []


def test_malformed_wallet_image_rejects_record(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    record.fields["individual_details"][0]["wallet_app_image_i_f"] = "abcde"
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.status == Record.STATUS_ERROR
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_oversized_wallet_image_is_reported_against_its_field(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
) -> None:
    oversized = base64.b64encode(b"a" * (AccountAttachment.FILE_SIZE_LIMIT + 1)).decode()
    record.fields["individual_details"][0]["wallet_num_image_i_f"] = oversized
    record.save(update_fields=["fields"])
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.status == Record.STATUS_ERROR
    assert "wallet_num_image_i_f" in record.error_message
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_record_rejected_when_delivery_mechanism_not_configured(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.status == Record.STATUS_ERROR
    assert "transfer_to_digital_wallet" in record.error_message
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_record_ignored_when_national_id_already_in_programme(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    merged_national_id_in_program: Any,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.ignored is True
    assert record.status == Record.STATUS_ERROR
    assert record.error_message == "Duplicate national id in Nigeria digital currency registration"
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_record_imported_when_national_id_exists_only_in_other_programme(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    merged_national_id_in_other_program: Any,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.ignored is False
    assert record.status == Record.STATUS_IMPORTED


def test_second_record_with_same_national_id_in_one_import_ignored(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
    second_record_with_same_national_id: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id, second_record_with_same_national_id.id])

    record.refresh_from_db()
    second_record_with_same_national_id.refresh_from_db()
    assert record.status == Record.STATUS_IMPORTED
    assert second_record_with_same_national_id.ignored is True
    assert PendingIndividual.objects.get(registration_data_import=rdi).given_name == "Amina"


def test_record_ignored_when_wallet_address_already_in_programme(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    wallet_account_in_program: Any,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.ignored is True
    assert record.status == Record.STATUS_ERROR
    assert record.error_message == "Duplicate wallet address in Nigeria digital currency registration"
    assert not PendingHousehold.objects.filter(registration_data_import=rdi).exists()


def test_record_imported_when_wallet_address_exists_only_in_other_programme(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    wallet_account_in_other_program: Any,
    record: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id])

    record.refresh_from_db()
    assert record.ignored is False
    assert record.status == Record.STATUS_IMPORTED


def test_second_record_with_same_wallet_address_in_other_letter_case_ignored(
    registration: Any,
    user: Any,
    nigeria_country: Any,
    national_id_document_type: Any,
    digital_wallet_delivery_mechanism: DeliveryMechanism,
    record: Record,
    second_record_with_same_wallet_address_in_lower_case: Record,
) -> None:
    service = NigeriaDigitalCurrencyRegistrationService(registration)
    rdi = service.create_rdi(user, "nigeria dc rdi")

    service.process_records(rdi.id, [record.id, second_record_with_same_wallet_address_in_lower_case.id])

    record.refresh_from_db()
    second_record_with_same_wallet_address_in_lower_case.refresh_from_db()
    assert record.status == Record.STATUS_IMPORTED
    assert second_record_with_same_wallet_address_in_lower_case.ignored is True
    assert (
        second_record_with_same_wallet_address_in_lower_case.error_message
        == "Duplicate wallet address in Nigeria digital currency registration"
    )
    assert PendingIndividual.objects.get(registration_data_import=rdi).given_name == "Amina"

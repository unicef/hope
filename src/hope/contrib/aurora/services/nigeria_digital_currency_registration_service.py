from functools import cached_property
import logging
from typing import Any

from django.core.exceptions import ValidationError

from hope.apps.core.utils import IDENTIFICATION_TYPE_TO_KEY_MAPPING
from hope.apps.household.const import HEAD, IDENTIFICATION_TYPE_NATIONAL_ID, ROLE_PRIMARY
from hope.apps.household.forms import IndividualForm
from hope.contrib.aurora.services.digital_wallet_registration_mixin import DigitalWalletRegistrationMixin
from hope.models import (
    Account,
    Country,
    Document,
    DocumentType,
    PendingAccount,
    PendingDocument,
    PendingHousehold,
    PendingIndividual,
    PendingIndividualRoleInHousehold,
    RegistrationDataImport,
)

logger = logging.getLogger(__name__)


class NigeriaDigitalCurrencyRegistrationService(DigitalWalletRegistrationMixin):
    """Digital currency (USDC) registration for Nigeria: one person per submission."""

    COUNTRY_ISO_CODE2 = "NG"
    PHONE_COUNTRY_CODE = "234"
    WALLET_IMAGES = {
        "wallet_app_image_i_f": ("Wallet app image", True),
        "wallet_num_image_i_f": ("Wallet number image", False),
        "id_wallet_image_i_f": ("ID and wallet image", True),
    }
    DUPLICATE_NATIONAL_ID_REASON = "Duplicate national id in Nigeria digital currency registration"
    DUPLICATE_WALLET_ADDRESS_REASON = "Duplicate wallet address in Nigeria digital currency registration"

    def create_household_for_rdi_household(self, record: Any, registration_data_import: RegistrationDataImport) -> None:
        record_data_dict = record.get_data()
        individuals_array = record_data_dict.get("individual_details", [])
        if len(individuals_array) != 1:
            raise ValidationError("Nigeria digital currency registration expects exactly one individual")

        individual_dict = individuals_array[0]
        if self._has_duplicate_national_id(individual_dict, registration_data_import):
            self._ignore_record(record, self.DUPLICATE_NATIONAL_ID_REASON)
            return
        if self._has_duplicate_wallet_address(individual_dict, registration_data_import):
            self._ignore_record(record, self.DUPLICATE_WALLET_ADDRESS_REASON)
            return

        # Decode every blob before anything is written, so a malformed image aborts the record
        # without leaving orphan files behind.
        wallet_images = self._decode_wallet_images(individual_dict)

        household = self._build_household(record, registration_data_import)
        individual = self._build_individual(individual_dict, household, record, registration_data_import)
        self._create_national_id(individual_dict, individual)
        account = self._create_account(individual_dict, individual)
        if account:
            self._create_wallet_attachments(account, wallet_images)

    def _has_duplicate_national_id(
        self, individual_dict: dict, registration_data_import: RegistrationDataImport
    ) -> bool:
        national_id = (individual_dict.get("national_id_no_i_c") or "").strip()
        if not national_id:
            return False
        return Document.all_merge_status_objects.filter(
            program=registration_data_import.program,
            type=self._national_id_document_type,
            document_number=national_id,
        ).exists()

    def _has_duplicate_wallet_address(
        self, individual_dict: dict, registration_data_import: RegistrationDataImport
    ) -> bool:
        wallet_address = (individual_dict.get("wallet_address_i_c") or "").strip()
        if not wallet_address:
            return False
        return Account.all_objects.filter(
            individual__program_id=registration_data_import.program_id,
            account_type=self._digital_wallet_account_type,
            number__iexact=wallet_address,
        ).exists()

    @staticmethod
    def _ignore_record(record: Any, reason: str) -> None:
        record.ignored = True
        record.status = record.STATUS_ERROR
        record.error_message = reason
        record.save(update_fields=["ignored", "status", "error_message"])
        logger.warning(
            f"Ignoring Aurora record: {reason}, record_id {record.id}, record_source_id {record.source_id}",
        )

    def _build_household(self, record: Any, registration_data_import: RegistrationDataImport) -> PendingHousehold:
        household_data = {
            "registration_data_import": registration_data_import,
            "program": registration_data_import.program,
            "business_area": registration_data_import.business_area,
            "first_registration_date": record.timestamp,
            "last_registration_date": record.timestamp,
            "country_origin": self._country,
            "country": self._country,
            "consent": True,
            "size": 1,
        }
        household = self._create_object_and_validate(household_data, PendingHousehold)
        household.detail_id = record.source_id
        household.save(update_fields=("detail_id",))
        return household

    def _build_individual(
        self,
        individual_dict: dict,
        household: PendingHousehold,
        record: Any,
        registration_data_import: RegistrationDataImport,
    ) -> PendingIndividual:
        given_name = individual_dict.get("given_name_i_c")
        middle_name = individual_dict.get("middle_name_i_c")
        family_name = individual_dict.get("family_name_i_c")
        individual_data = {
            "given_name": given_name,
            "middle_name": middle_name,
            "family_name": family_name,
            "full_name": " ".join(filter(None, [given_name, middle_name, family_name])),
            "birth_date": individual_dict.get("birth_date"),
            "estimated_birth_date": False,
            "sex": (individual_dict.get("gender_i_c") or "").upper(),
            "relationship": HEAD,
            "household": str(household.pk),
            "program": registration_data_import.program,
            "registration_data_import": registration_data_import,
            "business_area": registration_data_import.business_area,
            "first_registration_date": household.first_registration_date,
            "last_registration_date": household.last_registration_date,
        }
        try:
            individual: PendingIndividual = self._create_object_and_validate(
                individual_data, PendingIndividual, IndividualForm
            )
        except ValidationError as e:
            raise ValidationError({"individual nr 1": [str(e)]}) from e
        # Set after form validation so a badly typed number is imported and flagged, not rejected.
        individual.phone_no = self._normalize_phone_no(individual_dict.get("phone_no_i_c") or "")
        individual.detail_id = record.source_id
        individual.save()

        household.head_of_household = individual
        household.save(update_fields=("head_of_household",))
        PendingIndividualRoleInHousehold.objects.create(individual=individual, household=household, role=ROLE_PRIMARY)
        return individual

    def _normalize_phone_no(self, phone_no: str) -> str:
        phone_no = phone_no.strip()
        if not phone_no or phone_no.startswith("+"):
            return phone_no
        if phone_no.startswith(self.PHONE_COUNTRY_CODE):
            return f"+{phone_no}"
        if phone_no.startswith("00"):
            return f"+{phone_no[2:]}"
        return f"+{self.PHONE_COUNTRY_CODE}{phone_no.removeprefix('0')}"

    def _create_national_id(self, individual_dict: dict, individual: PendingIndividual) -> None:
        national_id = (individual_dict.get("national_id_no_i_c") or "").strip()
        if not national_id:
            return
        PendingDocument.objects.create(
            program=individual.program,
            document_number=national_id,
            individual=individual,
            type=self._national_id_document_type,
            country=self._country,
        )

    def _create_account(self, individual_dict: dict, individual: PendingIndividual) -> PendingAccount | None:
        account = self._build_wallet_account(individual_dict, individual)
        if not account:
            return None
        account.data["linked_to_bank"] = individual_dict.get("accunt_linked_to_walled_i_f") or ""
        account.save()
        return account

    @cached_property
    def _country(self) -> Country:
        return Country.objects.get(iso_code2=self.COUNTRY_ISO_CODE2)

    @cached_property
    def _national_id_document_type(self) -> DocumentType:
        return DocumentType.objects.get(key=IDENTIFICATION_TYPE_TO_KEY_MAPPING[IDENTIFICATION_TYPE_NATIONAL_ID])

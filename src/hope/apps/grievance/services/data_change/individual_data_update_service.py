from datetime import date, datetime
from typing import Any

from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from hope.apps.activity_log.utils import copy_model_object
from hope.apps.core.currency_resolution import resolve_active_currency_or_none
from hope.apps.core.utils import to_snake_case
from hope.apps.grievance.celery_tasks import (
    deduplicate_and_check_against_sanctions_list_task_single_individual_async_task,
)
from hope.apps.grievance.models import (
    GrievanceTicket,
    TicketIndividualDataUpdateDetails,
)
from hope.apps.grievance.services.data_change.data_change_service import (
    DataChangeService,
)
from hope.apps.grievance.services.data_change.utils import (
    ADMIN_AREA_FIELDS,
    apply_admin_area_changes,
    cast_flex_fields,
    convert_to_empty_string_if_null,
    handle_add_account,
    handle_add_document,
    handle_add_identity,
    handle_document,
    handle_edit_document,
    handle_edit_identity,
    handle_image_field,
    handle_update_account,
    is_approved,
    prepare_edit_accounts_save,
    prepare_edit_documents,
    prepare_edit_identities,
    prepare_previous_documents,
    prepare_previous_identities,
    resolve_facility,
    save_images,
    to_date_string,
    to_phone_number_str,
    update_es,
    verify_flex_fields,
)
from hope.apps.household.api.caches import (
    invalidate_household_and_individual_list_cache,
    invalidate_household_list_cache,
)
from hope.apps.household.const import HEAD
from hope.apps.household.services.household_recalculate_data import recalculate_data
from hope.apps.household.services.locking import lock_household_then_individual
from hope.apps.program.signals import adjust_program_size
from hope.apps.utils.phone import is_valid_phone_number
from hope.models import Account, Country, Document, Household, Individual, IndividualIdentity, log_create

# core field names picked in the UI that differ from the model attribute they update
INDIVIDUAL_FIELD_NAME_MAP = {"ind_identification_key": "identification_key"}
HOUSEHOLD_FIELD_NAME_MAP = {"hh_identification_key": "identification_key"}
HOUSEHOLD_PREVIOUS_VALUE_PATHS: dict[str, tuple[str, ...]] = {
    **{field: (field, "p_code") for field in ADMIN_AREA_FIELDS},
    "facility": ("facility", "name"),
    "facility_admin_area": ("facility", "admin_area", "p_code"),
    "country": ("country", "iso_code3"),
    "country_origin": ("country_origin", "iso_code3"),
    "currency": ("currency", "code"),
}
PEOPLE_UPDATE_HOUSEHOLD_FIELDS = (
    "consent",
    "residence_status",
    "country_origin",
    "country",
    "address",
    "zip_code",
    "village",
    "currency",
    "unhcr_id",
    "name_enumerator",
    "org_enumerator",
    "org_name_enumerator",
    "registration_method",
    *ADMIN_AREA_FIELDS,
    "consent_sign",
    "hh_identification_key",
    "facility",
    "facility_admin_area",
)


def _validate_identification_key(model: type[Household] | type[Individual], obj: Any, key: str | None) -> None:
    if key and model.objects.filter(program_id=obj.program_id, identification_key=key).exclude(pk=obj.pk).exists():
        raise ValidationError(f"Ticket cannot be closed, identification key {key} is already used in this programme")


def _get_nested_value(obj: Any, path: tuple[str, ...]) -> Any:
    for attribute in path:
        if obj is None:
            return None
        obj = getattr(obj, attribute)
    return obj


def _get_previous_value(individual: Individual, field: str) -> Any:
    if field in PEOPLE_UPDATE_HOUSEHOLD_FIELDS:
        household = individual.household
        if household is None:
            return None
        path = HOUSEHOLD_PREVIOUS_VALUE_PATHS.get(field, (HOUSEHOLD_FIELD_NAME_MAP.get(field, field),))
        current_value = _get_nested_value(household, path)
    else:
        current_value = getattr(individual, INDIVIDUAL_FIELD_NAME_MAP.get(field, field), None)
    if isinstance(current_value, datetime | date):
        return current_value.isoformat()
    if field in ("phone_no", "phone_no_alternative", "payment_delivery_phone_no"):
        return str(current_value)
    if hasattr(current_value, "name"):
        return current_value.name if current_value else ""
    return current_value


class IndividualDataUpdateService(DataChangeService):
    def save(self) -> list[GrievanceTicket]:
        data_change_extras = self.extras.get("issue_type")
        individual_data_update_issue_type_extras = data_change_extras.get("individual_data_update_issue_type_extras")
        individual = individual_data_update_issue_type_extras.get("individual")
        individual_data = individual_data_update_issue_type_extras.get("individual_data", {})
        documents = individual_data.pop("documents", [])
        documents_to_remove = individual_data.pop("documents_to_remove", [])
        documents_to_edit = individual_data.pop("documents_to_edit", [])
        identities = individual_data.pop("identities", [])
        identities_to_remove = individual_data.pop("identities_to_remove", [])
        identities_to_edit = individual_data.pop("identities_to_edit", [])
        accounts = individual_data.pop("accounts", [])
        accounts_to_edit = individual_data.pop("accounts_to_edit", [])
        to_phone_number_str(individual_data, "phone_no")
        to_phone_number_str(individual_data, "phone_no_alternative")
        to_phone_number_str(individual_data, "payment_delivery_phone_no")
        to_date_string(individual_data, "birth_date")
        handle_image_field(individual_data, "photo", individual)
        handle_image_field(individual_data, "consent_sign", individual)
        flex_fields = {to_snake_case(field): value for field, value in individual_data.pop("flex_fields", {}).items()}
        verify_flex_fields(flex_fields, "individuals")
        save_images(flex_fields, "individuals", individual)
        individual_data_with_approve_status: dict[str, Any] = {
            to_snake_case(field): {"value": value, "approve_status": False} for field, value in individual_data.items()
        }
        for field, value in individual_data_with_approve_status.items():
            value["previous_value"] = _get_previous_value(individual, field)
        documents_with_approve_status = [
            {"value": handle_document(document, individual), "approve_status": False} for document in documents
        ]
        documents_to_remove_with_approve_status = [
            {"value": document_id, "approve_status": False} for document_id in documents_to_remove
        ]
        identities_with_approve_status = [{"value": identity, "approve_status": False} for identity in identities]
        identities_to_remove_with_approve_status = [
            {"value": identity_id, "approve_status": False} for identity_id in identities_to_remove
        ]
        accounts_with_approve_status = [{"value": account, "approve_status": False} for account in accounts]
        flex_fields_with_approve_status = {
            field: {
                "value": value,
                "approve_status": False,
                "previous_value": individual.flex_fields.get(field),
            }
            for field, value in flex_fields.items()
        }
        individual_data_with_approve_status["documents"] = documents_with_approve_status
        individual_data_with_approve_status["documents_to_remove"] = documents_to_remove_with_approve_status
        individual_data_with_approve_status["documents_to_edit"] = prepare_edit_documents(documents_to_edit)
        individual_data_with_approve_status["previous_documents"] = prepare_previous_documents(
            documents_to_remove_with_approve_status
        )
        individual_data_with_approve_status["identities"] = identities_with_approve_status
        individual_data_with_approve_status["identities_to_remove"] = identities_to_remove_with_approve_status
        individual_data_with_approve_status["identities_to_edit"] = prepare_edit_identities(identities_to_edit)
        individual_data_with_approve_status["previous_identities"] = prepare_previous_identities(
            identities_to_remove_with_approve_status
        )
        individual_data_with_approve_status["accounts"] = accounts_with_approve_status
        individual_data_with_approve_status["accounts_to_edit"] = prepare_edit_accounts_save(accounts_to_edit)
        individual_data_with_approve_status["flex_fields"] = flex_fields_with_approve_status

        ticket_individual_data_update_details = TicketIndividualDataUpdateDetails(
            individual_data=individual_data_with_approve_status,
            individual=individual,
            ticket=self.grievance_ticket,
        )
        ticket_individual_data_update_details.save()
        self.grievance_ticket.refresh_from_db()
        return [self.grievance_ticket]

    def update(self) -> GrievanceTicket:
        individual_data_update_extras = self.extras.get("individual_data_update_issue_type_extras")
        if not individual_data_update_extras:
            # No data-change payload in the request: keep the stored request, and its approvals, as they are.
            return self.grievance_ticket
        ticket_details = self.grievance_ticket.individual_data_update_ticket_details
        individual = ticket_details.individual
        new_individual_data = individual_data_update_extras.get("individual_data", {})
        documents = new_individual_data.pop("documents", [])
        documents_to_remove = new_individual_data.pop("documents_to_remove", [])
        documents_to_edit = new_individual_data.pop("documents_to_edit", [])
        identities = new_individual_data.pop("identities", [])
        identities_to_remove = new_individual_data.pop("identities_to_remove", [])
        identities_to_edit = new_individual_data.pop("identities_to_edit", [])
        flex_fields = {
            to_snake_case(field): value for field, value in new_individual_data.pop("flex_fields", {}).items()
        }
        to_phone_number_str(new_individual_data, "phone_no")
        to_phone_number_str(new_individual_data, "phone_no_alternative")
        to_phone_number_str(new_individual_data, "payment_delivery_phone_no")
        to_date_string(new_individual_data, "birth_date")
        handle_image_field(new_individual_data, "photo", individual)
        handle_image_field(new_individual_data, "consent_sign", individual)
        verify_flex_fields(flex_fields, "individuals")
        save_images(flex_fields, "individuals", individual)
        individual_data_with_approve_status: dict[str, Any] = {
            to_snake_case(field): {"value": value, "approve_status": False}
            for field, value in new_individual_data.items()
        }
        for field, value in individual_data_with_approve_status.items():
            value["previous_value"] = _get_previous_value(individual, field)
        documents_with_approve_status = [
            {"value": handle_document(document, individual), "approve_status": False} for document in documents
        ]
        documents_to_remove_with_approve_status = [
            {"value": document_id, "approve_status": False} for document_id in documents_to_remove
        ]
        identities_with_approve_status = [{"value": identity, "approve_status": False} for identity in identities]
        identities_to_remove_with_approve_status = [
            {"value": identity_id, "approve_status": False} for identity_id in identities_to_remove
        ]
        flex_fields_with_approve_status = {
            field: {
                "value": value,
                "approve_status": False,
                "previous_value": individual.flex_fields.get(field),
            }
            for field, value in flex_fields.items()
        }
        individual_data_with_approve_status["documents"] = documents_with_approve_status
        individual_data_with_approve_status["documents_to_remove"] = documents_to_remove_with_approve_status
        individual_data_with_approve_status["documents_to_edit"] = prepare_edit_documents(documents_to_edit)
        individual_data_with_approve_status["previous_documents"] = prepare_previous_documents(
            documents_to_remove_with_approve_status
        )
        individual_data_with_approve_status["identities"] = identities_with_approve_status
        individual_data_with_approve_status["identities_to_remove"] = identities_to_remove_with_approve_status
        individual_data_with_approve_status["identities_to_edit"] = prepare_edit_identities(identities_to_edit)
        individual_data_with_approve_status["previous_identities"] = prepare_previous_identities(
            identities_to_remove_with_approve_status
        )
        individual_data_with_approve_status["flex_fields"] = flex_fields_with_approve_status
        ticket_details.individual_data = individual_data_with_approve_status
        ticket_details.save()
        self.grievance_ticket.refresh_from_db()
        return self.grievance_ticket

    def _process_documents(
        self,
        new_individual: Individual,
        documents: list,
        documents_to_edit: list,
        documents_to_remove: list,
    ) -> None:
        documents_to_create = [handle_add_document(document, new_individual) for document in documents]
        documents_to_update = [handle_edit_document(document.get("value", {})) for document in documents_to_edit]
        Document.objects.bulk_create(documents_to_create)
        Document.objects.bulk_update(documents_to_update, ["document_number", "type", "photo", "country"])
        Document.objects.filter(id__in=documents_to_remove).delete()

    def _process_identities(
        self,
        new_individual: Individual,
        identities: list,
        identities_to_edit: list,
        identities_to_remove: list,
    ) -> None:
        identities_to_create = [handle_add_identity(identity, new_individual) for identity in identities]
        identities_to_update = [handle_edit_identity(identity) for identity in identities_to_edit]
        IndividualIdentity.objects.bulk_create(identities_to_create)
        IndividualIdentity.objects.bulk_update(identities_to_update, ["number", "partner"])
        IndividualIdentity.objects.filter(id__in=identities_to_remove).delete()

    def _process_accounts(
        self,
        new_individual: Individual,
        accounts: list,
        accounts_to_edit: list,
    ) -> None:
        accounts_to_create = [handle_add_account(account, new_individual) for account in accounts]
        accounts_to_update = [handle_update_account(account) for account in accounts_to_edit]
        Account.objects.bulk_update(accounts_to_update, ["data", "number", "financial_institution"])
        Account.objects.bulk_create(accounts_to_create)
        Account.validate_uniqueness(accounts_to_update)  # type: ignore
        Account.validate_uniqueness(accounts_to_create)

    def _update_household_fields(self, household: Household | None, only_approved_data: dict) -> None:
        hh_approved_data = {
            HOUSEHOLD_FIELD_NAME_MAP.get(hh_f, hh_f): only_approved_data.pop(hh_f)
            for hh_f in PEOPLE_UPDATE_HOUSEHOLD_FIELDS
            if hh_f in only_approved_data
        }
        if hh_approved_data:
            if household is None:
                raise ValidationError("Individual has no household to update")
            facility_requested = "facility" in hh_approved_data
            facility_name = hh_approved_data.pop("facility", None)
            facility_admin_area = hh_approved_data.pop("facility_admin_area", None)
            if facility_requested:
                hh_approved_data["facility"] = resolve_facility(household, facility_name, facility_admin_area)
            elif facility_admin_area:
                if household.facility is None:
                    raise ValidationError("Ticket cannot be closed, the household has no facility to move")
                hh_approved_data["facility"] = resolve_facility(household, household.facility.name, facility_admin_area)
            if "identification_key" in hh_approved_data:
                hh_approved_data["identification_key"] = hh_approved_data["identification_key"] or None
                _validate_identification_key(Household, household, hh_approved_data["identification_key"])
            if hh_country_origin := hh_approved_data.get("country_origin"):
                hh_approved_data["country_origin"] = Country.objects.filter(iso_code3=hh_country_origin).first()
            if hh_country := hh_approved_data.get("country"):
                hh_approved_data["country"] = Country.objects.filter(iso_code3=hh_country).first()
            if hh_currency := hh_approved_data.get("currency"):
                hh_approved_data["currency"] = resolve_active_currency_or_none(hh_currency)
            admin_area_changes = {
                field: hh_approved_data.pop(field) for field in ADMIN_AREA_FIELDS if field in hh_approved_data
            }
            Household.objects.filter(id=household.id).update(**hh_approved_data, updated_at=timezone.now())

            invalidate_household_list_cache(household.program_id)
            updated_household = Household.objects.get(id=household.id)
            apply_admin_area_changes(updated_household, admin_area_changes)

    @staticmethod
    def _recalculate(individual: Individual, approved_fields: dict) -> None:
        if individual.household:
            recalculate_data(individual.household)
        else:
            individual.recalculate_data()
        if "relationship" in approved_fields:
            adjust_program_size(individual.program)

    def close(self, user: AbstractUser) -> None:
        ticket_details = self.grievance_ticket.individual_data_update_ticket_details
        program_qs = self.grievance_ticket.programs.all()
        if not ticket_details:
            return
        details = self.grievance_ticket.individual_data_update_ticket_details
        individual = details.individual
        individual_data = details.individual_data
        flex_fields_with_additional_data = individual_data.pop("flex_fields", {})
        flex_fields = {
            field: data.get("value") for field, data in flex_fields_with_additional_data.items() if is_approved(data)
        }
        documents = [document["value"] for document in individual_data.pop("documents", []) if is_approved(document)]
        documents_to_remove_list = individual_data.pop("documents_to_remove", [])
        documents_to_remove = [
            document_data["value"] for document_data in documents_to_remove_list if is_approved(document_data)
        ]
        documents_to_edit = [
            document for document in individual_data.pop("documents_to_edit", []) if is_approved(document)
        ]
        identities = [identity["value"] for identity in individual_data.pop("identities", []) if is_approved(identity)]
        identities_to_remove_list = individual_data.pop("identities_to_remove", [])
        identities_to_remove = [
            identity_data["value"] for identity_data in identities_to_remove_list if is_approved(identity_data)
        ]
        identities_to_edit = [
            identity for identity in individual_data.pop("identities_to_edit", []) if is_approved(identity)
        ]
        accounts = [account["value"] for account in individual_data.pop("accounts", []) if is_approved(account)]
        accounts_to_edit = [account for account in individual_data.pop("accounts_to_edit", []) if is_approved(account)]
        only_approved_data = {
            INDIVIDUAL_FIELD_NAME_MAP.get(field, field): convert_to_empty_string_if_null(
                value_and_approve_status.get("value")
            )
            for field, value_and_approve_status in individual_data.items()
            if is_approved(value_and_approve_status) and field != "previous_documents"
        }
        old_individual = copy_model_object(individual)
        merged_flex_fields = {}
        cast_flex_fields(flex_fields)
        if individual.flex_fields is not None:
            merged_flex_fields.update(individual.flex_fields)
        merged_flex_fields.update(flex_fields)
        household, new_individual = lock_household_then_individual(individual)

        self._validate_phone_numbers(only_approved_data)
        self._prepare_identification_key(new_individual, only_approved_data)
        self._update_household_fields(household, only_approved_data)

        # upd Individual
        Individual.objects.filter(id=new_individual.id).update(
            flex_fields=merged_flex_fields,
            **only_approved_data,
            updated_at=timezone.now(),
        )

        invalidate_household_and_individual_list_cache(new_individual.program_id)
        relationship_to_head_of_household = individual_data.get("relationship")
        if (
            household
            and relationship_to_head_of_household
            and relationship_to_head_of_household.get("value") == HEAD
            and is_approved(relationship_to_head_of_household)
            and new_individual.relationship != HEAD
        ):
            if household.individuals.filter(relationship=HEAD).count() > 1:
                raise ValidationError("There is one head of household. First, you need to change its role.")
            household = Household.objects.select_for_update().get(id=household.id)
            household.head_of_household = new_individual
            household.save()
        self._process_documents(new_individual, documents, documents_to_edit, documents_to_remove)
        self._process_identities(new_individual, identities, identities_to_edit, identities_to_remove)
        self._process_accounts(new_individual, accounts, accounts_to_edit)

        self._recalculate(new_individual, only_approved_data)
        new_individual.refresh_from_db()

        log_create(
            Individual.ACTIVITY_LOG_MAPPING,
            "business_area",
            user,
            program_qs,
            old_object=old_individual,
            new_object=new_individual,
        )

        update_es(individual)

        if not self.grievance_ticket.business_area.postpone_deduplication:
            transaction.on_commit(
                lambda: deduplicate_and_check_against_sanctions_list_task_single_individual_async_task(
                    should_populate_index=True,
                    individual=new_individual,
                )
            )

    @staticmethod
    def _prepare_identification_key(individual: Individual, only_approved_data: dict) -> None:
        if "identification_key" in only_approved_data:
            only_approved_data["identification_key"] = only_approved_data["identification_key"] or None
            _validate_identification_key(Individual, individual, only_approved_data["identification_key"])

    def _validate_phone_numbers(self, only_approved_data: dict) -> None:
        if "phone_no" in only_approved_data:
            only_approved_data["phone_no_valid"] = is_valid_phone_number(only_approved_data["phone_no"])

        if "phone_no_alternative" in only_approved_data:
            only_approved_data["phone_no_alternative_valid"] = is_valid_phone_number(
                only_approved_data["phone_no_alternative"]
            )

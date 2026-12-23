from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.utils import timezone

from hope.apps.core.upload_paths import get_program
from hope.apps.core.utils import to_snake_case
from hope.apps.grievance.celery_tasks import (
    deduplicate_and_check_against_sanctions_list_task_single_individual_async_task,
)
from hope.apps.grievance.models import GrievanceTicket, TicketAddIndividualDetails
from hope.apps.grievance.services.data_change.data_change_service import (
    DataChangeService,
)
from hope.apps.grievance.services.data_change.utils import (
    handle_add_document,
    handle_add_identity,
    handle_documents,
    handle_photo,
    save_images,
    to_date_string,
    to_phone_number_str,
    update_es,
    verify_flex_fields,
)
from hope.apps.grievance.signals import individual_added
from hope.apps.household.const import (
    HEAD,
    NON_BENEFICIARY,
    RELATIONSHIP_UNKNOWN,
)
from hope.apps.household.services.household_recalculate_data import recalculate_data
from hope.apps.periodic_data_update.utils import populate_pdu_with_null_values
from hope.apps.registration_data.services.hde_individual_sync import notify_individuals_updated
from hope.apps.utils.querysets import evaluate_qs
from hope.models import Document, Household, Individual, IndividualIdentity, log_create
from hope.models.utils import MergeStatusModel


class AddIndividualService(DataChangeService):
    def save(self) -> list[GrievanceTicket]:
        data_change_extras = self.extras.get("issue_type")
        add_individual_issue_type_extras = data_change_extras.get("add_individual_issue_type_extras")
        household = add_individual_issue_type_extras.get("household")
        individual_data = add_individual_issue_type_extras.get("individual_data", {})
        documents = individual_data.pop("documents", [])
        to_phone_number_str(individual_data, "phone_no")
        to_phone_number_str(individual_data, "phone_no_alternative")
        to_date_string(individual_data, "birth_date")
        scope_of = get_program(self.grievance_ticket) or self.grievance_ticket
        # Handle photo field
        photo = individual_data.pop("photo", None)
        if photo is not None:
            saved_photo = handle_photo(photo, None, scope_of)
            if saved_photo:
                individual_data["photo"] = saved_photo
        individual_data = {to_snake_case(key): value for key, value in individual_data.items()}
        flex_fields = {to_snake_case(field): value for field, value in individual_data.pop("flex_fields", {}).items()}
        verify_flex_fields(flex_fields, "individuals")
        save_images(flex_fields, "individuals", scope_of)
        individual_data["flex_fields"] = flex_fields
        individual_data["documents"] = handle_documents(documents, scope_of)
        ticket_add_individual_details = TicketAddIndividualDetails(
            individual_data=individual_data,
            household=household,
            ticket=self.grievance_ticket,
        )
        ticket_add_individual_details.save()
        self.grievance_ticket.refresh_from_db()
        return [self.grievance_ticket]

    def update(self) -> GrievanceTicket:
        new_add_individual_extras = self.extras.get("add_individual_issue_type_extras")
        if not new_add_individual_extras:
            # No data-change payload in the request: keep the stored request, and its approvals, as they are.
            return self.grievance_ticket
        ticket_details = self.grievance_ticket.add_individual_ticket_details
        new_individual_data = new_add_individual_extras.get("individual_data", {})
        documents = new_individual_data.pop("documents", [])
        to_phone_number_str(new_individual_data, "phone_no")
        to_phone_number_str(new_individual_data, "phone_no_alternative")
        to_date_string(new_individual_data, "birth_date")
        scope_of = get_program(self.grievance_ticket) or self.grievance_ticket
        # Handle photo field
        photo = new_individual_data.pop("photo", None)
        if photo is not None:
            saved_photo = handle_photo(photo, None, scope_of)
            if saved_photo:
                new_individual_data["photo"] = saved_photo
        new_individual_data = {to_snake_case(key): value for key, value in new_individual_data.items()}
        flex_fields = {
            to_snake_case(field): value for field, value in new_individual_data.pop("flex_fields", {}).items()
        }
        verify_flex_fields(flex_fields, "individuals")
        save_images(flex_fields, "individuals", scope_of)
        new_individual_data["flex_fields"] = flex_fields
        new_individual_data["documents"] = handle_documents(documents, scope_of)
        ticket_details.individual_data = new_individual_data
        ticket_details.approve_status = False
        ticket_details.save()
        self.grievance_ticket.refresh_from_db()
        return self.grievance_ticket

    def close(self, user: AbstractUser) -> None:
        ticket_details = self.grievance_ticket.add_individual_ticket_details
        if not ticket_details or ticket_details.approve_status is False:
            return
        details = self.grievance_ticket.add_individual_ticket_details
        household = Household.objects.select_for_update().get(id=details.household.id)
        individual_data = details.individual_data
        documents = individual_data.pop("documents", [])
        identities = individual_data.pop("identities", [])
        individual_data["flex_fields"] = populate_pdu_with_null_values(  # type: ignore[index]
            household.program, individual_data.get("flex_fields")
        )
        first_registration_date = timezone.now()
        individual = Individual.objects.create(
            household=household,
            first_registration_date=first_registration_date,
            last_registration_date=first_registration_date,
            business_area=self.grievance_ticket.business_area,
            program_id=household.program_id,
            rdi_merge_status=MergeStatusModel.MERGED,
            registration_data_import=household.registration_data_import,
            **individual_data,  # type: ignore[arg-type]
        )
        individual.refresh_from_db()
        documents_to_create = [handle_add_document(document, individual) for document in documents]
        identities_to_create = [handle_add_identity(identity, individual) for identity in identities]
        relationship_to_head_of_household = individual_data.get("relationship")
        if household:
            individual.save()
            if relationship_to_head_of_household == HEAD:
                household.head_of_household = individual
                household_individuals = evaluate_qs(
                    household.individuals.exclude(id=individual.id).select_for_update().order_by("pk")
                )
                household_individuals.update(relationship=RELATIONSHIP_UNKNOWN)
                notify_individuals_updated(household.individuals.exclude(id=individual.id))
                household.save(update_fields=["head_of_household"])

            if not household.size:
                household.size = Individual.objects.filter(household=household).count()
            else:
                household.size += 1
            household.save()
        else:
            individual.relationship = NON_BENEFICIARY
            individual.save()
        Document.objects.bulk_create(documents_to_create)
        IndividualIdentity.objects.bulk_create(identities_to_create)
        if household:
            recalculate_data(household)
        else:
            individual.recalculate_data()
        log_create(
            Individual.ACTIVITY_LOG_MAPPING,
            "business_area",
            user,
            self.grievance_ticket.programs.all(),
            new_object=None,
            old_object=individual,
        )

        update_es(individual)
        individual_added.send(sender=TicketAddIndividualDetails, instance=individual)

        if not self.grievance_ticket.business_area.postpone_deduplication:
            transaction.on_commit(
                lambda: deduplicate_and_check_against_sanctions_list_task_single_individual_async_task(
                    should_populate_index=True,
                    individual=individual,
                )
            )

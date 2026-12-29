from django.contrib.auth.models import AbstractUser

from hope.apps.activity_log.utils import copy_model_object
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.grievance.services.reassign_roles_services import (
    reassign_roles_on_disable_individual_service,
)
from hope.models import Individual, log_create


def close_system_flagging_ticket_service(grievance_ticket: GrievanceTicket, user: AbstractUser) -> None:
    ticket_details = grievance_ticket.ticket_details

    if not ticket_details:
        return

    individual = ticket_details.golden_records_individual
    individual.refresh_from_db()
    old_individual = copy_model_object(individual)

    if ticket_details.approve_status is False:
        individual.sanction_list_possible_match = False
        individual.save(update_fields=["sanction_list_possible_match", "updated_at"])
    else:
        individual.sanction_list_confirmed_match = True
        individual.save(update_fields=["sanction_list_confirmed_match", "updated_at"])
        reassign_roles_on_disable_individual_service(
            individual,
            ticket_details.role_reassign_data,
            user,
            grievance_ticket.programs.all(),
        )
    log_create(
        Individual.ACTIVITY_LOG_MAPPING,
        "business_area",
        user,
        grievance_ticket.programs.all(),
        old_object=old_individual,
        new_object=individual,
    )

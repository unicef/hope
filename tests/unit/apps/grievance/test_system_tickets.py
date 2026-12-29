import pytest

from extras.test_utils.factories import (
    IndividualFactory,
    SanctionListIndividualFactory,
    TicketSystemFlaggingDetailsFactory,
    UserFactory,
)
from hope.apps.grievance.models import TicketSystemFlaggingDetails
from hope.apps.grievance.services.system_ticket_service import close_system_flagging_ticket_service
from hope.models import Individual

pytestmark = pytest.mark.django_db


@pytest.fixture
def system_ticket_context() -> dict:
    user = UserFactory()
    individual = IndividualFactory()
    sanction_list_individual = SanctionListIndividualFactory()
    return {
        "user": user,
        "individual": individual,
        "sanction_list_individual": sanction_list_individual,
    }


@pytest.fixture
def outdated_individual() -> Individual:
    return IndividualFactory(full_name="Old Name", sanction_list_possible_match=True)


@pytest.fixture
def approved_ticket_details(outdated_individual: Individual) -> TicketSystemFlaggingDetails:
    ticket_details = TicketSystemFlaggingDetailsFactory(
        golden_records_individual=outdated_individual,
        sanction_list_individual=SanctionListIndividualFactory(),
        approve_status=True,
    )
    Individual.objects.filter(pk=outdated_individual.pk).update(full_name="New Name")
    return ticket_details


@pytest.fixture
def rejected_ticket_details(outdated_individual: Individual) -> TicketSystemFlaggingDetails:
    ticket_details = TicketSystemFlaggingDetailsFactory(
        golden_records_individual=outdated_individual,
        sanction_list_individual=SanctionListIndividualFactory(),
        approve_status=False,
    )
    Individual.objects.filter(pk=outdated_individual.pk).update(full_name="New Name")
    return ticket_details


def test_close_approved_ticket_with_outdated_individual_keeps_newer_change(
    system_ticket_context: dict, approved_ticket_details: TicketSystemFlaggingDetails
) -> None:
    close_system_flagging_ticket_service(approved_ticket_details.ticket, system_ticket_context["user"])

    individual = Individual.objects.get(pk=approved_ticket_details.golden_records_individual_id)
    assert individual.full_name == "New Name"
    assert individual.sanction_list_confirmed_match is True


def test_close_rejected_ticket_with_outdated_individual_keeps_newer_change(
    system_ticket_context: dict, rejected_ticket_details: TicketSystemFlaggingDetails
) -> None:
    close_system_flagging_ticket_service(rejected_ticket_details.ticket, system_ticket_context["user"])

    individual = Individual.objects.get(pk=rejected_ticket_details.golden_records_individual_id)
    assert individual.full_name == "New Name"
    assert individual.sanction_list_possible_match is False


def test_close_system_flagging_ticket_with_approve_status(system_ticket_context: dict) -> None:
    ticket_details = TicketSystemFlaggingDetailsFactory(
        golden_records_individual=system_ticket_context["individual"],
        sanction_list_individual=system_ticket_context["sanction_list_individual"],
        approve_status=True,
    )

    close_system_flagging_ticket_service(ticket_details.ticket, system_ticket_context["user"])
    individual = Individual.objects.get(pk=system_ticket_context["individual"].pk)
    assert individual.sanction_list_confirmed_match


def test_close_system_flagging_ticket_without_approve_status(system_ticket_context: dict) -> None:
    ticket_details = TicketSystemFlaggingDetailsFactory(
        golden_records_individual=system_ticket_context["individual"],
        sanction_list_individual=system_ticket_context["sanction_list_individual"],
        approve_status=False,
    )

    close_system_flagging_ticket_service(ticket_details.ticket, system_ticket_context["user"])
    individual = Individual.objects.get(pk=system_ticket_context["individual"].pk)
    assert not individual.sanction_list_confirmed_match

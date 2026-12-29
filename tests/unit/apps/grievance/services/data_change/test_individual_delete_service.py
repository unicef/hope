from collections.abc import Iterator
from typing import Any
from uuid import UUID

from django.db.models.signals import post_save
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
    ProgramFactory,
    TicketDeleteIndividualDetailsFactory,
    UserFactory,
)
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.grievance.services.data_change.individual_delete_service import IndividualDeleteService
from hope.apps.household.const import HEAD, RELATIONSHIP_UNKNOWN, ROLE_PRIMARY
from hope.models import Individual, LogEntry

pytestmark = [
    pytest.mark.usefixtures("mock_elasticsearch"),
    pytest.mark.django_db,
]


@pytest.fixture
def delete_context() -> dict[str, Any]:
    business_area = BusinessAreaFactory()
    program = ProgramFactory(business_area=business_area)
    user = UserFactory()
    household = HouseholdFactory(program=program, business_area=business_area, create_role=False)
    individual = household.head_of_household
    IndividualRoleInHouseholdFactory(household=household, individual=individual, role=ROLE_PRIMARY)
    ticket_details = TicketDeleteIndividualDetailsFactory(
        ticket__business_area=business_area,
        ticket__category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        ticket__issue_type=GrievanceTicket.ISSUE_TYPE_DATA_CHANGE_DELETE_INDIVIDUAL,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        individual=individual,
        approve_status=True,
        role_reassign_data={},
    )
    ticket = ticket_details.ticket
    ticket.programs.set([program])
    return {
        "business_area": business_area,
        "program": program,
        "user": user,
        "household": household,
        "individual": individual,
        "ticket": ticket,
    }


@pytest.fixture
def head_delete_context(delete_context: dict[str, Any]) -> dict[str, Any]:
    head = delete_context["individual"]
    Individual.objects.filter(pk=head.pk).update(relationship=HEAD)
    new_head = IndividualFactory(
        household=delete_context["household"],
        business_area=delete_context["business_area"],
        program=delete_context["program"],
        registration_data_import=delete_context["household"].registration_data_import,
    )
    ticket_details = delete_context["ticket"].delete_individual_ticket_details
    ticket_details.role_reassign_data = {
        role: {
            "role": role,
            "household": str(delete_context["household"].pk),
            "individual": str(new_head.pk),
        }
        for role in (HEAD, ROLE_PRIMARY)
    }
    ticket_details.save()
    return delete_context


@pytest.fixture
def last_saved_relationships() -> Iterator[dict[UUID, str]]:
    """The relationship each individual had when last saved, which is what HOPE's search index receives."""
    relationships = {}

    def record(sender: type[Individual], instance: Individual, **kwargs: Any) -> None:
        relationships[instance.pk] = instance.relationship

    post_save.connect(record, sender=Individual)
    yield relationships
    post_save.disconnect(record, sender=Individual)


def test_close_delete_head_stores_and_indexes_unknown_relationship(
    head_delete_context: dict[str, Any], last_saved_relationships: dict[UUID, str]
) -> None:
    head = head_delete_context["individual"]

    IndividualDeleteService(head_delete_context["ticket"], {}).close(head_delete_context["user"])

    head.refresh_from_db()
    assert head.withdrawn is True
    assert head.relationship == RELATIONSHIP_UNKNOWN
    assert last_saved_relationships[head.pk] == RELATIONSHIP_UNKNOWN


@pytest.mark.enable_activity_log
def test_close_delete_head_logs_relationship_change(head_delete_context: dict[str, Any]) -> None:
    head = head_delete_context["individual"]

    IndividualDeleteService(head_delete_context["ticket"], {}).close(head_delete_context["user"])

    log = LogEntry.objects.get(object_id=head.pk)
    assert log.changes["relationship"] == {"from": HEAD, "to": RELATIONSHIP_UNKNOWN}


def test_close_delete_individual_locks_household_and_withdraws(delete_context: dict[str, Any]) -> None:
    service = IndividualDeleteService(delete_context["ticket"], {})

    service.close(delete_context["user"])

    delete_context["individual"].refresh_from_db()
    delete_context["household"].refresh_from_db()
    assert delete_context["individual"].withdrawn is True
    assert delete_context["household"].withdrawn is True


def test_close_delete_individual_without_household(delete_context: dict[str, Any]) -> None:
    individual_without_household = IndividualFactory(
        business_area=delete_context["business_area"],
        program=delete_context["program"],
    )
    ticket_details = TicketDeleteIndividualDetailsFactory(
        ticket__business_area=delete_context["business_area"],
        ticket__category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        ticket__issue_type=GrievanceTicket.ISSUE_TYPE_DATA_CHANGE_DELETE_INDIVIDUAL,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        individual=individual_without_household,
        approve_status=True,
        role_reassign_data={},
    )
    ticket = ticket_details.ticket
    ticket.programs.set([delete_context["program"]])
    service = IndividualDeleteService(ticket, {})

    service.close(delete_context["user"])

    individual_without_household.refresh_from_db()
    assert individual_without_household.household_id is None
    assert individual_without_household.withdrawn is True


def test_close_delete_individual_not_approved_is_noop(delete_context: dict[str, Any]) -> None:
    ticket_details = delete_context["ticket"].delete_individual_ticket_details
    ticket_details.approve_status = False
    ticket_details.save()
    service = IndividualDeleteService(delete_context["ticket"], {})

    service.close(delete_context["user"])

    delete_context["individual"].refresh_from_db()
    assert delete_context["individual"].withdrawn is False

from datetime import datetime, timezone
from typing import Any, Callable
from unittest.mock import Mock

import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    GrievanceTicketFactory,
    IndividualFactory,
    ProgramFactory,
    TicketSystemFlaggingDetailsFactory,
    UserFactory,
)
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, Individual, LogEntry, Program, User
from hope.one_time_scripts import close_system_flagging_tickets as script
from hope.one_time_scripts.close_system_flagging_tickets import close_tickets, dry_run, rollback_tickets

pytestmark = [
    pytest.mark.usefixtures("mock_elasticsearch"),
    pytest.mark.django_db,
]

MODIFIED_AT = datetime(2026, 7, 15, 12, 30, tzinfo=timezone.utc)


@pytest.fixture
def business_area() -> BusinessArea:
    return BusinessAreaFactory(slug="somalia", name="Somalia")


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, code="0-b9")


@pytest.fixture
def other_program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, code="oth1")


@pytest.fixture
def user() -> User:
    return UserFactory(email="closer@example.com")


@pytest.fixture
def previous_editor() -> User:
    return UserFactory(email="previous@example.com")


@pytest.fixture
def create_ticket(business_area: BusinessArea) -> Callable[..., GrievanceTicket]:
    def _create(program: Program, person: Individual, approved: bool = False, **kwargs: Any) -> GrievanceTicket:
        ticket = GrievanceTicketFactory(
            business_area=business_area,
            category=GrievanceTicket.CATEGORY_SYSTEM_FLAGGING,
            issue_type=None,
            **kwargs,
        )
        ticket.programs.add(program)
        TicketSystemFlaggingDetailsFactory(ticket=ticket, golden_records_individual=person, approve_status=approved)
        return ticket

    return _create


@pytest.fixture
def person(program: Program) -> Individual:
    return IndividualFactory(
        program=program, business_area=program.business_area, household=None, sanction_list_possible_match=True
    )


@pytest.fixture
def unflagged_person(program: Program) -> Individual:
    return IndividualFactory(
        program=program, business_area=program.business_area, household=None, sanction_list_possible_match=False
    )


@pytest.fixture
def ticket(
    create_ticket: Callable[..., GrievanceTicket], program: Program, person: Individual, previous_editor: User
) -> GrievanceTicket:
    return create_ticket(
        program,
        person,
        status=GrievanceTicket.STATUS_IN_PROGRESS,
        user_modified=MODIFIED_AT,
        user_modified_by=previous_editor,
        extras={"kept": "value"},
    )


@pytest.fixture
def ticket_of_unflagged_person(
    create_ticket: Callable[..., GrievanceTicket], program: Program, unflagged_person: Individual
) -> GrievanceTicket:
    return create_ticket(program, unflagged_person)


@pytest.fixture
def approved_ticket(
    create_ticket: Callable[..., GrievanceTicket], program: Program, person: Individual
) -> GrievanceTicket:
    return create_ticket(program, person, approved=True)


@pytest.fixture
def ticket_closed_earlier(
    create_ticket: Callable[..., GrievanceTicket], program: Program, unflagged_person: Individual
) -> GrievanceTicket:
    return create_ticket(program, unflagged_person, status=GrievanceTicket.STATUS_CLOSED)


@pytest.fixture
def ticket_in_other_program(
    create_ticket: Callable[..., GrievanceTicket], other_program: Program, unflagged_person: Individual
) -> GrievanceTicket:
    return create_ticket(other_program, unflagged_person)


def test_dry_run_returns_number_to_close_and_changes_nothing(
    ticket: GrievanceTicket, approved_ticket: GrievanceTicket, person: Individual
) -> None:
    count = dry_run("somalia", "0-b9")

    ticket.refresh_from_db()
    person.refresh_from_db()
    assert count == 1
    assert ticket.status == GrievanceTicket.STATUS_IN_PROGRESS
    assert ticket.extras == {"kept": "value"}
    assert person.sanction_list_possible_match is True
    assert LogEntry.objects.count() == 0


def test_close_closes_ticket_and_clears_possible_match(ticket: GrievanceTicket, person: Individual, user: User) -> None:
    closed = close_tickets("somalia", "0-b9", user.email, expected_count=1)

    ticket.refresh_from_db()
    person.refresh_from_db()
    assert closed == 1
    assert ticket.status == GrievanceTicket.STATUS_CLOSED
    assert ticket.user_modified_by == user
    assert person.sanction_list_possible_match is False
    assert person.sanction_list_confirmed_match is False


def test_close_adds_activity_log_entry(ticket: GrievanceTicket, program: Program, user: User) -> None:
    close_tickets("somalia", "0-b9", user.email, expected_count=1)

    log = LogEntry.objects.get(object_id=ticket.id)
    assert log.changes == {"status": {"from": "In Progress", "to": "Closed"}}
    assert log.user == user
    assert log.programs.get() == program


def test_close_with_wrong_expected_count_changes_nothing(ticket: GrievanceTicket, user: User) -> None:
    with pytest.raises(ValueError, match="Expected 2 tickets but found 1"):
        close_tickets("somalia", "0-b9", user.email, expected_count=2)

    ticket.refresh_from_db()
    assert ticket.status == GrievanceTicket.STATUS_IN_PROGRESS


def test_close_skips_approved_ticket_and_keeps_flag_of_that_person(
    ticket: GrievanceTicket, approved_ticket: GrievanceTicket, person: Individual, user: User
) -> None:
    close_tickets("somalia", "0-b9", user.email, expected_count=1)

    ticket.refresh_from_db()
    approved_ticket.refresh_from_db()
    person.refresh_from_db()
    assert ticket.status == GrievanceTicket.STATUS_CLOSED
    assert approved_ticket.status == GrievanceTicket.STATUS_NEW
    assert person.sanction_list_possible_match is True


def test_close_skips_other_program(
    ticket: GrievanceTicket, ticket_in_other_program: GrievanceTicket, user: User
) -> None:
    close_tickets("somalia", "0-b9", user.email, expected_count=1)

    ticket_in_other_program.refresh_from_db()
    assert ticket_in_other_program.status == GrievanceTicket.STATUS_NEW


def test_close_interrupted_keeps_finished_batches_and_can_be_rolled_back(
    ticket: GrievanceTicket,
    ticket_of_unflagged_person: GrievanceTicket,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refresh_calls: list[Program] = []
    monkeypatch.setattr(script, "BATCH_SIZE", 1)
    monkeypatch.setattr(script, "_refresh_lists_in_ui", refresh_calls.append)
    add_log = script._add_activity_log
    # fails in the second batch, after its tickets were already updated
    monkeypatch.setattr(script, "_add_activity_log", Mock(side_effect=[None, RuntimeError("connection lost")]))

    with pytest.raises(RuntimeError, match="connection lost"):
        close_tickets("somalia", "0-b9", user.email, expected_count=2)
    left_to_close = dry_run("somalia", "0-b9")
    monkeypatch.setattr(script, "_add_activity_log", add_log)
    reopened = rollback_tickets("somalia", "0-b9", user.email)

    assert left_to_close == 1
    assert reopened == 1
    assert len(refresh_calls) == 2
    assert dry_run("somalia", "0-b9") == 2


def test_rollback_restores_ticket_and_flag(
    ticket: GrievanceTicket, person: Individual, user: User, previous_editor: User
) -> None:
    close_tickets("somalia", "0-b9", user.email, expected_count=1)

    reopened = rollback_tickets("somalia", "0-b9", user.email)

    ticket.refresh_from_db()
    person.refresh_from_db()
    assert reopened == 1
    assert ticket.status == GrievanceTicket.STATUS_IN_PROGRESS
    assert ticket.user_modified == MODIFIED_AT
    assert ticket.user_modified_by == previous_editor
    assert ticket.extras == {"kept": "value"}
    assert person.sanction_list_possible_match is True


def test_rollback_does_not_flag_person_who_was_not_flagged(
    ticket_of_unflagged_person: GrievanceTicket, unflagged_person: Individual, user: User
) -> None:
    close_tickets("somalia", "0-b9", user.email, expected_count=1)

    rollback_tickets("somalia", "0-b9", user.email)

    ticket_of_unflagged_person.refresh_from_db()
    unflagged_person.refresh_from_db()
    assert ticket_of_unflagged_person.status == GrievanceTicket.STATUS_NEW
    assert ticket_of_unflagged_person.user_modified_by is None
    assert unflagged_person.sanction_list_possible_match is False


def test_rollback_leaves_ticket_closed_before_the_script(
    ticket: GrievanceTicket, ticket_closed_earlier: GrievanceTicket, user: User
) -> None:
    close_tickets("somalia", "0-b9", user.email, expected_count=1)

    rollback_tickets("somalia", "0-b9", user.email)

    ticket_closed_earlier.refresh_from_db()
    assert ticket_closed_earlier.status == GrievanceTicket.STATUS_CLOSED

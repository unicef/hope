from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

from freezegun import freeze_time
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    GrievanceTicketFactory,
    IndividualFactory,
    ProgramFactory,
    TicketIndividualDataUpdateDetailsFactory,
    TicketSystemFlaggingDetailsFactory,
    UserFactory,
)
from hope.apps.grievance.models import GrievanceTicket, TicketNote
from hope.apps.grievance.services.auto_close_service import close_tickets_of_finished_programs
from hope.models import BusinessArea, Individual, LogEntry, Program, User

pytestmark = pytest.mark.django_db


@pytest.fixture
def afghanistan(db: Any) -> BusinessArea:
    return BusinessAreaFactory(name="Afghanistan", slug="afghanistan")


@pytest.fixture
def editor(db: Any) -> User:
    return UserFactory()


@pytest.fixture
def program_finished_at() -> datetime:
    return datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
def finished_program(afghanistan: BusinessArea, program_finished_at: datetime) -> Program:
    return ProgramFactory(business_area=afghanistan, status=Program.FINISHED, finished_at=program_finished_at)


@pytest.fixture
def active_program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan, status=Program.ACTIVE)


@pytest.fixture
def ticket_status() -> int:
    return GrievanceTicket.STATUS_IN_PROGRESS


@pytest.fixture
def ticket(afghanistan: BusinessArea, finished_program: Program, ticket_status: int, editor: User) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        status=ticket_status,
        user_modified_by=editor,
        description="Payment card lost",
    )
    ticket.programs.add(finished_program)
    return ticket


@pytest.fixture
def second_ticket(afghanistan: BusinessArea, finished_program: Program) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=afghanistan, status=GrievanceTicket.STATUS_NEW)
    ticket.programs.add(finished_program)
    return ticket


@pytest.fixture
def closed_ticket(afghanistan: BusinessArea, finished_program: Program) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=afghanistan, status=GrievanceTicket.STATUS_CLOSED)
    ticket.programs.add(finished_program)
    return ticket


@pytest.fixture
def ticket_of_active_program(afghanistan: BusinessArea, active_program: Program) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=afghanistan, status=GrievanceTicket.STATUS_IN_PROGRESS)
    ticket.programs.add(active_program)
    return ticket


@pytest.fixture
def ticket_without_program(afghanistan: BusinessArea) -> GrievanceTicket:
    return GrievanceTicketFactory(business_area=afghanistan, status=GrievanceTicket.STATUS_IN_PROGRESS)


@pytest.fixture
def ticket_of_finished_and_active_program(
    afghanistan: BusinessArea, finished_program: Program, active_program: Program
) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=afghanistan, status=GrievanceTicket.STATUS_IN_PROGRESS)
    ticket.programs.add(finished_program, active_program)
    return ticket


@pytest.fixture
def sanction_list_match(afghanistan: BusinessArea, finished_program: Program) -> Individual:
    return IndividualFactory(
        business_area=afghanistan,
        program=finished_program,
        household=None,
        sanction_list_possible_match=True,
    )


@pytest.fixture
def system_flagging_ticket(
    afghanistan: BusinessArea, finished_program: Program, sanction_list_match: Individual
) -> GrievanceTicket:
    ticket_details = TicketSystemFlaggingDetailsFactory(
        ticket__business_area=afghanistan,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        golden_records_individual=sanction_list_match,
    )
    ticket_details.ticket.programs.add(finished_program)
    return ticket_details.ticket


@pytest.fixture
def individual_with_pending_name_change(afghanistan: BusinessArea, finished_program: Program) -> Individual:
    return IndividualFactory(
        business_area=afghanistan,
        program=finished_program,
        household=None,
        given_name="Jan",
    )


@pytest.fixture
def approved_individual_data_change_ticket(
    afghanistan: BusinessArea, finished_program: Program, individual_with_pending_name_change: Individual
) -> GrievanceTicket:
    ticket_details = TicketIndividualDataUpdateDetailsFactory(
        ticket__business_area=afghanistan,
        ticket__status=GrievanceTicket.STATUS_FOR_APPROVAL,
        ticket__issue_type=GrievanceTicket.ISSUE_TYPE_INDIVIDUAL_DATA_CHANGE_DATA_UPDATE,
        individual=individual_with_pending_name_change,
        individual_data={"given_name": {"value": "Adam", "approve_status": True, "previous_value": "Jan"}},
    )
    ticket_details.ticket.programs.add(finished_program)
    return ticket_details.ticket


@pytest.fixture
def ticket_at_version_7(ticket: GrievanceTicket) -> GrievanceTicket:
    GrievanceTicket.objects.filter(pk=ticket.pk).update(version=7)
    return ticket


@pytest.mark.parametrize(
    "ticket_status",
    [
        pytest.param(GrievanceTicket.STATUS_NEW, id="new"),
        pytest.param(GrievanceTicket.STATUS_ASSIGNED, id="assigned"),
        pytest.param(GrievanceTicket.STATUS_IN_PROGRESS, id="in-progress"),
        pytest.param(GrievanceTicket.STATUS_ON_HOLD, id="on-hold"),
        pytest.param(GrievanceTicket.STATUS_FOR_APPROVAL, id="for-approval"),
    ],
)
@freeze_time("2026-12-18 10:00:00")
def test_open_ticket_of_long_finished_program_is_closed(ticket: GrievanceTicket) -> None:
    closed_count = close_tickets_of_finished_programs()

    ticket.refresh_from_db()
    assert closed_count == 1
    assert ticket.status == GrievanceTicket.STATUS_CLOSED


@pytest.mark.parametrize(
    ("program_finished_at", "expected_status"),
    [
        pytest.param(
            datetime(2026, 6, 18, 9, 59, tzinfo=UTC),
            GrievanceTicket.STATUS_CLOSED,
            id="finished-more-than-6-months-ago",
        ),
        pytest.param(
            datetime(2026, 6, 18, 10, 0, tzinfo=UTC),
            GrievanceTicket.STATUS_IN_PROGRESS,
            id="finished-exactly-6-months-ago",
        ),
        pytest.param(
            datetime(2026, 7, 1, 10, 0, tzinfo=UTC),
            GrievanceTicket.STATUS_IN_PROGRESS,
            id="finished-less-than-6-months-ago",
        ),
    ],
)
@freeze_time("2026-12-18 10:00:00")
def test_ticket_is_closed_only_six_months_after_program_finished(ticket: GrievanceTicket, expected_status: int) -> None:
    close_tickets_of_finished_programs()

    ticket.refresh_from_db()
    assert ticket.status == expected_status


@pytest.mark.parametrize(
    "ticket_fixture_name",
    [
        pytest.param("ticket_of_active_program", id="active-program"),
        pytest.param("ticket_without_program", id="no-program"),
        pytest.param("ticket_of_finished_and_active_program", id="finished-and-active-program"),
    ],
)
@freeze_time("2026-12-18 10:00:00")
def test_ticket_not_only_in_long_finished_programs_stays_open(
    request: pytest.FixtureRequest, ticket_fixture_name: str
) -> None:
    open_ticket = request.getfixturevalue(ticket_fixture_name)

    close_tickets_of_finished_programs()

    open_ticket.refresh_from_db()
    assert open_ticket.status == GrievanceTicket.STATUS_IN_PROGRESS


@freeze_time("2026-12-18 10:00:00")
@patch("hope.apps.grievance.services.auto_close_service.CHUNK_SIZE", 1)
def test_tickets_beyond_first_chunk_are_closed(ticket: GrievanceTicket, second_ticket: GrievanceTicket) -> None:
    closed_count = close_tickets_of_finished_programs()

    assert closed_count == 2
    assert GrievanceTicket.objects.filter(status=GrievanceTicket.STATUS_CLOSED).count() == 2


@freeze_time("2026-12-18 10:00:00")
def test_closed_ticket_is_given_a_new_version(ticket_at_version_7: GrievanceTicket) -> None:
    close_tickets_of_finished_programs()

    ticket_at_version_7.refresh_from_db()
    assert ticket_at_version_7.version == 8


@freeze_time("2026-12-18 10:00:00")
def test_closed_ticket_gets_note_explaining_closure(ticket: GrievanceTicket) -> None:
    close_tickets_of_finished_programs()

    note = TicketNote.objects.get(ticket=ticket)
    assert note.description == "Closed automatically: the programme was finished more than 6 months ago."
    assert note.created_by is None


@freeze_time("2026-12-18 10:00:00")
def test_closed_ticket_gets_activity_log_entry_without_user(
    ticket: GrievanceTicket, afghanistan: BusinessArea, finished_program: Program
) -> None:
    close_tickets_of_finished_programs()

    log_entry = LogEntry.objects.get(object_id=ticket.id)
    assert log_entry.action == LogEntry.UPDATE
    assert log_entry.user is None
    assert log_entry.business_area == afghanistan
    assert log_entry.object_repr == f"{ticket.unicef_id} - Payment card lost"
    assert log_entry.changes == {"status": {"from": "In Progress", "to": "Closed"}}
    assert list(log_entry.programs.all()) == [finished_program]


@freeze_time("2026-12-18 10:00:00")
def test_closed_ticket_is_stamped_as_modified_by_nobody(ticket: GrievanceTicket) -> None:
    close_tickets_of_finished_programs()

    ticket.refresh_from_db()
    assert ticket.updated_at == datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    assert ticket.user_modified == datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    assert ticket.user_modified_by is None


@freeze_time("2026-12-18 10:00:00")
def test_already_closed_ticket_is_left_untouched(closed_ticket: GrievanceTicket) -> None:
    closed_count = close_tickets_of_finished_programs()

    assert closed_count == 0
    assert not TicketNote.objects.filter(ticket=closed_ticket).exists()
    assert not LogEntry.objects.filter(object_id=closed_ticket.id).exists()


@freeze_time("2026-12-18 10:00:00")
def test_system_flagging_ticket_is_closed_without_clearing_sanction_list_match(
    system_flagging_ticket: GrievanceTicket, sanction_list_match: Individual
) -> None:
    close_tickets_of_finished_programs()

    system_flagging_ticket.refresh_from_db()
    sanction_list_match.refresh_from_db()
    assert system_flagging_ticket.status == GrievanceTicket.STATUS_CLOSED
    assert sanction_list_match.sanction_list_possible_match is True


@freeze_time("2026-12-18 10:00:00")
def test_approved_data_change_ticket_is_closed_without_applying_the_change(
    approved_individual_data_change_ticket: GrievanceTicket, individual_with_pending_name_change: Individual
) -> None:
    close_tickets_of_finished_programs()

    approved_individual_data_change_ticket.refresh_from_db()
    individual_with_pending_name_change.refresh_from_db()
    assert approved_individual_data_change_ticket.status == GrievanceTicket.STATUS_CLOSED
    assert individual_with_pending_name_change.given_name == "Jan"

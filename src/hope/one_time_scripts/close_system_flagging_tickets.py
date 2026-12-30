"""Bulk close the open System Flagging (sanction list) tickets of one programme.

Gives the same result as closing each ticket as "not a match" in the UI: the ticket becomes Closed, an Activity Log
entry is added and the person's "possible sanction match" flag is cleared. Tickets approved as a real match
(``approve_status=True``) are never touched, and people who have such an open ticket keep their flag.

Run from Django shell, dry run first (or paste this whole file instead of importing it, then press Enter twice):
    from hope.one_time_scripts.close_system_flagging_tickets import close_tickets, dry_run, rollback_tickets

    dry_run("somalia", "0-b9")
    close_tickets("somalia", "0-b9", "your.name@example.com", expected_count=<number printed by dry_run>)
    rollback_tickets("somalia", "0-b9", "your.name@example.com")

Each batch is saved completely or not at all. If a run stops halfway, run ``dry_run`` again and close the rest, or
roll back. The old values are kept on each ticket in ``extras``, so the rollback also works later from a new shell.

Local rehearsal and production steps: ``development_tools/close-system-flagging-tickets/``.
"""

from collections.abc import Iterable, Iterator
from uuid import UUID

from django.db import transaction
from django.db.models import Count, QuerySet
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from hope.apps.grievance.models import GrievanceTicket, TicketSystemFlaggingDetails
from hope.apps.grievance.signals import increment_grievance_ticket_version_cache
from hope.apps.household.api.caches import invalidate_household_and_individual_list_cache
from hope.models import Individual, LogEntry, Program, User

# There are no blank lines inside the functions, so that the file can also be pasted into a plain Python shell.

BATCH_SIZE = 1000
CLOSED = GrievanceTicket.STATUS_CLOSED
BACKUP_KEY = "bulk_close_backup"  # where the old values are kept in ticket.extras
CHANGED_FIELDS = ["status", "user_modified", "user_modified_by", "updated_at", "extras"]


def _get_program(business_area_slug: str, program_code: str) -> Program:
    return Program.objects.get(business_area__slug=business_area_slug, code=program_code, is_removed=False)


def _all_tickets(program: Program) -> QuerySet[GrievanceTicket]:
    category = GrievanceTicket.CATEGORY_SYSTEM_FLAGGING
    return GrievanceTicket.objects.filter(programs=program, category=category).order_by()


def _open_tickets(program: Program) -> QuerySet[GrievanceTicket]:
    return _all_tickets(program).exclude(status=CLOSED)


def _tickets_to_close(program: Program) -> QuerySet[GrievanceTicket]:
    return _open_tickets(program).filter(system_flagging_ticket_details__approve_status=False)


def _tickets_to_roll_back(program: Program) -> QuerySet[GrievanceTicket]:
    return _all_tickets(program).filter(status=CLOSED, extras__has_key=BACKUP_KEY)


def _in_batches(ids: list[UUID]) -> Iterator[list[UUID]]:
    for start in range(0, len(ids), BATCH_SIZE):
        yield ids[start : start + BATCH_SIZE]
        print(f"  {min(start + BATCH_SIZE, len(ids))} / {len(ids)}")


def _add_activity_log(
    tickets: list[GrievanceTicket], old_statuses: Iterable[int], user: User, program: Program
) -> None:
    labels = dict(GrievanceTicket.STATUS_CHOICES)
    logs = [
        LogEntry(
            action=LogEntry.UPDATE,
            content_object=ticket,
            user=user,
            business_area=program.business_area,
            object_repr=str(ticket),
            changes={"status": {"from": str(labels[old_status]), "to": str(labels[ticket.status])}},
        )
        for ticket, old_status in zip(tickets, old_statuses, strict=True)
    ]
    LogEntry.objects.bulk_create(logs)
    log_program = LogEntry.programs.through
    log_program.objects.bulk_create([log_program(logentry=log, program=program) for log in logs])


def _refresh_lists_in_ui(program: Program) -> None:
    increment_grievance_ticket_version_cache(program.business_area.slug, {program.code})
    invalidate_household_and_individual_list_cache(program.id)


def dry_run(business_area_slug: str, program_code: str) -> int:
    """Print what would be closed, change nothing and return the number to pass as ``expected_count``."""
    program = _get_program(business_area_slug, program_code)
    total, to_close = _open_tickets(program).count(), _tickets_to_close(program).count()
    print(f"Programme:            {program.name} ({program.business_area.name})")
    print(f"Already closed:       {_all_tickets(program).filter(status=CLOSED).count()}")
    print(f"Open:                 {total}")
    print(f"Skipped (approved):   {total - to_close}")
    print(f"WOULD BE CLOSED:      {to_close}")
    print("By status:")
    labels = dict(GrievanceTicket.STATUS_CHOICES)
    by_status = _tickets_to_close(program).values_list("status").annotate(Count("id"))
    for status, count in by_status.order_by("status"):
        print(f"  {labels[status]}: {count}")
    print("By creation date:")
    by_day = _tickets_to_close(program).annotate(day=TruncDate("created_at")).values_list("day")
    for day, count in by_day.annotate(Count("id")).order_by("day"):
        print(f"  {day}: {count}")
    print("Nothing was changed.")
    return to_close


def close_tickets(business_area_slug: str, program_code: str, user_email: str, expected_count: int) -> int:
    """Close the tickets and return how many; refuse if their number is not the one the dry run showed."""
    user, program = User.objects.get(email=user_email), _get_program(business_area_slug, program_code)
    ids = list(_tickets_to_close(program).values_list("id", flat=True))
    if len(ids) != expected_count:
        raise ValueError(f"Expected {expected_count} tickets but found {len(ids)}. Nothing changed, run dry_run again.")
    print(f"Closing {len(ids)} tickets...")
    try:
        closed = sum(_close_batch(batch, user, program) for batch in _in_batches(ids))
    finally:
        _refresh_lists_in_ui(program)
    print(f"Closed {closed}. Still left to close: {_tickets_to_close(program).count()}")
    return closed


@transaction.atomic
def _close_batch(ids: list[UUID], user: User, program: Program) -> int:
    now = timezone.now()
    tickets = list(_tickets_to_close(program).filter(id__in=ids).select_for_update(of=("self",)))
    details = TicketSystemFlaggingDetails.objects.filter(ticket__in=tickets)
    person_of_ticket = dict(details.values_list("ticket_id", "golden_records_individual_id"))
    # keep the flag for people who also have an open ticket approved as a real match
    approved = TicketSystemFlaggingDetails.objects.filter(approve_status=True).exclude(ticket__status=CLOSED)
    flagged = Individual.all_objects.filter(id__in=person_of_ticket.values(), sanction_list_possible_match=True)
    flagged = flagged.exclude(id__in=approved.values("golden_records_individual_id"))
    flagged_ids = set(flagged.values_list("id", flat=True))
    old_statuses = [ticket.status for ticket in tickets]
    for ticket in tickets:
        person_id = person_of_ticket[ticket.id]
        ticket.extras[BACKUP_KEY] = {
            "status": ticket.status,
            "user_modified": ticket.user_modified.isoformat() if ticket.user_modified else None,
            "user_modified_by": str(ticket.user_modified_by_id) if ticket.user_modified_by_id else None,
            "flag_cleared_for": str(person_id) if person_id in flagged_ids else None,
        }
        ticket.status = CLOSED
        ticket.user_modified = now
        ticket.user_modified_by = user
        ticket.updated_at = now
    GrievanceTicket.objects.bulk_update(tickets, CHANGED_FIELDS)
    Individual.all_objects.filter(id__in=flagged_ids).update(sanction_list_possible_match=False, updated_at=now)
    _add_activity_log(tickets, old_statuses, user, program)
    return len(tickets)


def rollback_tickets(business_area_slug: str, program_code: str, user_email: str) -> int:
    """Put back everything ``close_tickets`` changed and return the number of reopened tickets."""
    user, program = User.objects.get(email=user_email), _get_program(business_area_slug, program_code)
    ids = list(_tickets_to_roll_back(program).values_list("id", flat=True))
    print(f"Reopening {len(ids)} tickets closed by this script...")
    try:
        reopened = sum(_rollback_batch(batch, user, program) for batch in _in_batches(ids))
    finally:
        _refresh_lists_in_ui(program)
    print(f"Reopened {reopened}. Still left to roll back: {_tickets_to_roll_back(program).count()}")
    return reopened


@transaction.atomic
def _rollback_batch(ids: list[UUID], user: User, program: Program) -> int:
    now = timezone.now()
    tickets = list(_tickets_to_roll_back(program).filter(id__in=ids).select_for_update(of=("self",)))
    people_to_flag = set()
    for ticket in tickets:
        backup = ticket.extras.pop(BACKUP_KEY)
        ticket.status = backup["status"]
        ticket.user_modified = parse_datetime(backup["user_modified"]) if backup["user_modified"] else None
        ticket.user_modified_by_id = backup["user_modified_by"]
        ticket.updated_at = now
        if backup["flag_cleared_for"]:
            people_to_flag.add(backup["flag_cleared_for"])
    GrievanceTicket.objects.bulk_update(tickets, CHANGED_FIELDS)
    Individual.all_objects.filter(id__in=people_to_flag).update(sanction_list_possible_match=True, updated_at=now)
    _add_activity_log(tickets, [CLOSED] * len(tickets), user, program)
    return len(tickets)

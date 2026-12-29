from collections import defaultdict
from datetime import datetime
from typing import TYPE_CHECKING

from dateutil.relativedelta import relativedelta
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Exists, F, OuterRef, QuerySet
from django.utils import timezone

from hope.apps.grievance.models import GrievanceTicket, TicketNote
from hope.apps.grievance.signals import increment_grievance_ticket_version_cache_for_ticket_ids
from hope.models import LogEntry, Program

if TYPE_CHECKING:
    from uuid import UUID

AUTO_CLOSE_AFTER_PROGRAM_FINISHED = relativedelta(months=6)
AUTO_CLOSE_NOTE = "Closed automatically: the programme was finished more than 6 months ago."
CHUNK_SIZE = 500


def tickets_to_auto_close(now: datetime) -> QuerySet[GrievanceTicket]:
    """Get open tickets that have a programme, all of whose programmes finished more than six months before `now`."""
    old_finished_programs = Program.all_objects.filter(
        status=Program.FINISHED,
        finished_at__lt=now - AUTO_CLOSE_AFTER_PROGRAM_FINISHED,
    )
    ticket_programs = GrievanceTicket.programs.through.objects.filter(grievanceticket=OuterRef("pk"))
    return GrievanceTicket.objects.exclude(status=GrievanceTicket.STATUS_CLOSED).filter(
        Exists(ticket_programs),
        ~Exists(ticket_programs.exclude(program__in=old_finished_programs)),
    )


def close_tickets_of_finished_programs() -> int:
    """Close the tickets of long-finished programs and return how many were closed.

    Only the status changes: the category close handlers would apply approved changes or resolve flags of a programme
    nobody works on any more.
    """
    now = timezone.now()
    closed_count = 0
    while chunk_count := _close_next_chunk(now):
        closed_count += chunk_count
    return closed_count


@transaction.atomic
def _close_next_chunk(now: datetime) -> int:
    tickets = list(
        tickets_to_auto_close(now)
        .select_related("business_area")
        .select_for_update(of=("self",))
        .order_by("pk")[:CHUNK_SIZE]
    )
    if not tickets:
        return 0

    ticket_ids = [ticket.id for ticket in tickets]
    GrievanceTicket.objects.filter(id__in=ticket_ids).update(
        status=GrievanceTicket.STATUS_CLOSED,
        updated_at=now,
        user_modified=now,
        user_modified_by=None,
        version=F("version") + 1,
    )
    _log_closure(tickets)
    TicketNote.objects.bulk_create([TicketNote(ticket=ticket, description=AUTO_CLOSE_NOTE) for ticket in tickets])

    ticket_ids_by_business_area: dict[str, list[str]] = defaultdict(list)
    for ticket in tickets:
        ticket_ids_by_business_area[ticket.business_area.slug].append(str(ticket.id))
    for business_area_slug, business_area_ticket_ids in ticket_ids_by_business_area.items():
        increment_grievance_ticket_version_cache_for_ticket_ids(business_area_slug, business_area_ticket_ids)
    return len(tickets)


def _log_closure(tickets: list[GrievanceTicket]) -> None:
    """Write the activity log entries log_create() would write for the status change, in bulk and without a user."""
    content_type = ContentType.objects.get_for_model(GrievanceTicket)
    closed_label = str(dict(GrievanceTicket.STATUS_CHOICES)[GrievanceTicket.STATUS_CLOSED])
    log_entries = LogEntry.objects.bulk_create(
        [
            LogEntry(
                action=LogEntry.UPDATE,
                content_type=content_type,
                object_id=ticket.id,
                business_area=ticket.business_area,
                object_repr=str(ticket),
                changes={"status": {"from": str(ticket.get_status_display()), "to": closed_label}},
            )
            for ticket in tickets
        ]
    )

    program_ids_by_ticket: dict["UUID", list["UUID"]] = defaultdict(list)
    ticket_programs = GrievanceTicket.programs.through.objects.filter(
        grievanceticket_id__in=[ticket.id for ticket in tickets]
    ).values_list("grievanceticket_id", "program_id")
    for ticket_id, program_id in ticket_programs:
        program_ids_by_ticket[ticket_id].append(program_id)
    LogEntry.programs.through.objects.bulk_create(
        [
            LogEntry.programs.through(logentry_id=log_entry.id, program_id=program_id)
            for log_entry, ticket in zip(log_entries, tickets, strict=True)
            for program_id in program_ids_by_ticket[ticket.id]
        ]
    )

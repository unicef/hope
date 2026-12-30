"""Fill a LOCAL database with open System Flagging tickets, to rehearse close_system_flagging_tickets.py.

Run from the repo root:
    uv run python manage.py shell < development_tools/seed_system_flagging_tickets.py
Settings, given as environment variables in front of the command:
    BA=afghanistan  PROGRAM=t3st  TICKETS=105000   (these are the defaults)
    CLEANUP=1       delete everything this script created, and create nothing

It uses the people already in the programme and pairs them with made-up sanction list entries. For variety, 2% of
the tickets are already closed and two people have tickets approved as a real match (the close script skips those).
"""

from math import ceil
import os

from django.conf import settings
from django.db import connection, transaction
from django.db.models.signals import pre_delete

from hope.apps.grievance.constants import SUBMISSION_CHANNEL_HOPE
from hope.apps.grievance.models import GrievanceTicket, TicketSystemFlaggingDetails
from hope.apps.grievance.signals import (
    increment_grievance_ticket_version_cache,
    increment_grievance_ticket_version_cache_on_save_delete,
)
from hope.apps.household.api.caches import invalidate_household_and_individual_list_cache
from hope.models import Individual, LogEntry, Program, SanctionList, SanctionListIndividual

BA = os.environ.get("BA", "afghanistan")
PROGRAM = os.environ.get("PROGRAM", "t3st")
TICKETS = int(os.environ.get("TICKETS", "105000"))
CLEANUP = os.environ.get("CLEANUP") == "1"
SEED_PREFIX = "SEED-"
SEED_LIST_NAME = "Seeded sanction list"
CHUNK = 5000
OPEN_STATUSES = [
    GrievanceTicket.STATUS_NEW,
    GrievanceTicket.STATUS_ASSIGNED,
    GrievanceTicket.STATUS_IN_PROGRESS,
    GrievanceTicket.STATUS_FOR_APPROVAL,
]


def cleanup():
    # the cache is refreshed once at the end instead of once per deleted ticket
    pre_delete.disconnect(increment_grievance_ticket_version_cache_on_save_delete, sender=GrievanceTicket)
    seeded = TicketSystemFlaggingDetails.objects.filter(
        sanction_list_individual__reference_number__startswith=SEED_PREFIX
    )
    ticket_ids = list(seeded.values_list("ticket_id", flat=True))
    people_ids = set(seeded.values_list("golden_records_individual_id", flat=True))
    for start in range(0, len(ticket_ids), CHUNK):
        chunk = ticket_ids[start : start + CHUNK]
        LogEntry.objects.filter(object_id__in=chunk).delete()
        GrievanceTicket.objects.filter(id__in=chunk).delete()
    SanctionListIndividual.all_objects.filter(reference_number__startswith=SEED_PREFIX).hard_delete()
    SanctionList.objects.filter(name=SEED_LIST_NAME).delete()
    still_ticketed = TicketSystemFlaggingDetails.objects.values("golden_records_individual_id")
    people = Individual.all_objects.filter(id__in=people_ids).exclude(id__in=still_ticketed)
    people.update(sanction_list_possible_match=False)


def seed(program):
    people = Individual.objects.filter(program=program).select_related("household").order_by("unicef_id")
    people = list(people.only("id", "household__unicef_id"))
    if not people:
        raise SystemExit(f"Programme {PROGRAM} has no people. Pick another one with PROGRAM=<code>.")
    sanction_list, _ = SanctionList.objects.get_or_create(
        strategy="hope.apps.sanction_list.strategies.un.UNSanctionList", defaults={"name": SEED_LIST_NAME}
    )
    first = SanctionListIndividual.all_objects.filter(reference_number__startswith=SEED_PREFIX).count()
    entries = SanctionListIndividual.all_objects.bulk_create(
        [
            SanctionListIndividual(
                sanction_list=sanction_list,
                reference_number=f"{SEED_PREFIX}{number}",
                first_name="Seed",
                full_name=f"Seed Person {number}",
                list_type="SEED",
                data_id=number,
                version_num=1,
            )
            for number in range(first, first + ceil(TICKETS / len(people)))
        ],
        batch_size=CHUNK,
    )
    for start in range(0, TICKETS, CHUNK):
        numbers = range(start, min(start + CHUNK, TICKETS))
        seed_chunk(program, people, entries, numbers)
    Individual.all_objects.filter(id__in=[person.id for person in people]).update(sanction_list_possible_match=True)


def seed_chunk(program, people, entries, numbers):
    tickets, details, links = [], [], []
    for number in numbers:
        person_index, entry_index = number % len(people), number // len(people)
        person = people[person_index]
        ticket = GrievanceTicket(
            category=GrievanceTicket.CATEGORY_SYSTEM_FLAGGING,
            submission_channel=SUBMISSION_CHANNEL_HOPE,
            business_area=program.business_area,
            household_unicef_id=person.household.unicef_id if person.household else "",
            status=GrievanceTicket.STATUS_CLOSED if number % 50 == 7 else OPEN_STATUSES[number % 4],
        )
        tickets.append(ticket)
        details.append(
            TicketSystemFlaggingDetails(
                ticket=ticket,
                golden_records_individual=person,
                sanction_list_individual=entries[entry_index],
                approve_status=person_index < 2 and entry_index % 10 == 0,
            )
        )
        links.append(GrievanceTicket.programs.through(grievanceticket=ticket, program=program))
    GrievanceTicket.objects.bulk_create(tickets)
    TicketSystemFlaggingDetails.objects.bulk_create(details)
    GrievanceTicket.programs.through.objects.bulk_create(links)


if not settings.DEBUG or connection.settings_dict["HOST"] not in ("localhost", "127.0.0.1", "db"):
    raise SystemExit("Refusing to run: this is not a local database.")

program = Program.objects.get(business_area__slug=BA, code=PROGRAM, is_removed=False)
with transaction.atomic():
    if CLEANUP:
        cleanup()
    else:
        seed(program)
increment_grievance_ticket_version_cache(BA, {program.code})
invalidate_household_and_individual_list_cache(program.id)
total = GrievanceTicket.objects.filter(programs=program, category=GrievanceTicket.CATEGORY_SYSTEM_FLAGGING)
still_open = total.exclude(status=GrievanceTicket.STATUS_CLOSED)

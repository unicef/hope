import logging
from typing import Any, Iterable

from constance import config
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from hope.apps.core.utils import IDENTIFICATION_TYPE_TO_KEY_MAPPING
from hope.apps.grievance.constants import SUBMISSION_CHANNEL_HOPE
from hope.apps.grievance.models import GrievanceTicket, TicketSystemFlaggingDetails
from hope.apps.household.const import IDENTIFICATION_TYPE_NATIONAL_ID
from hope.apps.household.documents import get_individual_doc
from hope.apps.utils.querysets import evaluate_qs
from hope.models import Individual, Program, RegistrationDataImport, SanctionListIndividual
from hope.models.individual import sanction_list_last_check_key
from hope.models.utils import MergeStatusModel

log = logging.getLogger(__name__)


def _get_scope_filter(
    individuals_ids: set[str],
    full_run: bool,
    registration_data_import: RegistrationDataImport | None,
    scope_to_registration_data_import: bool,
) -> dict:
    # terms query is capped by index.max_terms_count (see elasticsearch_utils.MAX_TERMS_COUNT),
    # so big scopes use indexed fields, the exact ids are still checked in _resolve_individual_hit
    if full_run:
        return {"term": {"rdi_merge_status": MergeStatusModel.MERGED}}
    if registration_data_import and scope_to_registration_data_import:
        return {"term": {"registration_data_import_id": str(registration_data_import.id)}}
    return {"terms": {"id": list(individuals_ids)}}


def _get_query_dict(sanction_list_individual: SanctionListIndividual, scope_filter: dict) -> dict:
    documents = [
        doc
        for doc in sanction_list_individual.documents.all()
        if doc.type_of_document.title() == "National Identification Number"
    ]
    document_queries = [
        {
            "bool": {
                "must": [
                    {"match": {"documents.number": doc.document_number}},
                    {"match": {"documents.key": IDENTIFICATION_TYPE_TO_KEY_MAPPING[IDENTIFICATION_TYPE_NATIONAL_ID]}},
                    {"match": {"documents.country": getattr(doc.issuing_country, "iso_code3", "")}},
                ],
                "boost": 2,
            }
        }
        for doc in documents
    ]
    birth_dates_queries = [
        {"match": {"birth_date": {"query": dob.date, "boost": 1}}}
        for dob in sanction_list_individual.dates_of_birth.all()
    ]
    possible_names = [
        sanction_list_individual.full_name,
    ]
    possible_names += [alias_name.name for alias_name in sanction_list_individual.alias_names.all()]
    queries: list = [
        {
            "match": {
                "full_name": {
                    "query": name,
                    "boost": 4,
                    "operator": "and",
                }
            }
        }
        for name in possible_names
    ]

    queries.extend(document_queries)
    queries.extend(birth_dates_queries)

    return {
        "size": 10000,
        "query": {
            "bool": {
                "minimum_should_match": 1,
                "should": queries,
                "filter": [scope_filter],
            },
        },
        "_source": ["id", "full_name"],
    }


def _generate_ticket(
    marked_individual: Individual,
    registration_data_import: RegistrationDataImport | None,
    sanction_list_individual: SanctionListIndividual,
) -> tuple[GrievanceTicket, TicketSystemFlaggingDetails, Any] | None:
    GrievanceTicketProgramThrough = GrievanceTicket.programs.through  # noqa
    household = marked_individual.household
    admin_level_2 = getattr(household, "admin2", None)
    area = getattr(household, "village", "")
    ticket = GrievanceTicket(
        category=GrievanceTicket.CATEGORY_SYSTEM_FLAGGING,
        submission_channel=SUBMISSION_CHANNEL_HOPE,
        business_area=marked_individual.business_area,
        admin2=admin_level_2,
        area=area,
        registration_data_import=registration_data_import,
        household_unicef_id=household.unicef_id if household else "",
    )
    ticket_details = TicketSystemFlaggingDetails(
        ticket=ticket,
        golden_records_individual=marked_individual,
        sanction_list_individual=sanction_list_individual,
    )
    details_already_exists = TicketSystemFlaggingDetails.objects.filter(
        golden_records_individual=marked_individual,
        sanction_list_individual=sanction_list_individual,
    ).exists()
    if details_already_exists is True:
        return None
    return (
        ticket,
        ticket_details,
        GrievanceTicketProgramThrough(
            grievanceticket=ticket,
            program_id=marked_individual.program_id,
        ),
    )


def _resolve_individual_hit(
    individual_hit: Any,
    individuals_ids: set[str],
    possible_match_score: float,
    program: Program,
) -> Individual | None:
    if individuals_ids and individual_hit.id not in individuals_ids:
        return None
    if individual_hit.meta.score < possible_match_score:
        return None
    marked_individual = Individual.all_objects.filter(id=individual_hit.id).first()
    if not marked_individual:
        log.debug(f"Skipping individual with ID {individual_hit.id} as it does not exist in the database.")
        return None
    if marked_individual.program_id != program.id:
        log.debug(
            f"Skipping individual {marked_individual.unicef_id} with ID {marked_individual.id} "
            f"as it does not belong to program {program.id}."
        )
        return None
    return marked_individual


def _save_tickets(
    tickets_to_create: list[GrievanceTicket],
    tickets_programs: list,
    ticket_details_to_create: list[TicketSystemFlaggingDetails],
) -> None:
    GrievanceTicket.objects.bulk_create(tickets_to_create)
    grievance_ticket_program_through = GrievanceTicket.programs.through
    grievance_ticket_program_through.objects.bulk_create(tickets_programs)
    TicketSystemFlaggingDetails.objects.bulk_create(ticket_details_to_create)


@transaction.atomic
def check_against_sanction_list_pre_merge(
    program_id: str,
    individuals_ids: list[str] | None = None,
    sanction_list_individuals: Iterable[SanctionListIndividual] | None = None,
    registration_data_import: RegistrationDataImport | None = None,
    scope_to_registration_data_import: bool = True,
) -> None:
    program = Program.objects.get(id=program_id)
    sanction_lists = program.sanction_lists
    if not sanction_lists.exists():  # pragma: no cover
        log.debug(f"No sanction lists found for program {program_id}. Skipping check against sanction list.")
        return
    sanction_list_individuals_queryset = SanctionListIndividual.objects.filter(
        sanction_list__in=sanction_lists.all(),
        active=True,
    )
    if sanction_list_individuals is not None:  # pragma: no cover
        sanction_list_individuals_queryset = sanction_list_individuals_queryset.filter(
            id__in=sanction_list_individuals,
        )
    full_run = not individuals_ids
    if full_run:
        individuals_ids = Individual.objects.filter(program_id=program_id).values_list("id", flat=True)  # type: ignore
    ids_to_check = {str(ind_id) for ind_id in individuals_ids}
    scope_filter = _get_scope_filter(
        ids_to_check, full_run, registration_data_import, scope_to_registration_data_import
    )
    possible_match_score = config.SANCTION_LIST_MATCH_SCORE
    document = get_individual_doc(str(program.id))

    tickets_to_create = []
    ticket_details_to_create = []
    tickets_programs = []
    possible_matches = set()
    for sanction_list_individual in sanction_list_individuals_queryset:
        query_dict = _get_query_dict(sanction_list_individual, scope_filter)
        query = document.search().update_from_dict(query_dict)

        results = query.execute()
        for individual_hit in results:
            marked_individual = _resolve_individual_hit(individual_hit, ids_to_check, possible_match_score, program)
            if not marked_individual:  # pragma: no cover
                continue

            possible_matches.add(marked_individual.id)
            tickets_info = _generate_ticket(
                marked_individual,
                registration_data_import,
                sanction_list_individual,
            )
            if tickets_info:
                ticket, ticket_details, tickets_program = tickets_info
                tickets_to_create.append(ticket)
                ticket_details_to_create.append(ticket_details)
                tickets_programs.append(tickets_program)

            log.debug(
                f"SANCTION LIST INDIVIDUAL: {sanction_list_individual.full_name}"
                f" - reference number: {sanction_list_individual.reference_number}"
                f" Scores: ",
            )
            log.debug([(r.full_name, r.meta.score) for r in results])
    if full_run:
        cache.set(sanction_list_last_check_key(program_id), timezone.now(), None)

    possible_matches_individuals = evaluate_qs(
        Individual.objects.filter(
            id__in=possible_matches,
            sanction_list_possible_match=False,
            program_id=program.id,
        )
        .select_for_update()
        .order_by("pk")
    )
    possible_matches_individuals.update(sanction_list_possible_match=True)

    if full_run:
        # If we not pass individuals_ids, it means we want to check all individuals in the program.
        # So we know that individuals which are not found in the possible matches
        # need to be marked as not possible matches.
        not_possible_matches_individuals = evaluate_qs(
            Individual.objects.exclude(id__in=possible_matches)
            .filter(sanction_list_possible_match=True, program_id=program.id)
            .select_for_update()
            .order_by("pk")
        )
        not_possible_matches_individuals.update(sanction_list_possible_match=False)

    _save_tickets(tickets_to_create, tickets_programs, ticket_details_to_create)

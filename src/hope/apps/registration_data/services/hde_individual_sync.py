"""Tell the Deduplication Engine (HDE) about changes to individuals it holds as approved population.

Stub: messages are only logged. RabbitMQ publishing will replace the body of `_publish`.
"""

from collections import defaultdict
from functools import partial
import logging
from typing import cast

from django.db import transaction
from django.db.models import QuerySet

from hope.models import Individual

logger = logging.getLogger(__name__)

UPSERT = "upsert"
DELETE = "delete"


def notify_individuals_updated(individuals: QuerySet[Individual]) -> None:
    """Send an update once the current transaction commits.

    Soft-deleted individuals are skipped: an update would bring a deleted person back in HDE.
    """
    _notify(UPSERT, individuals.filter(is_removed=False))


def notify_individuals_deleted(individuals: QuerySet[Individual]) -> None:
    """Send a deletion once the current transaction commits. Call it before deleting the rows.

    Pass an `all_objects` queryset if soft-deleted individuals are being deleted too.
    """
    _notify(DELETE, individuals)


def _notify(operation: str, individuals: QuerySet[Individual]) -> None:
    cw_ids_by_program: dict[tuple[str, str], list[str]] = defaultdict(list)
    known_to_hde = individuals.filter(rdi_merge_status=Individual.MERGED, country_workspace_id__isnull=False).exclude(
        country_workspace_id=""
    )
    for business_area, program_code, cw_id in known_to_hde.values_list(
        "business_area__slug", "program__code", "country_workspace_id"
    ):
        cw_ids_by_program[business_area, program_code].append(cast("str", cw_id))

    # HDE takes one message per program.
    for (business_area, program_code), cw_ids in cw_ids_by_program.items():
        transaction.on_commit(partial(_publish, operation, business_area, program_code, cw_ids))


def _publish(operation: str, business_area: str, program_code: str, cw_ids: list[str]) -> None:
    logger.info(
        "[HDE sync stub] %s %s/%s: %s individual(s) %s", operation, business_area, program_code, len(cw_ids), cw_ids
    )

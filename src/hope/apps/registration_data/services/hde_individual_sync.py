"""Tell the Deduplication Engine (HDE) about changes to individuals it holds as approved population.

Changes are stored in an outbox (`HdeIndividualChange`) in the caller's transaction. Once it commits,
`PushHdeIndividualChanges` sends everything waiting there in batches.

Call these functions inside `transaction.atomic()`: they lock the individuals.
"""

from typing import cast

from django.db import transaction
from django.db.models import Q, QuerySet

from hope.apps.registration_data.celery_tasks import push_hde_individual_changes_async_task
from hope.apps.registration_data.tasks.push_hde_individual_changes import TEXT_FIELDS
from hope.models import BusinessArea, HdeIndividualChange, Individual

# HDE needs an update only when one of these changes.
BIOGRAPHIC_FIELDS = frozenset({*TEXT_FIELDS, "birth_date"})


def notify_individuals_updated(individuals: QuerySet[Individual]) -> None:
    """Send an update once the current transaction commits.

    Soft-deleted individuals are skipped: an update would bring a deleted person back in HDE.
    """
    _store(HdeIndividualChange.UPSERT, individuals.filter(is_removed=False))


def notify_individuals_deleted(individuals: QuerySet[Individual]) -> None:
    """Send a deletion once the current transaction commits. Call it before deleting the rows.

    Pass an `all_objects` queryset if soft-deleted individuals are being deleted too.
    """
    _store(HdeIndividualChange.DELETE, individuals)


def belong_to_country_workspace(individuals: QuerySet[Individual]) -> bool:
    """Whether anyone here has a CW ID or is in a Country Workspace only business area.

    Actions that don't notify HDE must not touch these people. Pass an `all_objects` queryset if the action
    reaches soft-deleted individuals too.
    """
    has_cw_id = Q(country_workspace_id__isnull=False) & ~Q(country_workspace_id="")
    in_cw_only_ba = Q(business_area__ingest_source=BusinessArea.IngestSource.COUNTRY_WORKSPACE_ONLY)
    return individuals.filter(has_cw_id | in_cw_only_ba).exists()


def _store(operation: str, individuals: QuerySet[Individual]) -> None:
    known_to_hde = individuals.filter(rdi_merge_status=Individual.MERGED, country_workspace_id__isnull=False).exclude(
        country_workspace_id=""
    )
    # Locked until commit, so versions of one individual grow in the order its changes are committed.
    locked = known_to_hde.select_for_update(of=("self",)).order_by("pk")
    changes = [
        HdeIndividualChange(program_id=program_id, country_workspace_id=cast("str", cw_id), operation=operation)
        for program_id, cw_id in locked.values_list("program_id", "country_workspace_id")
    ]
    if not changes:
        return
    HdeIndividualChange.objects.bulk_create(changes, batch_size=1000)
    transaction.on_commit(push_hde_individual_changes_async_task)

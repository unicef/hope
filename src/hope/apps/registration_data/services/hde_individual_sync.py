"""Tell the Deduplication Engine (HDE) about changes to individuals it holds as approved population.

Changes are stored in an outbox (`HdeIndividualChange`) in the caller's transaction. Once it commits,
`PushHdeIndividualChanges` sends everything waiting there in batches.
"""

from typing import cast

from django.db import connection, transaction
from django.db.models import QuerySet

from hope.apps.registration_data.celery_tasks import push_hde_individual_changes_async_task
from hope.models import HdeIndividualChange, Individual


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


def _store(operation: str, individuals: QuerySet[Individual]) -> None:
    known_to_hde = individuals.filter(rdi_merge_status=Individual.MERGED, country_workspace_id__isnull=False).exclude(
        country_workspace_id=""
    )
    changes = [
        HdeIndividualChange(program_id=program_id, country_workspace_id=cast("str", cw_id), operation=operation)
        for program_id, cw_id in known_to_hde.values_list("program_id", "country_workspace_id")
    ]
    if not changes:
        return
    HdeIndividualChange.objects.bulk_create(changes, batch_size=1000)
    _push_after_commit()


def _push_after_commit() -> None:
    """Queue one push per transaction, however many times changes were stored in it."""
    # Django drops callbacks of rolled back savepoints from this list, so a push found here will really run.
    already_scheduled = any(
        callback[1] is push_hde_individual_changes_async_task for callback in connection.run_on_commit
    )
    if not already_scheduled:
        transaction.on_commit(push_hde_individual_changes_async_task)

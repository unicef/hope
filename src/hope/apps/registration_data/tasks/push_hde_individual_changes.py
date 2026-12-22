from collections import defaultdict
import logging

from django.db import transaction

from hope.models import HdeIndividualChange, Program

logger = logging.getLogger(__name__)

# HDE recommends up to 1,000 changes per message.
BATCH_SIZE = 1000


def publish(program: Program, changes: dict[str, str]) -> None:
    """Log one program's changes, given as `{country_workspace_id: operation}`.

    Stub: publishing to RabbitMQ will replace the body. It must raise when publishing fails.
    """
    logger.info(
        "[HDE sync stub] %s/%s: %s change(s) %s", program.business_area.slug, program.code, len(changes), changes
    )


class PushHdeIndividualChanges:
    """Push everything waiting in the outbox to HDE, in batches.

    A batch is deleted only if all of it was published. After a failure it stays in the outbox and is pushed again.
    """

    def execute(self) -> None:
        while self._push_batch():
            pass

    @transaction.atomic
    def _push_batch(self) -> bool:
        # Rows locked by a push running in parallel are skipped, so no change is sent by both.
        batch = list(
            HdeIndividualChange.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("program__business_area")
            .order_by("id")[:BATCH_SIZE]
        )
        changes_by_program: dict[Program, dict[str, str]] = defaultdict(dict)
        for change in batch:
            # Oldest first, so the newest operation wins for each individual.
            changes_by_program[change.program][change.country_workspace_id] = change.operation

        for program, changes in changes_by_program.items():
            publish(program, changes)
        HdeIndividualChange.objects.filter(id__in=[change.id for change in batch]).delete()
        return bool(batch)

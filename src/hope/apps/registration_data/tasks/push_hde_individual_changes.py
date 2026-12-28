import logging
from typing import Any, cast

from django.conf import settings

from hope.apps.registration_data.api.hde_broker import HdeBroker, HdeBrokerConnectionError
from hope.models import HdeIndividualChange, Individual, Program

logger = logging.getLogger(__name__)

# HDE recommends up to 1,000 changes per message.
BATCH_SIZE = 1000

TEXT_FIELDS = (
    "full_name",
    "given_name",
    "middle_name",
    "family_name",
    "phone_no",
    "phone_no_alternative",
    "sex",
    "relationship",
)


class HdePushError(Exception):
    """Some programs could not be pushed. Their changes stay in the outbox."""


def build_message(program: Program, changes: list[HdeIndividualChange]) -> dict[str, Any]:
    """Build one program's message from its changes, given oldest first. At most one item per individual."""
    holders = _get_holders(program, {change.country_workspace_id for change in changes})
    items = {}
    for change in changes:
        holder = holders.get(change.country_workspace_id)
        is_update = change.operation == HdeIndividualChange.UPSERT
        # An update needs somebody to read the data from. A delete must not remove somebody who still holds the ID.
        if is_update != (holder is not None):
            continue
        item: dict[str, Any] = {
            "op": change.operation,
            "reference_pk": change.country_workspace_id,
            "version": change.version,
        }
        if holder is not None:
            item["payload"] = _build_payload(holder)
        items[change.country_workspace_id] = item
    return {
        "business_area": program.business_area.slug,
        "program_code": program.code,
        "items": list(items.values()),
    }


def _get_holders(program: Program, country_workspace_ids: set[str]) -> dict[str, Individual]:
    """Find whose data HDE should have under each ID.

    Withdrawn individuals may share an ID with an active one. The last one wins, so the active one is ordered last.
    """
    individuals = (
        Individual.objects.filter(program=program, country_workspace_id__in=country_workspace_ids)
        .only("country_workspace_id", "birth_date", *TEXT_FIELDS)
        .order_by("-withdrawn", "created_at", "id")
    )
    return {cast("str", individual.country_workspace_id): individual for individual in individuals}


def _build_payload(individual: Individual) -> dict[str, str]:
    """Return all biographic fields: HDE clears the ones left out."""
    return {
        **{field: str(getattr(individual, field)) for field in TEXT_FIELDS},
        "birth_date": individual.birth_date.isoformat(),
    }


class PushHdeIndividualChanges:
    """Push everything waiting in the outbox to HDE, in batches, one program at a time.

    A batch is deleted only once it was published. After a failure it stays in the outbox and is pushed again.
    """

    def execute(self) -> None:
        # `Program.objects` hides removed and invisible programs, their changes would never leave the outbox.
        programs = Program.all_objects.select_related("business_area").filter(
            pk__in=HdeIndividualChange.objects.values("program")
        )
        if not programs:
            return
        if not settings.DEDUPLICATION_ENGINE_BROKER_URL:
            logger.warning("DEDUPLICATION_ENGINE_BROKER_URL is not set, individual changes for HDE stay in the outbox")
            return

        failed = []
        with HdeBroker() as broker:
            for program in programs:
                try:
                    self._push_program(broker, program)
                except HdeBrokerConnectionError:
                    raise
                except Exception:
                    name = f"{program.business_area.slug}/{program.code}"
                    logger.exception("Pushing individual changes of %s to HDE failed", name)
                    failed.append(name)
        if failed:
            raise HdePushError(f"Individual changes not pushed to HDE for: {', '.join(failed)}")

    def _push_program(self, broker: HdeBroker, program: Program) -> None:
        while self._push_batch(broker, program):
            pass

    def _push_batch(self, broker: HdeBroker, program: Program) -> bool:
        # No lock or transaction, so a slow RabbitMQ holds nothing in the database. Parallel pushes may send a change
        # twice or out of order, which is safe: HDE skips a change older than the last one it applied.
        batch = list(HdeIndividualChange.objects.filter(program=program).order_by("version", "id")[:BATCH_SIZE])
        if not batch:
            return False
        message = build_message(program, batch)
        if message["items"]:
            broker.publish(message)
        HdeIndividualChange.objects.filter(id__in=[change.id for change in batch]).delete()
        return True

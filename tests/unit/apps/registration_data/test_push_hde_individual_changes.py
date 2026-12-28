from collections.abc import Callable
from datetime import date
import logging
from operator import itemgetter
from typing import Any
from unittest.mock import patch

from amqp.exceptions import MessageNacked, RecoverableConnectionError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.module_loading import import_string
from kombu import Queue
from kombu.message import Message
import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HdeIndividualChangeFactory,
    IndividualFactory,
    ProgramFactory,
)
from hope.apps.core.tasks_schedules import TASKS_SCHEDULES
from hope.apps.registration_data.api.hde_broker import HdeBrokerConnectionError
from hope.apps.registration_data.tasks import push_hde_individual_changes
from hope.apps.registration_data.tasks.push_hde_individual_changes import (
    HdePushError,
    PushHdeIndividualChanges,
    build_message,
)
from hope.models import HdeIndividualChange, Individual, Program

pytestmark = pytest.mark.django_db


@pytest.fixture
def program() -> Program:
    return ProgramFactory(business_area=BusinessAreaFactory(slug="afghanistan"), code="abc1")


@pytest.fixture
def other_program(program: Program) -> Program:
    return ProgramFactory(business_area=program.business_area, code="xyz2")


@pytest.fixture
def updated(program: Program) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(program=program, country_workspace_id="cw-1")


@pytest.fixture
def updated_again(updated: HdeIndividualChange) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(program=updated.program, country_workspace_id="cw-1")


@pytest.fixture
def deleted_after_update(updated: HdeIndividualChange) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(
        program=updated.program, country_workspace_id="cw-1", operation=HdeIndividualChange.DELETE
    )


@pytest.fixture
def deleted(program: Program) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(
        program=program, country_workspace_id="cw-2", operation=HdeIndividualChange.DELETE
    )


@pytest.fixture
def another_deleted(deleted: HdeIndividualChange) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(
        program=deleted.program, country_workspace_id="cw-4", operation=HdeIndividualChange.DELETE
    )


@pytest.fixture
def deleted_in_other_program(other_program: Program) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(
        program=other_program, country_workspace_id="cw-3", operation=HdeIndividualChange.DELETE
    )


@pytest.fixture
def updated_in_other_program(other_program: Program) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(program=other_program, country_workspace_id="cw-3")


@pytest.fixture
def individual(program: Program) -> Individual:
    return IndividualFactory(
        program=program,
        business_area=program.business_area,
        country_workspace_id="cw-1",
        full_name="Maria Anna Gonzales",
        given_name="Maria",
        middle_name="Anna",
        family_name="Gonzales",
        birth_date=date(1990, 5, 15),
        phone_no="+48 600 123 456",
        phone_no_alternative="",
        sex="FEMALE",
        relationship="HEAD",
    )


@pytest.fixture
def withdrawn_individual(individual: Individual) -> Individual:
    """Newer than the active individual, so only `withdrawn` tells them apart."""
    return IndividualFactory(
        program=individual.program,
        business_area=individual.business_area,
        country_workspace_id="cw-1",
        full_name="Withdrawn Person",
        withdrawn=True,
    )


@pytest.fixture
def deleted_in_hidden_program(request: pytest.FixtureRequest) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(program=ProgramFactory(**request.param), operation=HdeIndividualChange.DELETE)


def test_execute_publishes_one_message_per_program(
    individual: Individual,
    updated: HdeIndividualChange,
    deleted: HdeIndividualChange,
    deleted_in_other_program: HdeIndividualChange,
    receive_from_hde_queue: Callable[[], list[Message]],
) -> None:
    PushHdeIndividualChanges().execute()

    first, second = sorted(
        (message.decode()["payload"] for message in receive_from_hde_queue()), key=itemgetter("program_code")
    )
    assert (first["business_area"], first["program_code"]) == ("afghanistan", "abc1")
    assert [(item["op"], item["reference_pk"]) for item in first["items"]] == [("upsert", "cw-1"), ("delete", "cw-2")]
    assert (second["business_area"], second["program_code"]) == ("afghanistan", "xyz2")
    assert [(item["op"], item["reference_pk"]) for item in second["items"]] == [("delete", "cw-3")]


def test_execute_empties_outbox(
    deleted: HdeIndividualChange, deleted_in_other_program: HdeIndividualChange, hde_queue: Queue
) -> None:
    PushHdeIndividualChanges().execute()

    assert not HdeIndividualChange.objects.exists()


@pytest.mark.parametrize("deleted_in_hidden_program", [{"is_removed": True}, {"is_visible": False}], indirect=True)
def test_execute_publishes_changes_of_hidden_program(
    deleted_in_hidden_program: HdeIndividualChange, receive_from_hde_queue: Callable[[], list[Message]]
) -> None:
    PushHdeIndividualChanges().execute()

    assert len(receive_from_hde_queue()) == 1
    assert not HdeIndividualChange.objects.exists()


def test_execute_sends_no_message_when_nothing_is_left_to_say(
    updated: HdeIndividualChange, receive_from_hde_queue: Callable[[], list[Message]]
) -> None:
    PushHdeIndividualChanges().execute()

    assert receive_from_hde_queue() == []
    assert not HdeIndividualChange.objects.exists()


def test_execute_splits_changes_into_batches(
    deleted: HdeIndividualChange,
    another_deleted: HdeIndividualChange,
    receive_from_hde_queue: Callable[[], list[Message]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(push_hde_individual_changes, "BATCH_SIZE", 1)

    PushHdeIndividualChanges().execute()

    messages = [message.decode()["payload"]["items"] for message in receive_from_hde_queue()]
    assert [[item["reference_pk"] for item in items] for items in messages] == [["cw-2"], ["cw-4"]]


def test_execute_opens_no_transaction_and_locks_nothing(deleted: HdeIndividualChange, hde_queue: Queue) -> None:
    with CaptureQueriesContext(connection) as queries:
        PushHdeIndividualChanges().execute()

    statements = "\n".join(query["sql"] for query in queries.captured_queries)
    assert "DELETE FROM" in statements
    assert "SAVEPOINT" not in statements
    assert "FOR UPDATE" not in statements


def test_execute_keeps_changes_when_broker_is_unreachable(deleted: HdeIndividualChange, settings: Any) -> None:
    settings.DEDUPLICATION_ENGINE_BROKER_URL = "amqp://guest:guest@127.0.0.1:1//"

    with pytest.raises(HdeBrokerConnectionError):
        PushHdeIndividualChanges().execute()

    assert HdeIndividualChange.objects.get() == deleted


def test_execute_does_not_connect_when_outbox_is_empty(settings: Any) -> None:
    settings.DEDUPLICATION_ENGINE_BROKER_URL = "amqp://guest:guest@127.0.0.1:1//"

    PushHdeIndividualChanges().execute()


def test_execute_keeps_changes_and_warns_when_broker_is_not_configured(
    deleted: HdeIndividualChange, settings: Any, caplog: pytest.LogCaptureFixture
) -> None:
    settings.DEDUPLICATION_ENGINE_BROKER_URL = ""
    caplog.set_level(logging.WARNING, logger="hope.apps.registration_data.tasks.push_hde_individual_changes")

    PushHdeIndividualChanges().execute()

    assert HdeIndividualChange.objects.get() == deleted
    assert [record.levelname for record in caplog.records] == ["WARNING"]


def test_execute_keeps_only_changes_of_program_that_failed(
    deleted: HdeIndividualChange, deleted_in_other_program: HdeIndividualChange, hde_queue: Queue
) -> None:
    with (
        patch("kombu.transport.memory.Channel.basic_publish", side_effect=[MessageNacked(), None]),
        pytest.raises(HdePushError) as error,
    ):
        PushHdeIndividualChanges().execute()

    # Programs are pushed in no particular order, so either one may be the one that fails.
    kept = HdeIndividualChange.objects.get()
    assert str(error.value) == f"Individual changes not pushed to HDE for: afghanistan/{kept.program.code}"


def test_execute_stops_at_first_connection_error(
    deleted: HdeIndividualChange, deleted_in_other_program: HdeIndividualChange, hde_queue: Queue
) -> None:
    with (
        patch(
            "kombu.transport.memory.Channel.basic_publish", side_effect=RecoverableConnectionError("connection lost")
        ) as basic_publish,
        pytest.raises(HdeBrokerConnectionError),
    ):
        PushHdeIndividualChanges().execute()

    assert basic_publish.call_count == 1
    assert HdeIndividualChange.objects.count() == 2


def test_periodic_push_sends_changes_waiting_in_outbox(
    deleted: HdeIndividualChange,
    receive_from_hde_queue: Callable[[], list[Message]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        import_string(TASKS_SCHEDULES["periodic_push_hde_individual_changes_async_task"]["task"])()

    assert len(receive_from_hde_queue()) == 1
    assert not HdeIndividualChange.objects.exists()


def test_periodic_push_runs_every_15_minutes() -> None:
    schedule = TASKS_SCHEDULES["periodic_push_hde_individual_changes_async_task"]["schedule"]

    assert schedule.minute == {0, 15, 30, 45}
    assert schedule.hour == set(range(24))


def test_build_message_for_update_contains_all_biographic_fields(
    individual: Individual, updated: HdeIndividualChange
) -> None:
    message = build_message(updated.program, [updated])

    assert message == {
        "business_area": "afghanistan",
        "program_code": "abc1",
        "items": [
            {
                "op": "upsert",
                "reference_pk": "cw-1",
                "version": updated.version,
                "payload": {
                    "full_name": "Maria Anna Gonzales",
                    "given_name": "Maria",
                    "middle_name": "Anna",
                    "family_name": "Gonzales",
                    "birth_date": "1990-05-15",
                    "phone_no": "+48600123456",
                    "phone_no_alternative": "",
                    "sex": "FEMALE",
                    "relationship": "HEAD",
                },
            }
        ],
    }


def test_build_message_for_delete_has_no_payload(deleted_after_update: HdeIndividualChange) -> None:
    message = build_message(deleted_after_update.program, [deleted_after_update])

    assert message["items"] == [{"op": "delete", "reference_pk": "cw-1", "version": deleted_after_update.version}]


def test_build_message_for_repeated_update_keeps_newest_version(
    individual: Individual, updated: HdeIndividualChange, updated_again: HdeIndividualChange
) -> None:
    message = build_message(updated.program, [updated, updated_again])

    assert [item["version"] for item in message["items"]] == [updated_again.version]


def test_build_message_skips_update_of_individual_that_is_gone(updated: HdeIndividualChange) -> None:
    message = build_message(updated.program, [updated])

    assert message["items"] == []


def test_build_message_for_update_of_shared_cw_id_uses_active_individual(
    withdrawn_individual: Individual, updated: HdeIndividualChange
) -> None:
    message = build_message(updated.program, [updated])

    assert [item["payload"]["full_name"] for item in message["items"]] == ["Maria Anna Gonzales"]


def test_build_message_skips_delete_while_another_individual_holds_the_cw_id(
    individual: Individual, deleted_after_update: HdeIndividualChange
) -> None:
    message = build_message(deleted_after_update.program, [deleted_after_update])

    assert message["items"] == []


def test_build_message_keeps_update_when_newer_delete_of_shared_cw_id_is_skipped(
    individual: Individual, updated: HdeIndividualChange, deleted_after_update: HdeIndividualChange
) -> None:
    message = build_message(updated.program, [updated, deleted_after_update])

    assert [(item["op"], item["version"]) for item in message["items"]] == [("upsert", updated.version)]


def test_build_message_ignores_individual_with_same_cw_id_in_other_program(
    individual: Individual, updated_in_other_program: HdeIndividualChange
) -> None:
    updated_in_other_program.country_workspace_id = individual.country_workspace_id

    message = build_message(updated_in_other_program.program, [updated_in_other_program])

    assert message["items"] == []

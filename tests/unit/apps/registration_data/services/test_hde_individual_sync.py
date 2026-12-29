from collections.abc import Callable
from typing import Any

from django.core.cache import cache
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from kombu import Queue
from kombu.message import Message
import pytest

from extras.test_utils.factories import BusinessAreaFactory, IndividualFactory, ProgramFactory
from hope.apps.registration_data.api.hde_broker import HdeBrokerConnectionError
from hope.apps.registration_data.celery_tasks import (
    HDE_PUSH_WAITING_KEY,
    push_hde_individual_changes_async_task_action,
)
from hope.apps.registration_data.services.hde_individual_sync import (
    notify_individuals_deleted,
    notify_individuals_updated,
)
from hope.models import AsyncRetryJob, HdeIndividualChange, Individual, Program

pytestmark = pytest.mark.django_db


@pytest.fixture
def program() -> Program:
    return ProgramFactory(business_area=BusinessAreaFactory(slug="afghanistan"), code="abc1")


@pytest.fixture
def other_program(program: Program) -> Program:
    return ProgramFactory(business_area=program.business_area, code="xyz2")


@pytest.fixture
def individual(program: Program) -> Individual:
    return IndividualFactory(program=program, business_area=program.business_area, country_workspace_id="cw-1")


@pytest.fixture
def individual_in_other_program(other_program: Program) -> Individual:
    return IndividualFactory(
        program=other_program, business_area=other_program.business_area, country_workspace_id="cw-2"
    )


@pytest.fixture
def soft_deleted_individual(program: Program) -> Individual:
    return IndividualFactory(
        program=program,
        business_area=program.business_area,
        country_workspace_id="cw-3",
        is_removed=True,
        removed_date=timezone.now(),
    )


@pytest.fixture
def individual_unknown_to_hde(request: pytest.FixtureRequest, program: Program) -> Individual:
    return IndividualFactory(program=program, business_area=program.business_area, **request.param)


@pytest.fixture
def database_clock_microseconds() -> Callable[[], int]:
    def read() -> int:
        with connection.cursor() as cursor:
            cursor.execute("SELECT (EXTRACT(EPOCH FROM clock_timestamp()) * 1000000)::bigint")
            return cursor.fetchone()[0]

    return read


def test_notify_individuals_updated_stores_changes_with_their_program(
    individual: Individual, individual_in_other_program: Individual
) -> None:
    notify_individuals_updated(Individual.objects.all())

    assert set(HdeIndividualChange.objects.values_list("program", "country_workspace_id", "operation")) == {
        (individual.program_id, "cw-1", "upsert"),
        (individual_in_other_program.program_id, "cw-2", "upsert"),
    }


def test_notify_individuals_deleted_stores_change_that_outlives_the_individual(individual: Individual) -> None:
    notify_individuals_deleted(Individual.all_objects.filter(id=individual.id))
    individual.delete(soft=False)

    change = HdeIndividualChange.objects.get()
    assert (change.program_id, change.country_workspace_id, change.operation) == (
        individual.program_id,
        "cw-1",
        "delete",
    )


def test_notify_individuals_updated_pushes_changes_after_commit(
    individual: Individual,
    receive_from_hde_queue: Callable[[], list[Message]],
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        notify_individuals_updated(Individual.objects.filter(id=individual.id))

    (message,) = receive_from_hde_queue()
    (item,) = message.decode()["payload"]["items"]
    assert (item["op"], item["reference_pk"]) == ("upsert", "cw-1")
    assert not HdeIndividualChange.objects.exists()


def test_notify_called_repeatedly_in_one_transaction_queues_one_push(
    individual: Individual,
    individual_in_other_program: Individual,
    hde_queue: Queue,
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        notify_individuals_updated(Individual.objects.filter(id=individual.id))
        notify_individuals_updated(Individual.objects.filter(id=individual_in_other_program.id))
        notify_individuals_deleted(Individual.objects.filter(id=individual.id))

    assert AsyncRetryJob.objects.filter(job_name="push_hde_individual_changes_async_task").count() == 1
    assert not HdeIndividualChange.objects.exists()


def test_notify_after_rolled_back_savepoint_still_queues_push(
    individual: Individual,
    individual_in_other_program: Individual,
    hde_queue: Queue,
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        with transaction.atomic():
            notify_individuals_updated(Individual.objects.filter(id=individual.id))
            transaction.set_rollback(True)
        notify_individuals_updated(Individual.objects.filter(id=individual_in_other_program.id))

    assert AsyncRetryJob.objects.filter(job_name="push_hde_individual_changes_async_task").count() == 1
    assert not HdeIndividualChange.objects.exists()


def test_notify_queues_no_push_while_one_is_waiting(
    individual: Individual, django_capture_on_commit_callbacks: Any
) -> None:
    cache.set(HDE_PUSH_WAITING_KEY, True)

    with django_capture_on_commit_callbacks(execute=True):
        notify_individuals_updated(Individual.objects.filter(id=individual.id))

    assert not AsyncRetryJob.objects.filter(job_name="push_hde_individual_changes_async_task").exists()
    assert HdeIndividualChange.objects.count() == 1


def test_push_that_fails_lets_next_change_queue_another(individual: Individual, settings: Any) -> None:
    settings.DEDUPLICATION_ENGINE_BROKER_URL = "amqp://guest:guest@127.0.0.1:1//"
    notify_individuals_updated(Individual.objects.filter(id=individual.id))
    cache.set(HDE_PUSH_WAITING_KEY, True)

    with pytest.raises(HdeBrokerConnectionError):
        push_hde_individual_changes_async_task_action(AsyncRetryJob())

    assert cache.get(HDE_PUSH_WAITING_KEY) is None


@pytest.mark.parametrize("notify", [notify_individuals_updated, notify_individuals_deleted])
@pytest.mark.parametrize(
    "individual_unknown_to_hde",
    [
        pytest.param({"country_workspace_id": None}, id="no-cw-id"),
        pytest.param({"country_workspace_id": ""}, id="empty-cw-id"),
        pytest.param({"country_workspace_id": "cw-4", "rdi_merge_status": Individual.PENDING}, id="pending"),
    ],
    indirect=True,
)
def test_notify_does_nothing_for_individual_unknown_to_hde(
    notify: Any, individual_unknown_to_hde: Individual, django_capture_on_commit_callbacks: Any
) -> None:
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        notify(Individual.all_objects.filter(id=individual_unknown_to_hde.id))

    assert not HdeIndividualChange.objects.exists()
    assert callbacks == []


def test_notify_individuals_updated_skips_soft_deleted_individual(soft_deleted_individual: Individual) -> None:
    notify_individuals_updated(Individual.all_objects.filter(id=soft_deleted_individual.id))

    assert not HdeIndividualChange.objects.exists()


def test_notify_individuals_deleted_stores_soft_deleted_individual(soft_deleted_individual: Individual) -> None:
    notify_individuals_deleted(Individual.all_objects.filter(id=soft_deleted_individual.id))

    assert HdeIndividualChange.objects.get().country_workspace_id == "cw-3"


def test_notify_individuals_updated_stores_database_time_in_microseconds_as_version(
    individual: Individual, database_clock_microseconds: Callable[[], int]
) -> None:
    before = database_clock_microseconds()

    notify_individuals_updated(Individual.objects.filter(id=individual.id))

    assert before <= HdeIndividualChange.objects.get().version <= database_clock_microseconds()


def test_notify_twice_in_one_transaction_stores_growing_versions(individual: Individual) -> None:
    notify_individuals_updated(Individual.objects.filter(id=individual.id))
    notify_individuals_deleted(Individual.objects.filter(id=individual.id))

    update_version, delete_version = HdeIndividualChange.objects.order_by("id").values_list("version", flat=True)
    assert update_version < delete_version


def test_notify_individuals_deleted_locks_individuals_before_storing_changes(individual: Individual) -> None:
    with CaptureQueriesContext(connection) as queries:
        notify_individuals_deleted(Individual.objects.filter(id=individual.id))

    lock, insert = [query["sql"] for query in queries.captured_queries]
    assert lock.endswith('FOR UPDATE OF "household_individual"')
    assert insert.startswith('INSERT INTO "registration_data_hdeindividualchange"')

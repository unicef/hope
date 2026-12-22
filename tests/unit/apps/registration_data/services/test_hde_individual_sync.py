import logging
from typing import Any

from django.utils import timezone
import pytest

from extras.test_utils.factories import BusinessAreaFactory, IndividualFactory, ProgramFactory
from hope.apps.registration_data.services.hde_individual_sync import (
    notify_individuals_deleted,
    notify_individuals_updated,
)
from hope.models import Individual, Program

pytestmark = pytest.mark.django_db

LOGGER_NAME = "hope.apps.registration_data.services.hde_individual_sync"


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


def test_notify_individuals_updated_publishes_cw_ids_with_program(
    individual: Individual, caplog: pytest.LogCaptureFixture, django_capture_on_commit_callbacks: Any
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    with django_capture_on_commit_callbacks(execute=True):
        notify_individuals_updated(Individual.objects.filter(id=individual.id))

    assert caplog.messages == ["[HDE sync stub] upsert afghanistan/abc1: 1 individual(s) ['cw-1']"]


def test_notify_individuals_deleted_publishes_cw_ids_of_individuals_deleted_after_the_call(
    individual: Individual, caplog: pytest.LogCaptureFixture, django_capture_on_commit_callbacks: Any
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    with django_capture_on_commit_callbacks(execute=True):
        notify_individuals_deleted(Individual.all_objects.filter(id=individual.id))
        individual.delete(soft=False)

    # The hard delete itself queues other jobs, which log too.
    assert "[HDE sync stub] delete afghanistan/abc1: 1 individual(s) ['cw-1']" in caplog.messages


def test_notify_individuals_updated_publishes_nothing_before_commit(
    individual: Individual, caplog: pytest.LogCaptureFixture, django_capture_on_commit_callbacks: Any
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        notify_individuals_updated(Individual.objects.filter(id=individual.id))

    assert len(callbacks) == 1
    assert caplog.messages == []


def test_notify_individuals_updated_publishes_one_message_per_program(
    individual: Individual,
    individual_in_other_program: Individual,
    caplog: pytest.LogCaptureFixture,
    django_capture_on_commit_callbacks: Any,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    with django_capture_on_commit_callbacks(execute=True):
        notify_individuals_updated(Individual.objects.all())

    assert sorted(caplog.messages) == [
        "[HDE sync stub] upsert afghanistan/abc1: 1 individual(s) ['cw-1']",
        "[HDE sync stub] upsert afghanistan/xyz2: 1 individual(s) ['cw-2']",
    ]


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
def test_notify_skips_individuals_unknown_to_hde(
    notify: Any, individual_unknown_to_hde: Individual, django_capture_on_commit_callbacks: Any
) -> None:
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        notify(Individual.all_objects.filter(id=individual_unknown_to_hde.id))

    assert callbacks == []


def test_notify_individuals_updated_skips_soft_deleted_individual(
    soft_deleted_individual: Individual, django_capture_on_commit_callbacks: Any
) -> None:
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        notify_individuals_updated(Individual.all_objects.filter(id=soft_deleted_individual.id))

    assert callbacks == []


def test_notify_individuals_deleted_publishes_soft_deleted_individual(
    soft_deleted_individual: Individual, caplog: pytest.LogCaptureFixture, django_capture_on_commit_callbacks: Any
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    with django_capture_on_commit_callbacks(execute=True):
        notify_individuals_deleted(Individual.all_objects.filter(id=soft_deleted_individual.id))

    assert caplog.messages == ["[HDE sync stub] delete afghanistan/abc1: 1 individual(s) ['cw-3']"]

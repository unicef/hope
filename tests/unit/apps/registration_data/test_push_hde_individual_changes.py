import logging

import pytest

from extras.test_utils.factories import BusinessAreaFactory, HdeIndividualChangeFactory, ProgramFactory
from hope.apps.registration_data.tasks import push_hde_individual_changes
from hope.apps.registration_data.tasks.push_hde_individual_changes import PushHdeIndividualChanges
from hope.models import HdeIndividualChange, Program

pytestmark = pytest.mark.django_db

LOGGER_NAME = "hope.apps.registration_data.tasks.push_hde_individual_changes"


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
def another_updated(updated: HdeIndividualChange) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(program=updated.program, country_workspace_id="cw-2")


@pytest.fixture
def updated_in_other_program(other_program: Program) -> HdeIndividualChange:
    return HdeIndividualChangeFactory(program=other_program, country_workspace_id="cw-3")


def test_execute_publishes_one_message_per_program(
    updated: HdeIndividualChange,
    another_updated: HdeIndividualChange,
    updated_in_other_program: HdeIndividualChange,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    PushHdeIndividualChanges().execute()

    assert sorted(caplog.messages) == [
        "[HDE sync stub] afghanistan/abc1: 2 change(s) {'cw-1': 'upsert', 'cw-2': 'upsert'}",
        "[HDE sync stub] afghanistan/xyz2: 1 change(s) {'cw-3': 'upsert'}",
    ]


def test_execute_empties_outbox(updated: HdeIndividualChange, updated_in_other_program: HdeIndividualChange) -> None:
    PushHdeIndividualChanges().execute()

    assert not HdeIndividualChange.objects.exists()


def test_execute_publishes_repeated_update_once(
    updated_again: HdeIndividualChange, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    PushHdeIndividualChanges().execute()

    assert caplog.messages == ["[HDE sync stub] afghanistan/abc1: 1 change(s) {'cw-1': 'upsert'}"]


def test_execute_publishes_only_delete_for_individual_updated_then_deleted(
    deleted_after_update: HdeIndividualChange, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)

    PushHdeIndividualChanges().execute()

    assert caplog.messages == ["[HDE sync stub] afghanistan/abc1: 1 change(s) {'cw-1': 'delete'}"]


def test_execute_splits_changes_into_batches(
    updated: HdeIndividualChange,
    another_updated: HdeIndividualChange,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)
    monkeypatch.setattr(push_hde_individual_changes, "BATCH_SIZE", 1)

    PushHdeIndividualChanges().execute()

    assert caplog.messages == [
        "[HDE sync stub] afghanistan/abc1: 1 change(s) {'cw-1': 'upsert'}",
        "[HDE sync stub] afghanistan/abc1: 1 change(s) {'cw-2': 'upsert'}",
    ]


def test_execute_keeps_changes_when_publishing_fails(
    updated: HdeIndividualChange, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broker_down(*args: object) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr(push_hde_individual_changes, "publish", broker_down)

    with pytest.raises(ConnectionError, match="broker down"):
        PushHdeIndividualChanges().execute()

    assert HdeIndividualChange.objects.get() == updated

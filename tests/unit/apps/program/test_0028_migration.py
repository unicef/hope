from datetime import UTC, datetime
import importlib
from typing import Any

from django.apps import apps as django_apps
from django.contrib.admin.models import CHANGE, LogEntry as AdminLogEntry
from django.contrib.contenttypes.models import ContentType
from freezegun import freeze_time
import pytest

from extras.test_utils.factories import BusinessAreaFactory, LogEntryFactory, ProgramFactory, UserFactory
from hope.models import BusinessArea, LogEntry, Program, User

migration_module = importlib.import_module("hope.apps.program.migrations.0028_migration")

pytestmark = [pytest.mark.django_db, pytest.mark.enable_activity_log]


@pytest.fixture
def afghanistan(db: Any) -> BusinessArea:
    return BusinessAreaFactory(name="Afghanistan", slug="afghanistan")


@pytest.fixture
def admin_user(db: Any) -> User:
    return UserFactory()


@pytest.fixture
def program_content_type(db: Any) -> ContentType:
    return ContentType.objects.get_for_model(Program)


@pytest.fixture
def finished_program(afghanistan: BusinessArea) -> Program:
    program = ProgramFactory(business_area=afghanistan, status=Program.FINISHED)
    Program.objects.filter(pk=program.pk).update(finished_at=None)
    return program


@pytest.fixture
def active_program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan, status=Program.ACTIVE)


@pytest.fixture
def finished_in_activity_log(afghanistan: BusinessArea, finished_program: Program) -> LogEntry:
    log_entry = LogEntryFactory(
        action=LogEntry.UPDATE,
        content_object=finished_program,
        business_area=afghanistan,
        changes={"status": {"from": "ACTIVE", "to": "FINISHED"}},
    )
    LogEntry.objects.filter(pk=log_entry.pk).update(timestamp=datetime(2026, 3, 2, 9, 0, tzinfo=UTC))
    return log_entry


@pytest.fixture
def reactivated_in_activity_log(
    afghanistan: BusinessArea, finished_program: Program, finished_in_activity_log: LogEntry
) -> LogEntry:
    log_entry = LogEntryFactory(
        action=LogEntry.UPDATE,
        content_object=finished_program,
        business_area=afghanistan,
        changes={"status": {"from": "FINISHED", "to": "ACTIVE"}},
    )
    LogEntry.objects.filter(pk=log_entry.pk).update(timestamp=datetime(2026, 4, 1, 9, 0, tzinfo=UTC))
    return log_entry


@pytest.fixture
def status_changed_in_admin(
    admin_user: User, program_content_type: ContentType, finished_program: Program
) -> AdminLogEntry:
    return AdminLogEntry.objects.create(
        action_time=datetime(2026, 5, 4, 9, 0, tzinfo=UTC),
        user=admin_user,
        content_type=program_content_type,
        object_id=str(finished_program.pk),
        object_repr=finished_program.name,
        action_flag=CHANGE,
        change_message='[{"changed": {"fields": ["Status"]}}]',
    )


@pytest.fixture
def name_changed_in_admin(
    admin_user: User, program_content_type: ContentType, finished_program: Program
) -> AdminLogEntry:
    return AdminLogEntry.objects.create(
        action_time=datetime(2026, 5, 4, 9, 0, tzinfo=UTC),
        user=admin_user,
        content_type=program_content_type,
        object_id=str(finished_program.pk),
        object_repr=finished_program.name,
        action_flag=CHANGE,
        change_message='[{"changed": {"fields": ["Name"]}}]',
    )


@pytest.fixture
def admin_status_change_after_activity_log_finish(
    finished_in_activity_log: LogEntry, status_changed_in_admin: AdminLogEntry
) -> AdminLogEntry:
    return status_changed_in_admin


@pytest.fixture
def activity_log_finish_after_admin_status_change(
    afghanistan: BusinessArea, finished_program: Program, status_changed_in_admin: AdminLogEntry
) -> LogEntry:
    log_entry = LogEntryFactory(
        action=LogEntry.UPDATE,
        content_object=finished_program,
        business_area=afghanistan,
        changes={"status": {"from": "ACTIVE", "to": "FINISHED"}},
    )
    LogEntry.objects.filter(pk=log_entry.pk).update(timestamp=datetime(2026, 6, 1, 9, 0, tzinfo=UTC))
    return log_entry


@pytest.mark.parametrize(
    ("log_fixture_name", "expected_finished_at"),
    [
        pytest.param(
            "finished_in_activity_log",
            datetime(2026, 3, 2, 9, 0, tzinfo=UTC),
            id="finish-in-activity-log",
        ),
        pytest.param(
            "status_changed_in_admin",
            datetime(2026, 5, 4, 9, 0, tzinfo=UTC),
            id="status-change-in-admin-log",
        ),
        pytest.param(
            "admin_status_change_after_activity_log_finish",
            datetime(2026, 5, 4, 9, 0, tzinfo=UTC),
            id="later-admin-log-wins",
        ),
        pytest.param(
            "activity_log_finish_after_admin_status_change",
            datetime(2026, 6, 1, 9, 0, tzinfo=UTC),
            id="later-activity-log-wins",
        ),
        pytest.param(
            "finished_program",
            datetime(2026, 12, 18, 10, 0, tzinfo=UTC),
            id="no-log-uses-migration-time",
        ),
        pytest.param(
            "reactivated_in_activity_log",
            datetime(2026, 12, 18, 10, 0, tzinfo=UTC),
            id="last-logged-change-not-a-finish-uses-migration-time",
        ),
        pytest.param(
            "name_changed_in_admin",
            datetime(2026, 12, 18, 10, 0, tzinfo=UTC),
            id="admin-change-of-other-field-uses-migration-time",
        ),
    ],
)
@freeze_time("2026-12-18 10:00:00")
def test_backfill_sets_finished_at_from_latest_status_change(
    request: pytest.FixtureRequest,
    finished_program: Program,
    log_fixture_name: str,
    expected_finished_at: datetime,
) -> None:
    request.getfixturevalue(log_fixture_name)

    migration_module.backfill_finished_at(django_apps, None)

    finished_program.refresh_from_db()
    assert finished_program.finished_at == expected_finished_at


def test_backfill_leaves_finished_at_of_active_program_empty(active_program: Program) -> None:
    migration_module.backfill_finished_at(django_apps, None)

    active_program.refresh_from_db()
    assert active_program.finished_at is None

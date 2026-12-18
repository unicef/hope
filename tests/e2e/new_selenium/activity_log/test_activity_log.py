from collections.abc import Callable

from django.contrib.contenttypes.models import ContentType
import pytest

from extras.test_utils.factories import LogEntryFactory
from extras.test_utils.factories.program import ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BusinessArea, LogEntry, Program, User

pytestmark = pytest.mark.django_db()


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, status=Program.FINISHED)


@pytest.fixture
def active_program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, status=Program.ACTIVE, cycle=False)


@pytest.fixture
def log_entry(program: Program, create_super_user: User) -> LogEntry:
    return LogEntryFactory(
        action=LogEntry.UPDATE,
        business_area=program.business_area,
        programs=[program],
        user=create_super_user,
        content_type=ContentType.objects.get_for_model(Program),
        object_id=program.id,
        object_repr=str(program),
        changes={"status": {"from": Program.ACTIVE, "to": Program.FINISHED}},
    )


def programme_log_url(program: Program) -> str:
    return f"/{program.business_area.slug}/programs/{program.code}/activity-log"


def programme_details_url(program: Program) -> str:
    return f"/{program.business_area.slug}/programs/{program.code}/details/{program.code}"


def all_programmes_url(program: Program) -> str:
    return f"/{program.business_area.slug}/programs/all/list"


def all_programmes_log_url(program: Program) -> str:
    return f"/{program.business_area.slug}/programs/all/activity-log"


@pytest.mark.parametrize(
    "build_url",
    [
        pytest.param(programme_log_url, id="programme-log"),
        pytest.param(all_programmes_log_url, id="activity-log"),
    ],
)
def test_activity_log_lists_entry(
    log_entry: LogEntry,
    program: Program,
    login: HopeTestBrowser,
    build_url: Callable[[Program], str],
) -> None:
    login.open(build_url(program))

    login.assert_exact_text("Activity Log", 'h5[data-cy="page-header-title"]', timeout=60)
    login.assert_exact_text("Update", '[data-cy="action-cell"]')
    login.assert_exact_text(log_entry.timestamp.strftime("%-d %b %Y %-I:%M %p"), '[data-cy="timestamp-cell"]')
    login.assert_exact_text(f"{log_entry.user.first_name} {log_entry.user.last_name}", '[data-cy="user-cell"]')
    login.assert_exact_text("Programme", '[data-cy="content-type-cell"]')
    login.assert_exact_text(str(program.id), '[data-cy="object-representation-cell"]')
    login.assert_exact_text("status", '[data-cy="change-key-cell"]')
    login.assert_exact_text("ACTIVE", '[data-cy="from-value-cell"]')
    login.assert_exact_text("FINISHED", '[data-cy="to-value-cell"]')
    login.assert_exact_text("Rows per page:\n20\n1–1 of 1", '[data-cy="table-pagination"]')


@pytest.mark.parametrize(
    ("build_start_url", "nav_item"),
    [
        pytest.param(programme_details_url, "Programme Log", id="programme-log"),
        pytest.param(all_programmes_url, "Activity Log", id="activity-log"),
    ],
)
def test_finishing_programme_is_logged(
    active_program: Program,
    create_super_user: User,
    login: HopeTestBrowser,
    build_start_url: Callable[[Program], str],
    nav_item: str,
) -> None:
    login.open(programme_details_url(active_program))
    login.click('button[data-cy="button-finish-program"]')
    login.click('div[role="dialog"] button[data-cy="button-finish-program"]')
    login.wait_for_text("FINISHED", 'div[data-cy="status-container"]')

    login.open(build_start_url(active_program))
    login.click(f'a[data-cy="nav-{nav_item}"]')

    login.assert_exact_text("Activity Log", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("Update", '[data-cy="action-cell"]')
    log_entry = LogEntry.objects.get(object_id=active_program.id)
    login.assert_exact_text(log_entry.timestamp.strftime("%-d %b %Y %-I:%M %p"), '[data-cy="timestamp-cell"]')
    login.assert_exact_text(f"{create_super_user.first_name} {create_super_user.last_name}", '[data-cy="user-cell"]')
    login.assert_exact_text("Programme", '[data-cy="content-type-cell"]')
    login.assert_exact_text(str(active_program.id), '[data-cy="object-representation-cell"]')
    login.assert_exact_text("status", '[data-cy="change-key-cell"]')
    login.assert_exact_text("ACTIVE", '[data-cy="from-value-cell"]')
    login.assert_exact_text("FINISHED", '[data-cy="to-value-cell"]')
    login.assert_exact_text("Rows per page:\n20\n1–1 of 1", '[data-cy="table-pagination"]')

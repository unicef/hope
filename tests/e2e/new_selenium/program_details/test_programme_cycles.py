from datetime import date

import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, Program, User

from .conftest import days_from_today, details_url

pytestmark = pytest.mark.django_db()

CYCLE_PERMISSIONS = (
    Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    Permissions.PM_PROGRAMME_CYCLE_CREATE,
    Permissions.PM_PROGRAMME_CYCLE_UPDATE,
    Permissions.PM_PROGRAMME_CYCLE_DELETE,
)


def row_cell(index: int, cell: str) -> str:
    return f'tr[data-cy="program-cycle-row"]:nth-of-type({index}) td[data-cy="program-cycle-{cell}"]'


def open_programme(browser: HopeTestBrowser, program: Program, rows: int) -> None:
    browser.login(username="noperm_user")
    browser.open(details_url(program))
    browser.wait_for_element_visible(f'tr[data-cy="program-cycle-row"]:nth-of-type({rows})')


def fill_new_cycle(browser: HopeTestBrowser, title: str, start: date) -> None:
    browser.type('div[role="dialog"] input[data-cy="input-title"]', title)
    browser.fill_date('div[data-cy="start-date-cycle"] input[name="startDate"]', start.isoformat())


def test_add_programme_cycle(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_programme_with_finished_cycle: Program,
) -> None:
    start = days_from_today(1)
    end = days_from_today(10)
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, active_programme_with_finished_cycle, rows=1)

        browser.click('button[data-cy="button-add-new-programme-cycle"]')
        fill_new_cycle(browser, "123", start)
        browser.fill_date('div[data-cy="end-date-cycle"] input[name="endDate"]', end.isoformat())
        browser.click('button[data-cy="button-create-program-cycle"]')

        browser.wait_for_element_visible('tr[data-cy="program-cycle-row"]:nth-of-type(2)')
        browser.assert_exact_text("123", row_cell(2, "title"))
        browser.assert_exact_text("Draft", row_cell(2, "status"))
        browser.assert_exact_text(ui_date(start), row_cell(2, "start-date"))
        browser.assert_exact_text(ui_date(end), row_cell(2, "end-date"))
        cycle = active_programme_with_finished_cycle.cycles.get(title="123")
        assert (cycle.start_date, cycle.end_date) == (start, end)


def test_add_programme_cycle_without_end_date(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_programme_with_finished_cycle: Program,
) -> None:
    start = days_from_today(11)
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, active_programme_with_finished_cycle, rows=1)

        browser.click('button[data-cy="button-add-new-programme-cycle"]')
        fill_new_cycle(browser, "Test %$ What?", start)
        browser.click('button[data-cy="button-create-program-cycle"]')

        browser.wait_for_element_visible('tr[data-cy="program-cycle-row"]:nth-of-type(2)')
        browser.assert_exact_text("Test %$ What?", row_cell(2, "title"))
        browser.assert_exact_text("Draft", row_cell(2, "status"))
        browser.assert_exact_text(ui_date(start), row_cell(2, "start-date"))
        browser.assert_exact_text("-", row_cell(2, "end-date"))
        cycle = active_programme_with_finished_cycle.cycles.get(title="Test %$ What?")
        assert (cycle.start_date, cycle.end_date) == (start, None)


def test_add_programme_cycle_sets_end_date_of_open_ended_cycle_first(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    programme_with_open_ended_cycle: Program,
) -> None:
    today = days_from_today(0)
    tomorrow = days_from_today(1)
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, programme_with_open_ended_cycle, rows=1)
        browser.assert_exact_text("-", row_cell(1, "end-date"))

        browser.click('button[data-cy="button-add-new-programme-cycle"]')
        browser.fill_date('div[role="dialog"] input[name="endDate"]', today.isoformat())
        browser.click('button[data-cy="button-update-program-cycle-modal"]')
        fill_new_cycle(browser, "Test Title", tomorrow)
        browser.fill_date('div[data-cy="end-date-cycle"] input[name="endDate"]', tomorrow.isoformat())
        browser.click('button[data-cy="button-create-program-cycle"]')

        browser.wait_for_element_visible('tr[data-cy="program-cycle-row"]:nth-of-type(2)')
        browser.assert_exact_text(ui_date(today), row_cell(1, "end-date"))
        browser.assert_exact_text("Test Title", row_cell(2, "title"))
        browser.assert_exact_text(ui_date(tomorrow), row_cell(2, "start-date"))
        browser.assert_exact_text(ui_date(tomorrow), row_cell(2, "end-date"))
        assert programme_with_open_ended_cycle.cycles.get(title="Default Programme Cycle").end_date == today


def test_cancel_after_setting_end_date_keeps_the_end_date(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    programme_with_open_ended_cycle: Program,
) -> None:
    today = days_from_today(0)
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, programme_with_open_ended_cycle, rows=1)

        browser.click('button[data-cy="button-add-new-programme-cycle"]')
        browser.fill_date('div[role="dialog"] input[name="endDate"]', today.isoformat())
        browser.click('button[data-cy="button-update-program-cycle-modal"]')
        browser.wait_for_element_visible('button[data-cy="button-create-program-cycle"]')
        browser.click('div[role="dialog"] button[data-cy="button-cancel"]')

        browser.wait_for_element_absent('div[role="dialog"]')
        browser.wait_for_text(ui_date(today), row_cell(1, "end-date"))
        browser.assert_exact_text(ui_date(today), row_cell(1, "end-date"))
        browser.assert_element_absent('tr[data-cy="program-cycle-row"]:nth-of-type(2)')
        assert programme_with_open_ended_cycle.cycles.get().end_date == today


@pytest.mark.parametrize(
    ("start_days", "end_days", "field", "message"),
    [
        (-40, 1, "startDate", "Start Date cannot be before Programme Start Date"),
        (1, 121, "endDate", "End Date cannot be after Programme End Date"),
    ],
    ids=["start-before-programme", "end-after-programme"],
)
def test_add_programme_cycle_outside_programme_dates(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_programme_with_finished_cycle: Program,
    start_days: int,
    end_days: int,
    field: str,
    message: str,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, active_programme_with_finished_cycle, rows=1)

        browser.click('button[data-cy="button-add-new-programme-cycle"]')
        fill_new_cycle(browser, "Wrong dates", days_from_today(start_days))
        browser.fill_date('div[data-cy="end-date-cycle"] input[name="endDate"]', days_from_today(end_days).isoformat())
        browser.click('button[data-cy="button-create-program-cycle"]')

        browser.wait_for_text(message, f'[data-cy="helper-text-{field}"]')
        browser.assert_exact_text(message, f'[data-cy="helper-text-{field}"]')
        assert active_programme_with_finished_cycle.cycles.count() == 1


def test_add_programme_cycle_starting_before_latest_cycle_end_fails(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_programme_with_finished_cycle: Program,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, active_programme_with_finished_cycle, rows=1)

        browser.click('button[data-cy="button-add-new-programme-cycle"]')
        fill_new_cycle(browser, "Overlapping", days_from_today(-1))
        browser.fill_date('div[data-cy="end-date-cycle"] input[name="endDate"]', days_from_today(1).isoformat())
        browser.click('button[data-cy="button-create-program-cycle"]')

        browser.wait_for_element_visible('div[data-cy="snackbar"]')
        browser.assert_exact_text(
            "Start Date: Start date must be after the latest cycle end date.", 'div[data-cy="snackbar"]'
        )
        assert active_programme_with_finished_cycle.cycles.count() == 1


def test_edit_programme_cycle(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    programme_with_draft_cycle: Program,
) -> None:
    start = days_from_today(11)
    end = days_from_today(12)
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, programme_with_draft_cycle, rows=1)

        browser.click(f'{row_cell(1, "details-btn")} button[data-cy="button-edit-program-cycle"]')
        browser.type('div[role="dialog"] input[data-cy="input-title"]', "Edited title check")
        browser.fill_date('div[data-cy="start-date-cycle"] input[name="startDate"]', start.isoformat())
        browser.fill_date('div[data-cy="end-date-cycle"] input[name="endDate"]', end.isoformat())
        browser.click('div[role="dialog"] button[data-cy="button-save"]')

        browser.wait_for_text("Edited title check", row_cell(1, "title"))
        browser.assert_exact_text("Edited title check", row_cell(1, "title"))
        browser.assert_exact_text(ui_date(start), row_cell(1, "start-date"))
        browser.assert_exact_text(ui_date(end), row_cell(1, "end-date"))
        cycle = programme_with_draft_cycle.cycles.get()
        assert (cycle.title, cycle.start_date, cycle.end_date) == ("Edited title check", start, end)


@pytest.mark.parametrize(
    ("start_days", "end_days", "field", "message"),
    [
        (-40, 17, "startDate", "Start Date cannot be before Programme Start Date"),
        (11, 121, "endDate", "End Date cannot be after Programme End Date"),
    ],
    ids=["start-before-programme", "end-after-programme"],
)
def test_edit_programme_cycle_outside_programme_dates(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    programme_with_mixed_cycles: Program,
    start_days: int,
    end_days: int,
    field: str,
    message: str,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, programme_with_mixed_cycles, rows=3)

        browser.click(f'{row_cell(2, "details-btn")} button[data-cy="button-edit-program-cycle"]')
        browser.wait_for_element_visible('div[role="dialog"] input[data-cy="input-title"]')
        start = days_from_today(start_days).isoformat()
        browser.fill_date('div[data-cy="start-date-cycle"] input[name="startDate"]', start)
        browser.fill_date('div[data-cy="end-date-cycle"] input[name="endDate"]', days_from_today(end_days).isoformat())
        browser.click('div[role="dialog"] button[data-cy="button-save"]')

        browser.wait_for_text(message, f'[data-cy="helper-text-{field}"]')
        browser.assert_exact_text(message, f'[data-cy="helper-text-{field}"]')
        cycle = programme_with_mixed_cycles.cycles.get(title="Active Cycle")
        assert (cycle.start_date, cycle.end_date) == (days_from_today(11), days_from_today(17))


def test_delete_programme_cycle(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    programme_with_three_draft_cycles: Program,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, programme_with_three_draft_cycles, rows=3)

        browser.click(f'{row_cell(2, "details-btn")} button[data-cy="delete-programme-cycle"]')
        browser.click('button[data-cy="button-delete"]')

        browser.wait_for_element_absent('tr[data-cy="program-cycle-row"]:nth-of-type(3)')
        browser.assert_exact_text("First Cycle", row_cell(1, "title"))
        browser.assert_exact_text("Third Cycle", row_cell(2, "title"))
        assert not programme_with_three_draft_cycles.cycles.filter(title="Second Cycle").exists()


def test_cycle_actions_depend_on_cycle_status(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    programme_with_mixed_cycles: Program,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, programme_with_mixed_cycles, rows=3)

        browser.assert_element(f'{row_cell(1, "details-btn")} button[data-cy="button-edit-program-cycle"]')
        browser.assert_element(f'{row_cell(1, "details-btn")} button[data-cy="delete-programme-cycle"]')
        browser.assert_element(f'{row_cell(2, "details-btn")} button[data-cy="button-edit-program-cycle"]')
        browser.assert_elements_absent(
            f'{row_cell(2, "details-btn")} button[data-cy="delete-programme-cycle"]',
            f'{row_cell(3, "details-btn")} button[data-cy="button-edit-program-cycle"]',
            f'{row_cell(3, "details-btn")} button[data-cy="delete-programme-cycle"]',
        )


def test_programme_cycle_shows_payment_totals(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    programme_with_open_ended_cycle: Program,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CYCLE_PERMISSIONS):
        open_programme(browser, programme_with_open_ended_cycle, rows=1)

        browser.assert_exact_text("1,234.99", row_cell(1, "total-entitled-quantity-usd"))
        browser.assert_exact_text("1,184.98", row_cell(1, "total-undelivered-quantity-usd"))
        browser.assert_exact_text("50.01", row_cell(1, "total-delivered-quantity-usd"))

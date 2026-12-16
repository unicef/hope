import pytest

from e2e.new_selenium.conftest import grant_permission
from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, ProgramCycle, User

pytestmark = pytest.mark.django_db()


def row_cell(index: int, cell: str) -> str:
    return f'tr[data-cy="program-cycle-row"]:nth-of-type({index}) td[data-cy="program-cycle-{cell}"]'


def cycles_url(cycle: ProgramCycle) -> str:
    program = cycle.program
    return f"/{program.business_area.slug}/programs/{program.code}/payment-module/program-cycles"


def test_program_cycles_list_shows_status_and_totals(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_cycle_with_payment_plans: ProgramCycle,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(cycles_url(active_cycle_with_payment_plans))

        browser.assert_exact_text("Default Programme Cycle", row_cell(1, "title"))
        browser.assert_exact_text("Finished", row_cell(1, "status"))
        browser.assert_exact_text("0", row_cell(1, "total-entitled-quantity-usd"))
        browser.assert_exact_text("Test Programme Cycle 001", row_cell(2, "title"))
        browser.assert_exact_text("Active", row_cell(2, "status"))
        browser.assert_exact_text("1,833.99", row_cell(2, "total-entitled-quantity-usd"))
        browser.assert_exact_text("Programme Cycle in Draft", row_cell(3, "title"))
        browser.assert_exact_text("Draft", row_cell(3, "status"))
        browser.assert_exact_text("0", row_cell(3, "total-entitled-quantity-usd"))


def test_program_cycle_details_shows_status_and_dates(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_cycle: ProgramCycle,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_DETAILS,
    ):
        browser.login(username="noperm_user")
        browser.open(cycles_url(active_cycle))
        browser.click_link("Test Programme Cycle 001")

        browser.assert_exact_text("Test Programme Cycle 001", 'h5[data-cy="page-header-title"]')
        browser.assert_exact_text("Active", 'div[data-cy="status-container"]')
        assert_labels(
            browser,
            {"Start Date": ui_date(active_cycle.start_date), "End Date": ui_date(active_cycle.end_date)},
        )
        # Without PM_VIEW_LIST the payment plans table is hidden instead of the page.
        browser.assert_elements_absent("table", 'h1[data-cy="access-denied-title"]')


def test_finish_and_reactivate_program_cycle(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_cycle: ProgramCycle,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_DETAILS,
        Permissions.PM_VIEW_LIST,
        Permissions.PM_PROGRAMME_CYCLE_UPDATE,
    ):
        browser.login(username="noperm_user")
        browser.open(f"{cycles_url(active_cycle)}/{active_cycle.id}")
        browser.assert_exact_text("Active", 'div[data-cy="status-container"]')

        browser.click('button[data-cy="button-finish-programme-cycle"]')
        browser.assert_exact_text("Finished", 'div[data-cy="status-container"]')
        active_cycle.refresh_from_db()
        assert active_cycle.status == ProgramCycle.FINISHED

        browser.click('button[data-cy="button-reactivate-programme-cycle"]')
        browser.assert_exact_text("Active", 'div[data-cy="status-container"]')
        active_cycle.refresh_from_db()
        assert active_cycle.status == ProgramCycle.ACTIVE


def test_finish_program_cycle_with_unreconciled_payment_plans_fails(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_cycle_with_payment_plans: ProgramCycle,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_DETAILS,
        Permissions.PM_VIEW_LIST,
        Permissions.PM_PROGRAMME_CYCLE_UPDATE,
    ):
        browser.login(username="noperm_user")
        browser.open(f"{cycles_url(active_cycle_with_payment_plans)}/{active_cycle_with_payment_plans.id}")
        browser.assert_exact_text("Active", 'div[data-cy="status-container"]')

        browser.click('button[data-cy="button-finish-programme-cycle"]')
        browser.assert_exact_text(
            "All Payment Plans and Follow-Up Payment Plans have to be Reconciled.", 'div[data-cy="snackbar"]'
        )
        browser.assert_exact_text("Active", 'div[data-cy="status-container"]')
        active_cycle_with_payment_plans.refresh_from_db()
        assert active_cycle_with_payment_plans.status == ProgramCycle.ACTIVE

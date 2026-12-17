import pytest

from e2e.new_selenium.conftest import grant_permission
from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, Program, User

from .conftest import details_url

pytestmark = pytest.mark.django_db()


def test_draft_programme_details(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    draft_programme: Program,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PROGRAMME_UPDATE,
        Permissions.PROGRAMME_REMOVE,
        Permissions.PROGRAMME_ACTIVATE,
    ):
        browser.login(username="noperm_user")
        browser.open(details_url(draft_programme))

        browser.wait_for_text(draft_programme.name, 'h5[data-cy="page-header-title"]')
        browser.assert_exact_text(draft_programme.name, 'h5[data-cy="page-header-title"]')
        browser.assert_exact_text("DRAFT", 'div[data-cy="status-container"]')
        assert_labels(
            browser,
            {
                "START DATE": ui_date(draft_programme.start_date),
                "END DATE": ui_date(draft_programme.end_date),
                "Programme Code": draft_programme.code,
                "Data Collecting Type": draft_programme.data_collecting_type.label,
                "Frequency of Payment": "One-off",
                "CASH+": "No",
                "Programme size": "0",
            },
        )
        browser.assert_exact_text(
            "Activate the Programme to create a Cycle", 'div[data-cy="activate-programme-to-create-cycle"]'
        )
        browser.wait_for_element_visible('button[data-cy="button-activate-program"]')
        browser.wait_for_element_visible('button[data-cy="button-edit-program"]')
        browser.wait_for_element_visible('button[data-cy="button-remove-program"]')


def test_activate_programme(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    draft_programme: Program,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PROGRAMME_ACTIVATE,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(details_url(draft_programme))
        browser.wait_for_text("DRAFT", 'div[data-cy="status-container"]')

        browser.click('button[data-cy="button-activate-program"]')
        browser.click('button[data-cy="button-activate-program-modal"]')
        browser.wait_for_text("ACTIVE", 'div[data-cy="status-container"]')
        browser.assert_exact_text("ACTIVE", 'div[data-cy="status-container"]')
        browser.wait_for_text("Default Programme Cycle", 'td[data-cy="program-cycle-title"]')
        browser.assert_exact_text("Default Programme Cycle", 'td[data-cy="program-cycle-title"]')
        draft_programme.refresh_from_db()
        assert draft_programme.status == Program.ACTIVE


def test_finish_programme(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_programme_with_finished_cycle: Program,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PROGRAMME_FINISH,
    ):
        browser.login(username="noperm_user")
        browser.open(details_url(active_programme_with_finished_cycle))
        browser.wait_for_text("ACTIVE", 'div[data-cy="status-container"]')

        browser.click('button[data-cy="button-finish-program"]')
        browser.click('div[role="dialog"] button[data-cy="button-finish-program"]')
        browser.wait_for_text("FINISHED", 'div[data-cy="status-container"]')
        browser.assert_exact_text("FINISHED", 'div[data-cy="status-container"]')
        # Without PM_PROGRAMME_CYCLE_VIEW_LIST the cycles table is hidden instead of the page.
        browser.assert_elements_absent("table", 'h1[data-cy="access-denied-title"]')
        active_programme_with_finished_cycle.refresh_from_db()
        assert active_programme_with_finished_cycle.status == Program.FINISHED


def test_finish_programme_with_active_cycle_fails(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    active_programme_with_active_cycle: Program,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PROGRAMME_FINISH,
    ):
        browser.login(username="noperm_user")
        browser.open(details_url(active_programme_with_active_cycle))
        browser.wait_for_text("ACTIVE", 'div[data-cy="status-container"]')

        browser.click('button[data-cy="button-finish-program"]')
        browser.click('div[role="dialog"] button[data-cy="button-finish-program"]')
        browser.wait_for_element_visible('div[data-cy="snackbar"]')
        browser.assert_exact_text("Cannot finish Program with active cycles.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("ACTIVE", 'div[data-cy="status-container"]')
        active_programme_with_active_cycle.refresh_from_db()
        assert active_programme_with_active_cycle.status == Program.ACTIVE

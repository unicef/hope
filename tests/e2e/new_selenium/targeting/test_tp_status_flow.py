import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.factories import HouseholdFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, Household, PaymentList, User

from .conftest import BUILT_TP_NAME, CYCLE_TITLE, GROUP_NAME, PURPOSE_NAME, tp_url

pytestmark = pytest.mark.django_db()


@pytest.fixture
def household_added_after_build(built_tp: PaymentList) -> Household:
    return HouseholdFactory(size=2, business_area=built_tp.business_area, program=built_tp.program_cycle.program)


def test_lock_hides_edit_actions_and_unlock_restores_them(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.TARGETING_REMOVE,
        Permissions.TARGETING_LOCK,
        Permissions.TARGETING_UNLOCK,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(built_tp))
        browser.assert_exact_text("OPEN", 'div[data-cy="target-population-status"]')

        browser.click('button[data-cy="button-target-population-lock"]')
        browser.click('button[data-cy="button-target-population-modal-lock"]')
        browser.assert_exact_text("LOCKED", 'div[data-cy="target-population-status"]')
        browser.wait_for_element_visible('button[data-cy="button-target-population-unlocked"]')
        browser.assert_element_absent('[data-cy="button-edit"]')
        browser.assert_element_absent('button[data-cy="button-rebuild"]')
        browser.assert_element_absent('button[data-cy="button-delete"]')
        built_tp.refresh_from_db()
        assert built_tp.status == PaymentList.Status.TP_LOCKED

        browser.click('button[data-cy="button-target-population-unlocked"]')
        browser.assert_exact_text("OPEN", 'div[data-cy="target-population-status"]')
        browser.wait_for_element_visible('[data-cy="button-edit"]')
        browser.assert_element_absent('button[data-cy="button-target-population-unlocked"]')
        built_tp.refresh_from_db()
        assert built_tp.status == PaymentList.Status.TP_OPEN


def test_mark_ready_turns_tp_into_draft_payment_list(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    locked_tp: PaymentList,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_SEND,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(locked_tp))
        browser.assert_exact_text("LOCKED", 'div[data-cy="target-population-status"]')

        browser.click('button[data-cy="button-target-population-send-to-hope"]')
        browser.click('button[data-cy="button-target-population-modal-send-to-hope"]')
        browser.assert_exact_text("READY FOR PAYMENT MODULE", 'div[data-cy="target-population-status"]')
        locked_tp.refresh_from_db()
        assert locked_tp.status == PaymentList.Status.DRAFT
        browser.assert_element_absent('button[data-cy="button-target-population-unlocked"]')


def test_rebuild_picks_up_newly_matching_households(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
    sized_households: list[Household],
    household_added_after_build: Household,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.TARGETING_LOCK,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(built_tp))
        browser.assert_exact_text("3", '[data-cy="total-number-of-households-count"]')

        browser.click('button[data-cy="button-rebuild"]')
        browser.assert_exact_text("Payment List has been rebuilt.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("4", '[data-cy="total-number-of-households-count"]')
        # The rows are not sorted by ID, so compare the IDs sorted.
        browser.wait_for_element_visible('tr[data-cy="target-population-household-row"]:nth-child(4)')
        household_ids = browser.find_elements('tr[data-cy="target-population-household-row"] td:nth-child(1)')
        assert sorted(cell.text for cell in household_ids) == sorted(
            household.unicef_id for household in [*sized_households, household_added_after_build]
        )
        assert built_tp.payment_items.count() == 4


def test_delete_open_tp_removes_it_from_the_list(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_LIST,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_REMOVE,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(built_tp))
        browser.click('button[data-cy="button-delete"]')
        browser.click('[role="dialog"] button[data-cy="button-delete"]')

        browser.assert_exact_text("Target Population Deleted", 'div[data-cy="snackbar"]')
        browser.assert_exact_text(
            "No results\nTry adjusting your search or your filters to find what you are looking for.",
            'tbody tr[data-cy="table-row"]',
        )
        browser.assert_text_not_visible(BUILT_TP_NAME, "table")
        assert not PaymentList.objects.filter(id=built_tp.id).exists()


def test_duplicate_locked_tp_creates_open_copy(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    locked_tp: PaymentList,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_DUPLICATE,
        Permissions.PM_PAYMENT_PLAN_VIEW_LIST,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(locked_tp))
        browser.assert_exact_text("LOCKED", 'div[data-cy="target-population-status"]')

        browser.click('button[data-cy="button-target-population-duplicate"]')
        browser.type('input[name="name"]', "Copy of locked TP")
        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(CYCLE_TITLE)
        browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
        browser.click('[data-cy="filters-payment-plan-autocomplete"]')
        browser.select_listbox_element(GROUP_NAME)
        browser.select_chip_option(PURPOSE_NAME, '[data-cy="input-payment-plan-purposes"]')
        browser.click('[role="dialog"] [data-cy="button-target-population-duplicate"]')

        browser.assert_exact_text("Copy of locked TP", 'h5[data-cy="page-header-title"]')
        browser.assert_exact_text("OPEN", 'div[data-cy="target-population-status"]')
        browser.assert_exact_text("3", '[data-cy="total-number-of-households-count"]')
        locked_tp.refresh_from_db()
        assert locked_tp.status == PaymentList.Status.TP_LOCKED

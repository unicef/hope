import pytest

from e2e.new_selenium.conftest import grant_permission
from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import (
    BusinessArea,
    Household,
    PaymentList,
    PaymentPlan,
    PaymentPlanPurpose,
    ProgramCycle,
    User,
)

from .conftest import (
    CYCLE_TITLE,
    GROUP_NAME,
    HOUSEHOLD_BLOCK,
    HOUSEHOLD_SIZE,
    PURPOSE_NAME,
    SECOND_CYCLE_TITLE,
    accept_missing_fsp_warning,
    choose_criteria_field,
    save_criteria_dialog,
    targeted_household_ids,
    tp_url,
)

pytestmark = pytest.mark.django_db()


def test_tp_list_shows_group_header_row(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
    later_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_LIST,
        Permissions.TARGETING_CREATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/")
        browser.assert_exact_text(GROUP_NAME, 'tr[data-cy="group-header-row"]')
        browser.assert_exact_text("Targeting", 'h5[data-cy="page-header-title"]')
        browser.assert_exact_text("CREATE NEW", 'a[data-cy="button-new-tp"]')
        browser.wait_for_text(targeting_tp.name, "table")
        browser.assert_exact_text("Name\nStatus\nNum. of Households\nDate Created\nLast Edited\nCreated by", "thead tr")
        assert len(browser.find_elements('tbody tr:not([data-cy="group-header-row"])')) == 2


def test_tp_details_shows_summary(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    composed_tp: PaymentList,
) -> None:
    program = composed_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.TARGETING_REMOVE,
        Permissions.TARGETING_LOCK,
        Permissions.TARGETING_DUPLICATE,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(composed_tp))
        browser.assert_exact_text(composed_tp.name, 'h5[data-cy="page-header-title"]')
        browser.assert_element_visible('button[data-cy="button-target-population-duplicate"]')
        browser.assert_element_visible('button[data-cy="button-delete"]')
        browser.assert_exact_text("EDIT", 'a[data-cy="button-edit"]')
        browser.assert_exact_text("REBUILD", 'button[data-cy="button-rebuild"]')
        browser.assert_exact_text("LOCK", 'button[data-cy="button-target-population-lock"]')
        browser.assert_exact_text("Details", 'div[data-cy="details-title"]')
        browser.assert_exact_text("OPEN", 'div[data-cy="target-population-status"]')
        browser.assert_exact_text("CREATED BY\nAnna Creator", 'div[data-cy="labelized-field-container-created-by"]')
        browser.assert_exact_text(f"PROGRAMME\n{program.name}", 'div[data-cy="labelized-field-container-program-name"]')
        assert_labels(
            browser,
            {
                "Status": "OPEN",
                "Female Children": "3",
                "Male Children": "1",
                "Female Adults": "1",
                "Male Adults": "1",
                "Total Number of Households": "2",
                "Targeted Individuals": "6",
            },
        )
        browser.assert_exact_text("Households", 'h6[data-cy="table-title"]')
        browser.wait_for_element_visible('[data-cy="target-population-household-row"]')
        browser.assert_exact_text(
            "Household ID\nHead of Household\nHousehold Size\nAdministrative Level 2\nScore", "thead tr"
        )


def test_targeting_info_dialog_shows_tabs(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_LIST,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/")
        browser.click('button[data-cy="button-target-population-info"]')
        browser.assert_attribute('button[data-cy="tab-field-list"]', "aria-selected", "true")
        browser.click('button[data-cy="tab-targeting-diagram"]')
        browser.wait_for_attribute('button[data-cy="tab-targeting-diagram"]', "aria-selected", "true")


def test_tp_details_shows_group_and_purpose(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/{targeting_tp.id}")
        browser.wait_for_text(targeting_tp.name, 'h5[data-cy="page-header-title"]')
        assert_labels(browser, {"Payment Plan": GROUP_NAME, "Purposes": PURPOSE_NAME})


def test_create_tp_with_group_and_purpose(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    tp_purpose: PaymentPlanPurpose,
    targeting_household: Household,
) -> None:
    program = targeting_group.cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_LIST,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_CREATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
        Permissions.PM_PAYMENT_PLAN_VIEW_LIST,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/")
        browser.wait_for_element_clickable('a[data-cy="button-new-tp"]').click()

        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(CYCLE_TITLE)

        browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
        browser.click('[data-cy="filters-payment-plan-autocomplete"]')
        browser.select_listbox_element(GROUP_NAME)

        browser.type('input[data-cy="input-name"]', "E2E Create TP")

        browser.select_chip_option(PURPOSE_NAME, '[data-cy="input-payment-plan-purposes"]')

        # Add minimal criteria so the form can be submitted
        browser.wait_for_element_clickable('[data-cy="button-target-population-add-criteria"]').click()
        browser.type('[data-cy="input-included-household-ids"] textarea', targeting_household.unicef_id)
        browser.wait_for_element_clickable('[role="dialog"] [data-cy="button-target-population-add-criteria"]').click()
        # First criteria: warning dialog appears because no FSP/payment channel was set
        browser.wait_for_element_clickable('[data-cy="button-confirm"]').click()
        browser.wait_for_element_absent('[data-cy="input-included-household-ids"] textarea')

        browser.wait_for_element_clickable('[data-cy="button-target-population-create"]').click()
        browser.assert_exact_text("E2E Create TP", 'h5[data-cy="page-header-title"]', timeout=20)
        assert_labels(browser, {"Payment Plan": GROUP_NAME, "Purposes": PURPOSE_NAME})


def test_create_tp_dropdowns_show_only_relevant_options(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    second_targeting_group: PaymentPlan,
    other_purpose: PaymentPlanPurpose,
) -> None:
    program = targeting_group.cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_LIST,
        Permissions.TARGETING_CREATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PAYMENT_PLAN_VIEW_LIST,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/")
        browser.wait_for_element_clickable('a[data-cy="button-new-tp"]').click()

        # other_purpose is not on the programme, so only the programme's purpose is offered.
        browser.click('[data-cy="input-payment-plan-purposes"] input')
        browser.assert_exact_text(PURPOSE_NAME, 'ul[role="listbox"]')
        # Close the listbox by clicking the page header
        browser.click('h5[data-cy="page-header-title"]')
        browser.wait_for_element_absent('ul[role="listbox"]')

        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(CYCLE_TITLE)
        browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
        # second_targeting_group is in another cycle, so only this cycle's payment plans are offered.
        browser.click('[data-cy="filters-payment-plan-autocomplete"]')
        options = browser.wait_for_text(GROUP_NAME, 'ul[role="listbox"]').text
        assert sorted(options.split("\n")) == ["Default Payment Plan", GROUP_NAME]


def test_edit_tp_shows_group_and_purpose(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
    second_targeting_cycle: ProgramCycle,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
        Permissions.PM_PAYMENT_PLAN_VIEW_LIST,
        Permissions.PM_PAYMENT_PLAN_CREATE,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/edit-tp/{targeting_tp.id}")

        # Purposes field is shown because targeting_tp is the latest plan in its cycle
        browser.wait_for_element_visible('[data-cy="input-payment-plan-purposes"]')

        # Change cycle — opens the create-group modal for the new cycle
        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(SECOND_CYCLE_TITLE)

        # Create a new group in the selected cycle
        browser.wait_for_element_visible('[data-cy="input-create-group-name"]')
        browser.type('input[name="groupName"]', "Edited Group")
        browser.wait_for_element_clickable('[data-cy="button-create-group-submit"]').click()

        browser.wait_for_element_clickable('[data-cy="button-save"]').click()

        # Wait for edit form to disappear (navigate to detail page on success)
        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        assert_labels(browser, {"Payment Plan": "Edited Group", "Purposes": PURPOSE_NAME})


def test_duplicate_tp_with_group_and_purpose(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
) -> None:
    program = built_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_DUPLICATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PAYMENT_PLAN_VIEW_LIST,
        Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(built_tp))

        browser.wait_for_element_clickable('[data-cy="button-target-population-duplicate"]').click()
        browser.type('input[name="name"]', "E2E Duplicate TP")

        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(CYCLE_TITLE)

        browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
        browser.click('[data-cy="filters-payment-plan-autocomplete"]')
        browser.select_listbox_element(GROUP_NAME)

        browser.select_chip_option(PURPOSE_NAME, '[data-cy="input-payment-plan-purposes"]')

        # Save the duplicate — same data-cy as the button that opened the dialog
        browser.wait_for_element_clickable('[role="dialog"] [data-cy="button-target-population-duplicate"]').click()

        browser.assert_exact_text("E2E Duplicate TP", 'h5[data-cy="page-header-title"]')
        assert_labels(
            browser, {"Payment Plan": GROUP_NAME, "Purposes": PURPOSE_NAME, "Status": "OPEN", "Programme": program.name}
        )
        # The copy re-runs the same criteria, so it targets what the original does.
        browser.wait_for_exact_text(
            str(built_tp.total_households_count), 'div[data-cy="label-Total Number of Households"]', timeout=20
        )
        browser.assert_exact_text(str(built_tp.total_individuals_count), 'div[data-cy="label-Targeted Individuals"]')
        copy = PaymentList.objects.get(name="E2E Duplicate TP")
        assert copy.status == PaymentList.Status.TP_OPEN
        assert copy.total_households_count == built_tp.total_households_count


def test_edit_tp_criteria_and_name(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
    sized_households: list[Household],
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.PM_PAYMENT_PLAN_VIEW_LIST,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(built_tp))
        browser.click('a[data-cy="button-edit"]')
        browser.click('div[data-cy="criteria-container"] button[data-cy="button-edit"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(1), HOUSEHOLD_SIZE)
        browser.type('input[data-cy="input-householdsFiltersBlocks[1].value.from"]', "2")
        browser.type('input[data-cy="input-householdsFiltersBlocks[1].value.to"]', "4")
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.set_value('input[name="name"]', "Edited TP")
        browser.click('button[data-cy="button-save"]')

        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.assert_exact_text("Edited TP", 'h5[data-cy="page-header-title"]')
        # The details page doesn't keep the order of the rules, so wait for both and compare them sorted.
        browser.wait_for_text(f"{HOUSEHOLD_SIZE}: 1 - 10", 'div[data-cy="criteria-container"]')
        criteria = browser.find_element('div[data-cy="criteria-container"]').text
        assert sorted(criteria.split("\n")) == [f"{HOUSEHOLD_SIZE}: 1 - 10", f"{HOUSEHOLD_SIZE}: 2 - 4"]
        browser.wait_for_exact_text("1", '[data-cy="total-number-of-households-count"]', timeout=20)
        built_tp.refresh_from_db()
        assert built_tp.name == "Edited TP"
        assert targeted_household_ids(built_tp) == {sized_households[1].unicef_id}


def test_edit_latest_tp_purposes_are_editable(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/edit-tp/{targeting_tp.id}")
        browser.assert_value('input[name="name"]', targeting_tp.name)
        browser.wait_for_element_visible('[data-cy="input-payment-plan-purposes"]')


def test_edit_non_latest_tp_purposes_not_editable(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
    later_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/edit-tp/{targeting_tp.id}")
        browser.wait_for_element_visible('[data-cy="filters-program-cycle-autocomplete"]')
        browser.assert_element_absent('[data-cy="input-payment-plan-purposes"]')


def test_edit_tp_without_cycle_list_permission_keeps_its_cycle(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_UPDATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/edit-tp/{targeting_tp.id}")
        cycle_input = '[data-cy="filters-program-cycle-autocomplete"] input'
        browser.assert_value(cycle_input, CYCLE_TITLE)
        assert not browser.find_element(cycle_input).is_enabled()

        browser.set_value('input[name="name"]', "Renamed TP")
        browser.wait_for_element_clickable('[data-cy="button-save"]').click()

        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.assert_exact_text("Renamed TP", 'h5[data-cy="page-header-title"]')
        targeting_tp.refresh_from_db()
        assert targeting_tp.name == "Renamed TP"
        assert targeting_tp.program_cycle.title == CYCLE_TITLE


def test_create_tp_without_cycle_list_permission_shows_permission_denied(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_LIST,
        Permissions.TARGETING_CREATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/create")
        browser.assert_exact_text("Permission Denied", 'div[data-cy="permission-denied-title"]')
        browser.assert_exact_text("PM_PROGRAMME_CYCLE_VIEW_LIST", 'div[data-cy="permission-denied-permission"]')
        browser.assert_element_absent('[data-cy="filters-program-cycle-autocomplete"]')


def test_duplicate_hidden_without_cycle_list_permission(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_tp: PaymentList,
) -> None:
    program = targeting_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.TARGETING_VIEW_DETAILS,
        Permissions.TARGETING_DUPLICATE,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    ):
        browser.login(username="noperm_user")
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/{targeting_tp.id}")
        browser.wait_for_text(targeting_tp.name, 'h5[data-cy="page-header-title"]')
        browser.assert_element_absent('[data-cy="button-target-population-duplicate"]')

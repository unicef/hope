import pytest

from e2e.new_selenium.conftest import grant_permission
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
    CRITERIA,
    CYCLE_TITLE,
    GROUP_NAME,
    HOUSEHOLD_BLOCK,
    HOUSEHOLD_SIZE,
    HOUSEHOLDS_COUNT,
    OTHER_PURPOSE_NAME,
    PURPOSE_NAME,
    SECOND_CYCLE_TITLE,
    SECOND_GROUP_NAME,
    STATUS,
    accept_missing_fsp_warning,
    choose_criteria_field,
    save_criteria_dialog,
    targeted_household_ids,
    tp_url,
)

pytestmark = pytest.mark.django_db()

TP_ROWS = 'tbody tr:not([data-cy="group-header-row"])'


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
        browser.wait_for_element_visible('[data-cy="group-header-row"]')
        browser.assert_text(GROUP_NAME, '[data-cy="group-header-row"]')
        browser.assert_text("Targeting", 'h5[data-cy="page-header-title"]')
        browser.assert_text("CREATE NEW", 'a[data-cy="button-new-tp"]')
        browser.wait_for_text(targeting_tp.name, "table")
        assert [label.text for label in browser.find_elements('span[data-cy="table-label"]')] == [
            "Name",
            "Status",
            "Num. of Households",
            "Date Created",
            "Last Edited",
            "Created by",
        ]
        assert len(browser.find_elements(TP_ROWS)) == 2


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
        browser.wait_for_text(composed_tp.name, 'h5[data-cy="page-header-title"]')
        browser.assert_element_visible('button[data-cy="button-target-population-duplicate"]')
        browser.assert_element_visible('button[data-cy="button-delete"]')
        browser.assert_text("EDIT", 'a[data-cy="button-edit"]')
        browser.assert_text("REBUILD", 'button[data-cy="button-rebuild"]')
        browser.assert_text("LOCK", 'button[data-cy="button-target-population-lock"]')
        browser.assert_text("Details", 'div[data-cy="details-title"]')
        browser.assert_text("OPEN", 'div[data-cy="label-Status"]')
        browser.assert_text("OPEN", STATUS)
        browser.assert_text("CREATED BY", 'div[data-cy="labelized-field-container-created-by"]')
        browser.assert_text("Anna Creator", 'div[data-cy="label-created by"]')
        browser.assert_text("PROGRAMME", 'div[data-cy="labelized-field-container-program-name"]')
        browser.assert_text(program.name, 'div[data-cy="label-Programme"]')
        browser.assert_exact_text("3", 'div[data-cy="label-Female Children"]')
        browser.assert_exact_text("1", 'div[data-cy="label-Male Children"]')
        browser.assert_exact_text("1", 'div[data-cy="label-Female Adults"]')
        browser.assert_exact_text("1", 'div[data-cy="label-Male Adults"]')
        browser.assert_exact_text("2", 'div[data-cy="label-Total Number of Households"]')
        browser.assert_exact_text("6", 'div[data-cy="label-Targeted Individuals"]')
        browser.assert_text("Households", 'h6[data-cy="table-title"]')
        browser.wait_for_element_visible('[data-cy="target-population-household-row"]')
        assert [label.text for label in browser.find_elements('span[data-cy="table-label"]')] == [
            "Household ID",
            "Head of Household",
            "Household Size",
            "Administrative Level 2",
            "Score",
        ]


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
        browser.wait_for_element_visible('h5[data-cy="page-header-title"]')
        browser.assert_text(GROUP_NAME, 'div[data-cy="label-Payment Plan"]')
        browser.assert_text(PURPOSE_NAME, 'div[data-cy="label-Purposes"]')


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
        browser.wait_for_element_visible('[data-cy="filters-program-cycle-autocomplete"]')

        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(CYCLE_TITLE)

        browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
        browser.click('[data-cy="filters-payment-plan-autocomplete"]')
        browser.select_listbox_element(GROUP_NAME)

        browser.wait_for_element_visible('input[data-cy="input-name"]')
        browser.type('input[data-cy="input-name"]', "E2E Create TP")

        browser.select_chip_option(PURPOSE_NAME, '[data-cy="input-payment-plan-purposes"]')

        # Add minimal criteria so the form can be submitted
        browser.wait_for_element_clickable('[data-cy="button-target-population-add-criteria"]').click()
        browser.wait_for_element_visible('[data-cy="input-included-household-ids"] textarea')
        browser.type('[data-cy="input-included-household-ids"] textarea', targeting_household.unicef_id)
        browser.wait_for_element_clickable('[role="dialog"] [data-cy="button-target-population-add-criteria"]').click()
        # First criteria: warning dialog appears because no FSP/payment channel was set
        browser.wait_for_element_clickable('[data-cy="button-confirm"]').click()
        browser.wait_for_element_absent('[data-cy="input-included-household-ids"] textarea')

        browser.wait_for_element_clickable('[data-cy="button-target-population-create"]')
        browser.click('[data-cy="button-target-population-create"]')
        browser.wait_for_text("E2E Create TP", 'h5[data-cy="page-header-title"]', timeout=20)
        browser.assert_text(GROUP_NAME, 'div[data-cy="label-Payment Plan"]')
        browser.assert_text(PURPOSE_NAME, 'div[data-cy="label-Purposes"]')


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

        browser.wait_for_element_visible('[data-cy="input-payment-plan-purposes"]')
        browser.click('[data-cy="input-payment-plan-purposes"] input')
        browser.wait_for_text(PURPOSE_NAME, 'ul[role="listbox"]')
        browser.assert_text_not_visible(OTHER_PURPOSE_NAME, 'ul[role="listbox"]')
        # Close the listbox by clicking the page header
        browser.click('h5[data-cy="page-header-title"]')
        browser.wait_for_element_absent('ul[role="listbox"]')

        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(CYCLE_TITLE)
        browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
        browser.click('[data-cy="filters-payment-plan-autocomplete"]')
        browser.wait_for_text(GROUP_NAME, 'ul[role="listbox"]')
        browser.assert_text_not_visible(SECOND_GROUP_NAME, 'ul[role="listbox"]')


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
        browser.wait_for_element_visible('[data-cy="filters-program-cycle-autocomplete"]')

        # Purposes field is shown because targeting_tp is the latest plan in its cycle
        browser.wait_for_element_visible('[data-cy="input-payment-plan-purposes"]')

        # Change cycle — opens the create-group modal for the new cycle
        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(SECOND_CYCLE_TITLE)

        # Create a new group in the selected cycle
        browser.wait_for_element_visible('[data-cy="input-create-group-name"]')
        browser.type('input[name="groupName"]', "Edited Group")
        browser.wait_for_element_clickable('[data-cy="button-create-group-submit"]').click()

        browser.wait_for_element_clickable('[data-cy="button-save"]')
        browser.click('[data-cy="button-save"]')

        # Wait for edit form to disappear (navigate to detail page on success)
        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.assert_text("Edited Group", 'div[data-cy="label-Payment Plan"]')
        browser.assert_text(PURPOSE_NAME, 'div[data-cy="label-Purposes"]')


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
        browser.wait_for_element_visible('input[name="name"]')

        browser.type('input[name="name"]', "E2E Duplicate TP")

        browser.click('[data-cy="filters-program-cycle-autocomplete"]')
        browser.select_listbox_element(CYCLE_TITLE)

        browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
        browser.click('[data-cy="filters-payment-plan-autocomplete"]')
        browser.select_listbox_element(GROUP_NAME)

        browser.select_chip_option(PURPOSE_NAME, '[data-cy="input-payment-plan-purposes"]')

        # Save the duplicate — same data-cy as the button that opened the dialog
        browser.wait_for_element_clickable('[role="dialog"] [data-cy="button-target-population-duplicate"]').click()

        browser.wait_for_text("E2E Duplicate TP", 'h5[data-cy="page-header-title"]')
        browser.assert_text(GROUP_NAME, 'div[data-cy="label-Payment Plan"]')
        browser.assert_text(PURPOSE_NAME, 'div[data-cy="label-Purposes"]')
        browser.assert_text("OPEN", STATUS)
        browser.assert_text(program.name, 'div[data-cy="label-Programme"]')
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
        browser.click(f'{CRITERIA} button[data-cy="button-edit"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(1), HOUSEHOLD_SIZE)
        browser.type('input[data-cy="input-householdsFiltersBlocks[1].value.from"]', "2")
        browser.type('input[data-cy="input-householdsFiltersBlocks[1].value.to"]', "4")
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.set_value('input[name="name"]', "Edited TP")
        browser.click('button[data-cy="button-save"]')

        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.wait_for_text("Edited TP", 'h5[data-cy="page-header-title"]')
        browser.assert_text(f"{HOUSEHOLD_SIZE}: 2 - 4", CRITERIA)
        browser.wait_for_exact_text("1", HOUSEHOLDS_COUNT, timeout=20)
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
        browser.wait_for_element_visible('input[name="name"]')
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
        browser.assert_text("Renamed TP", 'h5[data-cy="page-header-title"]')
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
        browser.wait_for_text("Permission Denied")
        browser.assert_text("PM_PROGRAMME_CYCLE_VIEW_LIST")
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
        browser.wait_for_element_visible('h5[data-cy="page-header-title"]')
        browser.assert_element_absent('[data-cy="button-target-population-duplicate"]')

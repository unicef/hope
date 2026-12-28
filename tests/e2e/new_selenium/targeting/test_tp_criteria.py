from typing import Any

import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.factories import SanctionListFactory, TicketNeedsAdjudicationDetailsFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.household.const import HEARING, REFUGEE, SEEING
from hope.models import BusinessArea, Household, Individual, PaymentList, PaymentPlan, User

from .conftest import (
    CREATE_PERMISSIONS,
    HOUSEHOLD_BLOCK,
    HOUSEHOLD_SIZE,
    INDIVIDUAL_BLOCK,
    accept_missing_fsp_warning,
    choose_criteria_field,
    open_new_tp_form,
    save_criteria_dialog,
    save_new_tp,
    select_many,
    targeted_household_ids,
)

pytestmark = pytest.mark.django_db()

DISABILITY_VALUES = "Difficulty hearing (even if using a hearing aid), Difficulty seeing (even if wearing glasses)"


def add_household_size_criteria(browser: HopeTestBrowser, size_from: int, size_to: int) -> None:
    browser.click('[data-cy="button-target-population-add-criteria"]')
    browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
    choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(0), HOUSEHOLD_SIZE)
    browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.from"]', str(size_from))
    browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.to"]', str(size_to))
    save_criteria_dialog(browser)


@pytest.fixture
def smallest_household_in_adjudication(sized_households: list[Household]) -> Household:
    smallest = sized_households[0]
    TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=smallest.business_area,
        ticket__status=GrievanceTicket.STATUS_IN_PROGRESS,
        golden_records_individual=smallest.head_of_household,
    )
    return smallest


@pytest.fixture
def sanctioned_household(sized_households: list[Household]) -> Household:
    sanctioned = sized_households[2]
    sanctioned.program.sanction_lists.add(SanctionListFactory())
    head = sanctioned.head_of_household
    head.sanction_list_confirmed_match = True
    head.save(update_fields=["sanction_list_confirmed_match"])
    return sanctioned


def test_household_size_rule_targets_only_matching_households(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    sized_households: list[Household],
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, "Size 2 to 4")
        browser.assert_exact_text("New Target Population", 'h5[data-cy="page-header-title"]')
        browser.assert_exact_text("SAVE", 'button[data-cy="button-target-population-create"]')
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.assert_exact_text("ADD HOUSEHOLD RULE", '[role="dialog"] button[data-cy="button-household-rule"]')
        browser.assert_element_visible('[role="dialog"] button[data-cy="button-individual-rule"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(0), HOUSEHOLD_SIZE)
        browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.from"]', "2")
        browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.to"]', "4")
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.assert_exact_text(f"{HOUSEHOLD_SIZE}: 2 - 4", 'div[data-cy="criteria-container"]')
        tp = save_new_tp(browser, "Size 2 to 4")

        browser.wait_for_exact_text("1", '[data-cy="total-number-of-households-count"]')
        browser.assert_exact_text(
            sized_households[1].unicef_id, 'tr[data-cy="target-population-household-row"] td:nth-child(1)'
        )
        assert targeted_household_ids(tp) == {sized_households[1].unicef_id}


def test_or_criteria_target_households_matching_either_rule(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    sized_households: list[Household],
) -> None:
    smallest, middle, largest = sized_households
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, "Smallest or largest")
        add_household_size_criteria(browser, 1, 1)
        accept_missing_fsp_warning(browser)
        browser.assert_exact_text("ADD 'OR' FILTER", 'button[data-cy="button-target-population-add-criteria"]')
        add_household_size_criteria(browser, 5, 5)
        browser.wait_for_element_absent('[role="dialog"]')
        tp = save_new_tp(browser, "Smallest or largest")

        browser.wait_for_exact_text("2", '[data-cy="total-number-of-households-count"]')
        browser.assert_text_not_visible(middle.unicef_id, "table")
        assert targeted_household_ids(tp) == {smallest.unicef_id, largest.unicef_id}


def test_exclude_active_adjudication_ticket_flag_drops_household(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    sized_households: list[Household],
    smallest_household_in_adjudication: Household,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, "Without adjudication")
        add_household_size_criteria(browser, 1, 10)
        accept_missing_fsp_warning(browser)
        browser.click('[data-cy="input-flagExcludeIfActiveAdjudicationTicket"]')
        tp = save_new_tp(browser, "Without adjudication")

        browser.wait_for_exact_text("2", '[data-cy="total-number-of-households-count"]')
        browser.assert_text_not_visible(smallest_household_in_adjudication.unicef_id, "table")
        assert targeted_household_ids(tp) == {household.unicef_id for household in sized_households[1:]}


def test_exclude_household_id_in_standard_programme(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
    sized_households: list[Household],
) -> None:
    excluded = sized_households[2]
    program = built_tp.program_cycle.program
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
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/edit-tp/{built_tp.id}")
        browser.click('[data-cy="button-show-hide-exclusions"]')
        browser.type('[data-cy="input-excluded-ids"] input', excluded.unicef_id)
        browser.type('[data-cy="input-exclusion-reason"] textarea', "Moved away")
        browser.click('[data-cy="button-save"]')

        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.wait_for_exact_text("2", '[data-cy="total-number-of-households-count"]', timeout=20)
        browser.assert_text_not_visible(excluded.unicef_id, "table")
        built_tp.refresh_from_db()
        assert built_tp.excluded_ids == excluded.unicef_id
        assert excluded.unicef_id not in targeted_household_ids(built_tp)


def test_disability_rule_targets_matching_people(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    social_targeting_group: PaymentPlan,
    disability_people: dict[str, Individual],
) -> None:
    expected_criteria = f"Does the Social Worker have disability?: {DISABILITY_VALUES}"
    person = disability_people["with-disability"]
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, social_targeting_group, "People with disability")
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.assert_exact_text("ADD PEOPLE RULE", '[role="dialog"] button[data-cy="button-household-rule"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(0), "Does the Social Worker have disability?")
        select_many(browser, '[data-cy="autocomplete-target-criteria-values"]', HEARING, SEEING)
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        tp = save_new_tp(browser, "People with disability")

        browser.assert_exact_text(person.unicef_id, 'tr[data-cy="target-population-people-row"] td:nth-child(1)')
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        assert len(browser.find_elements('tr[data-cy="target-population-people-row"]')) == 1
        assert targeted_household_ids(tp) == {person.household.unicef_id}


def test_residence_status_rule_targets_refugee_households(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    residence_households: dict[str, Household],
) -> None:
    expected_criteria = "Residence status: Displaced | Refugee / Asylum Seeker"
    refugee = residence_households[REFUGEE]
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, "Refugees")
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(0), "Residence status")
        browser.click('[data-cy="autocomplete-target-criteria-values"]')
        browser.select_option_by_name(REFUGEE)
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        tp = save_new_tp(browser, "Refugees")

        browser.assert_exact_text(refugee.unicef_id, 'tr[data-cy="target-population-household-row"] td:nth-child(1)')
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        assert len(browser.find_elements('tr[data-cy="target-population-household-row"]')) == 1
        assert targeted_household_ids(tp) == {refugee.unicef_id}


SANCTION_SCREENED_TARGETS = {
    "programme-population": {
        "group": "targeting_group",
        "target": lambda request: request.getfixturevalue("sized_households")[0].unicef_id,
        "ids_input": '[data-cy="input-included-household-ids"] textarea',
        "label": "Exclude Households with an Active Sanction Screen Flag",
        "adjudication": "checkbox-exclude-if-active-adjudication-ticket",
    },
    # People programmes only filter by individual IDs.
    "people": {
        "group": "social_targeting_group",
        "target": lambda request: request.getfixturevalue("disability_people")["with-disability"].unicef_id,
        "ids_input": '[data-cy="input-included-individual-ids"] input',
        "label": "Exclude Individuals with an Active Sanction Screen Flag",
        "adjudication": "checkbox-exclude-people-if-active-adjudication-ticket",
    },
}


@pytest.fixture(params=list(SANCTION_SCREENED_TARGETS))
def sanction_screened_target(request: pytest.FixtureRequest) -> dict[str, Any]:
    """The group to target in, the ID to type and the texts to expect, for one programme type."""
    target = SANCTION_SCREENED_TARGETS[request.param]
    group = request.getfixturevalue(target["group"])
    # The sanction list checkbox only shows for programmes screened against a sanction list.
    group.cycle.program.sanction_lists.add(SanctionListFactory())
    return {**target, "group": group, "target": target["target"](request)}


def test_exclude_sanction_list_flag_is_saved(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    sanction_screened_target: dict[str, Any],
) -> None:
    group, ids_input, target, label, adjudication = (
        sanction_screened_target[key] for key in ("group", "ids_input", "target", "label", "adjudication")
    )
    sanction_checkbox = 'span[data-cy="checkbox-exclude-if-on-sanction-list"]'
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, group, "Without sanctioned")
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.type(ids_input, target)
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.check_checkbox('[data-cy="input-flagExcludeIfOnSanctionList"]')
        tp = save_new_tp(browser, "Without sanctioned")

        browser.assert_exact_text(label, f"label:has({sanction_checkbox})")
        assert browser.is_selected(f"{sanction_checkbox} input")
        assert not browser.is_selected(f'span[data-cy="{adjudication}"] input')
        assert tp.flag_exclude_if_on_sanction_list
        assert not tp.flag_exclude_if_active_adjudication_ticket


def test_criteria_combines_and_or_rules(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
) -> None:
    first_criteria = (
        "Females Age 0 - 5: 0 - 1",
        "Village: Testtown",
        f"Does the Individual have disability?: {DISABILITY_VALUES}",
    )
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, "And or criteria")
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(0), "Females Age 0 - 5")
        browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.from"]', "0")
        browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.to"]', "1")
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(1), "Village")
        browser.type('input[data-cy="input-householdsFiltersBlocks[1].value"]', "Testtown")
        browser.click('[role="dialog"] button[data-cy="button-individual-rule"]')
        choose_criteria_field(browser, INDIVIDUAL_BLOCK, "Does the Individual have disability?")
        select_many(browser, 'div[data-cy="select-many"]', HEARING, SEEING)
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.assert_exact_text("\n".join(first_criteria), 'div[data-cy="criteria-container"]')

        # Reopen the criteria and save it unchanged.
        browser.click('div[data-cy="criteria-container"] button[data-cy="button-edit"]')
        browser.wait_for_element_visible(f'[data-cy="field-chooser-{INDIVIDUAL_BLOCK}"]')
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)

        browser.assert_exact_text("ADD 'OR' FILTER", 'button[data-cy="button-target-population-add-criteria"]')
        browser.click('button[data-cy="button-target-population-add-criteria"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(0), "Males age 0 - 5 with disability")
        browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.from"]', "1")
        browser.type('input[data-cy="input-householdsFiltersBlocks[0].value.to"]', "10")
        # The missing FSP warning was already accepted for this form.
        save_criteria_dialog(browser)
        browser.wait_for_element_absent('[role="dialog"]')
        tp = save_new_tp(browser, "And or criteria")

        # The details page keeps neither the order of the criteria nor of the rules in them,
        # so tell the criteria apart by length: the OR one holds a single rule.
        or_criteria, and_criteria = sorted(
            (element.text for element in browser.find_elements('div[data-cy="criteria-container"]')), key=len
        )
        assert sorted(and_criteria.split("\n")) == sorted(first_criteria)
        assert or_criteria == "Males age 0 - 5 with disability: 1 - 10"
        assert tp.rules.count() == 2


def test_ticking_adjudication_flag_on_edit_saves_it_and_drops_household(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
    sized_households: list[Household],
    smallest_household_in_adjudication: Household,
) -> None:
    program = built_tp.program_cycle.program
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
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/edit-tp/{built_tp.id}")
        browser.check_checkbox('[data-cy="input-flagExcludeIfActiveAdjudicationTicket"]')
        browser.click('[data-cy="button-save"]')

        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.wait_for_exact_text("2", '[data-cy="total-number-of-households-count"]', timeout=20)
        browser.assert_text_not_visible(smallest_household_in_adjudication.unicef_id, "table")
        built_tp.refresh_from_db()
        assert built_tp.flag_exclude_if_active_adjudication_ticket is True


def test_ticking_sanction_flag_on_edit_saves_it_and_drops_household(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
    sized_households: list[Household],
    sanctioned_household: Household,
) -> None:
    program = built_tp.program_cycle.program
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
        browser.open(f"/{business_area.slug}/programs/{program.code}/target-population/edit-tp/{built_tp.id}")
        browser.check_checkbox('[data-cy="input-flagExcludeIfOnSanctionList"]')
        browser.click('[data-cy="button-save"]')

        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.wait_for_exact_text("2", '[data-cy="total-number-of-households-count"]', timeout=20)
        browser.assert_text_not_visible(sanctioned_household.unicef_id, "table")
        built_tp.refresh_from_db()
        assert built_tp.flag_exclude_if_on_sanction_list is True

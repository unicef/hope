from collections.abc import Callable

import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, Individual, PaymentPlan, User

from .conftest import (
    CREATE_PERMISSIONS,
    HOUSEHOLD_BLOCK,
    INDIVIDUAL_BLOCK,
    accept_missing_fsp_warning,
    choose_criteria_field,
    open_new_tp_form,
    save_criteria_dialog,
    save_new_tp,
    targeted_household_ids,
)

pytestmark = pytest.mark.django_db()

TP_NAME = "PDU criteria"


def fill_text(value: str) -> Callable[[HopeTestBrowser], None]:
    return lambda browser: browser.type(f'input[data-cy="input-{INDIVIDUAL_BLOCK}.value"]', value)


def choose_yes_no(answer: str) -> Callable[[HopeTestBrowser], None]:
    def choose(browser: HopeTestBrowser) -> None:
        browser.click(f'div[data-cy="select-{INDIVIDUAL_BLOCK}.value"]')
        browser.select_option_by_name(answer)

    return choose


def fill_range(value_from: str, value_to: str) -> Callable[[HopeTestBrowser], None]:
    def fill(browser: HopeTestBrowser) -> None:
        browser.type(f'input[data-cy="input-{INDIVIDUAL_BLOCK}.value.from"]', value_from)
        browser.type(f'input[data-cy="input-{INDIVIDUAL_BLOCK}.value.to"]', value_to)

    return fill


def fill_date_range(browser: HopeTestBrowser) -> None:
    browser.fill_date(f'input[data-cy="date-input-{INDIVIDUAL_BLOCK}.value.from"]', "2022-01-01")
    browser.fill_date(f'input[data-cy="date-input-{INDIVIDUAL_BLOCK}.value.to"]', "2022-03-03")


def tick_empty(browser: HopeTestBrowser) -> None:
    browser.check_checkbox(f'span[data-cy="input-{INDIVIDUAL_BLOCK}.isNull"]')


def add_pdu_rule(
    browser: HopeTestBrowser, label: str, round_number: str, fill_value: Callable[[HopeTestBrowser], None]
) -> None:
    browser.click('[data-cy="button-target-population-add-criteria"]')
    browser.click('[role="dialog"] button[data-cy="button-individual-rule"]')
    choose_criteria_field(browser, INDIVIDUAL_BLOCK, label)
    browser.click(f'div[data-cy="select-{INDIVIDUAL_BLOCK}.roundNumber"]')
    browser.select_option_by_name(round_number)
    fill_value(browser)
    save_criteria_dialog(browser)
    accept_missing_fsp_warning(browser)


@pytest.mark.parametrize(
    ("label", "round_number", "fill_value", "expected_criteria", "matching"),
    [
        pytest.param(
            "Test String Attribute",
            "1",
            fill_text("Text"),
            "Test String Attribute: Text\nRound 1 (Test Round String 1)",
            "first",
            id="string",
        ),
        pytest.param(
            "Test Bool Attribute",
            "2",
            choose_yes_no("Yes"),
            "Test Bool Attribute: Yes\nRound 2 (Test Round Bool 2)",
            "first",
            id="bool",
        ),
        pytest.param(
            "Test Decimal Attribute",
            "1",
            fill_range("2", "4"),
            "Test Decimal Attribute: 2 - 4\nRound 1 (Test Round Decimal 1)",
            "first",
            id="decimal",
        ),
        pytest.param(
            "Test Date Attribute",
            "1",
            fill_date_range,
            "Test Date Attribute: 2022-01-01 - 2022-03-03\nRound 1 (Test Round Date 1)",
            "first",
            id="date",
        ),
        pytest.param(
            "Test String Attribute",
            "1",
            tick_empty,
            "Test String Attribute: Empty\nRound 1 (Test Round String 1)",
            "empty",
            id="null",
        ),
    ],
)
def test_pdu_rule_targets_matching_household(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    pdu_individuals: dict[str, Individual],
    label: str,
    round_number: str,
    fill_value: Callable[[HopeTestBrowser], None],
    expected_criteria: str,
    matching: str,
) -> None:
    household_id = pdu_individuals[matching].household.unicef_id
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, TP_NAME)
        add_pdu_rule(browser, label, round_number, fill_value)
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        tp = save_new_tp(browser, TP_NAME)

        browser.assert_exact_text(household_id, 'tr[data-cy="target-population-household-row"] td:nth-child(1)')
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        browser.assert_exact_text("1", '[data-cy="total-number-of-households-count"]')
        assert len(browser.find_elements('tr[data-cy="target-population-household-row"]')) == 1
        assert targeted_household_ids(tp) == {household_id}


@pytest.mark.parametrize(
    ("label", "round_number", "fill_value", "change_value", "expected_criteria", "matching"),
    [
        pytest.param(
            "Test Bool Attribute",
            "2",
            choose_yes_no("Yes"),
            choose_yes_no("No"),
            "Test Bool Attribute: No\nRound 2 (Test Round Bool 2)",
            ("second",),
            id="bool",
        ),
        pytest.param(
            "Test Decimal Attribute",
            "1",
            fill_range("2", "4"),
            fill_range("2", "9"),
            "Test Decimal Attribute: 2 - 9\nRound 1 (Test Round Decimal 1)",
            ("first", "second"),
            id="decimal",
        ),
    ],
)
def test_edit_pdu_rule_retargets(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    pdu_individuals: dict[str, Individual],
    label: str,
    round_number: str,
    fill_value: Callable[[HopeTestBrowser], None],
    change_value: Callable[[HopeTestBrowser], None],
    expected_criteria: str,
    matching: tuple[str, ...],
) -> None:
    household_ids = {pdu_individuals[name].household.unicef_id for name in matching}
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS, Permissions.TARGETING_UPDATE):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, TP_NAME)
        add_pdu_rule(browser, label, round_number, fill_value)
        tp = save_new_tp(browser, TP_NAME)
        browser.wait_for_exact_text("1", '[data-cy="total-number-of-households-count"]')

        browser.click('a[data-cy="button-edit"]')
        browser.click('div[data-cy="criteria-container"] button[data-cy="button-edit"]')
        change_value(browser)
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        browser.click('button[data-cy="button-save"]')

        browser.wait_for_element_absent('[data-cy="edit-target-population-form"]', timeout=20)
        browser.wait_for_exact_text(str(len(household_ids)), '[data-cy="total-number-of-households-count"]', timeout=20)
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        assert len(browser.find_elements('tr[data-cy="target-population-household-row"]')) == len(household_ids)
        assert targeted_household_ids(tp) == household_ids


def test_people_pdu_rule_targets_matching_person(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    social_targeting_group: PaymentPlan,
    social_pdu_people: dict[str, Individual],
) -> None:
    expected_criteria = "Test String Attribute SW: Text\nRound 1 (Test Round String 1)"
    person = social_pdu_people["text"]
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, social_targeting_group, TP_NAME)
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.assert_exact_text("ADD PEOPLE RULE", '[role="dialog"] button[data-cy="button-household-rule"]')
        browser.click('[role="dialog"] button[data-cy="button-household-rule"]')
        choose_criteria_field(browser, HOUSEHOLD_BLOCK.format(0), "Test String Attribute SW")
        browser.click('div[data-cy="select-householdsFiltersBlocks[0].roundNumber"]')
        browser.select_option_by_name("1")
        browser.type('input[data-cy="input-householdsFiltersBlocks[0].value"]', "Text")
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        tp = save_new_tp(browser, TP_NAME)

        browser.assert_exact_text(person.unicef_id, 'tr[data-cy="target-population-people-row"] td:nth-child(1)')
        browser.assert_exact_text(expected_criteria, 'div[data-cy="criteria-container"]')
        browser.assert_exact_text("1", 'div[data-cy="label-Total Number of People"]')
        assert len(browser.find_elements('tr[data-cy="target-population-people-row"]')) == 1
        assert targeted_household_ids(tp) == {person.household.unicef_id}

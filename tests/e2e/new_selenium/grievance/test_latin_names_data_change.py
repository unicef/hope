import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.models import Household, Individual, Program

pytestmark = pytest.mark.django_db()


def _js_click(browser: HopeTestBrowser, selector: str) -> None:
    # toolbar buttons sit under the sticky page header in headless Chrome
    browser.wait_for_element_visible(selector)
    browser.js_click(selector)


def test_add_individual_stores_latin_name_as_provided(
    login: HopeTestBrowser,
    household_update_program: Program,
    household_for_update: Household,
) -> None:
    program = household_update_program
    login.open(f"/{program.business_area.slug}/programs/{program.code}/grievance/tickets/user-generated")
    login.assert_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]', timeout=60)
    login.click('a[data-cy="button-new-ticket"]')
    login.select_dropdown_option("category", "Data Change")
    login.select_dropdown_option("issueType", "Add Individual")
    login.click('button[data-cy="button-submit"]')
    login.wait_for_ready_state_complete()
    login.wait_for_element_visible('[data-cy="input-radio-household"]').click()
    login.click('button[data-cy="button-submit"]')
    login.wait_for_ready_state_complete()
    login.check_checkbox('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')

    login.type('textarea[name="description"]', "Add member with Cyrillic name")
    login.type('input[data-cy="input-individualData.fullName"]', "Дмитро Коваль")
    login.fill_date('input[name="individualData.birthDate"]', "1986-05-01")
    login.select_dropdown_option("individualData.sex", "MALE")
    # bool fields render options with an index in data-cy, so pick this one by its text
    login.click('[data-cy="select-individualData.estimatedBirthDate"]')
    login.select_listbox_element("Yes")
    login.select_dropdown_option("individualData.relationship", "WIFE_HUSBAND")

    login.type('input[data-cy="input-individualData.fullNameLatin"]', "Дмитро")
    login.click('button[data-cy="button-submit"]')
    login.assert_exact_text(
        "Only ASCII letters, spaces, hyphens and apostrophes are allowed",
        'p[data-cy="helper-text-individualData.fullNameLatin"]',
    )

    login.set_value('input[data-cy="input-individualData.fullNameLatin"]', "Dmytro Koval")
    login.click('button[data-cy="button-submit"]')
    login.wait_for_element_visible('button[data-cy="button-assign"]', timeout=60)
    login.assert_exact_text("Дмитро Коваль", 'div[data-cy="label-full name"]')

    _js_click(login, 'button[data-cy="button-assign"]')
    _js_click(login, 'button[data-cy="button-confirm-assign"]')
    _js_click(login, 'button[data-cy="button-set-to-in-progress"]')
    _js_click(login, 'button[data-cy="button-send-for-approval"]')
    login.wait_for_element_clickable('button[data-cy="button-approve"]')
    _js_click(login, 'button[data-cy="button-approve"]')
    _js_click(login, 'button[data-cy="button-confirm"]')
    _js_click(login, 'button[data-cy="button-close-ticket"]')
    _js_click(login, 'button[data-cy="button-confirm"]')
    login.assert_exact_text("Closed", 'div[data-cy="label-Status"]', timeout=60)

    added = Individual.objects.get(household=household_for_update, full_name="Дмитро Коваль")
    assert added.full_name_latin == "Dmytro Koval"
    login.open(f"/{program.business_area.slug}/programs/{program.code}/population/household/{household_for_update.pk}")
    # The members table shows the Latin name under the name as entered.
    login.assert_exact_text(
        "Дмитро Коваль\nDmytro Koval",
        f'tr[data-cy="household-members-row"]:has(a[href$="/individuals/{added.pk}"]) td:nth-child(2)',
    )

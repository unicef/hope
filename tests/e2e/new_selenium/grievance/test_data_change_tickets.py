from datetime import date

import pytest

from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.apps.grievance.models import GrievanceTicket
from hope.models import Household

from .conftest import (
    DOCUMENT_EXAMPLE,
    GRIEVANCE_PROGRAM_NAME,
    choose_ticket_type,
    give_consent,
    member_row,
    select_household,
    select_household_and_member,
    start_new_ticket,
)

pytestmark = pytest.mark.django_db()


def pick(browser: HopeTestBrowser, field: str, option: str) -> None:
    """Pick an option by its label in the select of the new member form."""
    browser.click(f'div[data-cy="select-individualData.{field}"]')
    browser.select_listbox_element(option)


def fill_mandatory_member_fields(browser: HopeTestBrowser, full_name: str) -> None:
    browser.fill_date('input[name="individualData.birthDate"]', "1986-05-01")
    browser.type('input[data-cy="input-individualData.fullName"]', full_name)
    pick(browser, "sex", "Male")
    pick(browser, "estimatedBirthDate", "Yes")
    pick(browser, "relationship", "Wife / Husband")


def start_add_member_ticket(browser: HopeTestBrowser, household: Household, description: str) -> None:
    start_new_ticket(browser)
    choose_ticket_type(browser, "Data Change", "Add Member")
    select_household(browser, household)
    give_consent(browser)
    browser.type('textarea[data-cy="input-description"]', description)


def start_member_data_update_ticket(browser: HopeTestBrowser, household: Household, description: str) -> None:
    start_new_ticket(browser)
    choose_ticket_type(browser, "Data Change", "Member Data Update")
    select_household_and_member(browser, household)
    give_consent(browser)
    browser.type('textarea[data-cy="input-description"]', description)
    browser.click('button[data-cy="button-add-new-field"]')


def test_add_member_with_all_fields(login: HopeTestBrowser, ticket_household: Household) -> None:
    start_add_member_ticket(login, ticket_household, "Add Member - TEST")
    fill_mandatory_member_fields(login, "Krido")
    login.type('input[data-cy="input-individualData.phoneNoAlternative"]', "+48 609 456 009")
    login.type('input[data-cy="input-individualData.familyName"]', "Teria")
    login.type('input[data-cy="input-individualData.givenName"]', "Krato")
    login.type('input[data-cy="input-individualData.middleName"]', "Batu")
    login.type('input[data-cy="input-individualData.email"]', "kridoteria@bukare.cz")
    login.type('input[data-cy="input-individualData.phoneNo"]', "+48 609 456 008")
    login.type('input[data-cy="input-individualData.whoAnswersAltPhone"]', "000 000 000")
    login.type('input[data-cy="input-individualData.whoAnswersPhone"]', "111 11 11")
    pick(login, "commsDisability", "A lot of difficulty")
    pick(login, "hearingDisability", "A lot of difficulty")
    pick(login, "memoryDisability", "Cannot do at all")
    pick(login, "seeingDisability", "Some difficulty")
    pick(login, "physicalDisability", "None")
    pick(login, "disability", "disabled")
    pick(login, "pregnant", "No")
    pick(login, "maritalStatus", "Married")
    pick(login, "preferredLanguage", "English | English")
    login.click('button[data-cy="button-submit"]')

    login.assert_exact_text("Add Member - TEST", 'div[data-cy="label-Description"]')
    login.assert_exact_text("Data Change", 'div[data-cy="label-Category"]')
    login.assert_exact_text("Add Member", 'div[data-cy="label-Issue Type"]')
    login.assert_exact_text("New", 'div[data-cy="label-Status"]')
    login.assert_exact_text("Not set", 'div[data-cy="label-Priority"]')
    login.assert_exact_text("Not set", 'div[data-cy="label-Urgency"]')
    login.assert_exact_text("Krido", 'div[data-cy="label-full name"]')
    login.assert_exact_text("Krato", 'div[data-cy="label-given name"]')
    login.assert_exact_text("Teria", 'div[data-cy="label-family name"]')
    login.assert_exact_text("Batu", 'div[data-cy="label-middle name"]')
    login.assert_exact_text("Married", 'div[data-cy="label-marital status"]')
    login.assert_exact_text("111 11 11", 'div[data-cy="label-who answers phone"]')
    login.assert_exact_text("000 000 000", 'div[data-cy="label-who answers alt phone"]')
    individual_data = GrievanceTicket.objects.get(
        description="Add Member - TEST"
    ).add_individual_ticket_details.individual_data
    assert individual_data["email"] == "kridoteria@bukare.cz"
    assert individual_data["seeing_disability"] == "SOME_DIFFICULTY"


def test_add_member_with_mandatory_fields(login: HopeTestBrowser, ticket_household: Household) -> None:
    start_add_member_ticket(login, ticket_household, "Add Individual - TEST")
    fill_mandatory_member_fields(login, "Krido")
    login.click('button[data-cy="button-submit"]')

    login.assert_exact_text("ASSIGN", 'button[data-cy="button-assign"]')
    login.assert_exact_text("New", 'div[data-cy="label-Status"]')
    login.assert_exact_text("Not set", 'div[data-cy="label-Priority"]')
    login.assert_exact_text("Not set", 'div[data-cy="label-Urgency"]')
    login.assert_exact_text("-", 'div[data-cy="label-Assigned to"]')
    login.assert_exact_text("Data Change", 'div[data-cy="label-Category"]')
    login.assert_exact_text("Add Member", 'div[data-cy="label-Issue Type"]')
    login.assert_exact_text(ticket_household.unicef_id, 'div[data-cy="label-Target ID"]')
    login.assert_exact_text(GRIEVANCE_PROGRAM_NAME, 'div[data-cy="label-Programme"]')
    login.assert_exact_text(ui_date(date.today()), 'div[data-cy="label-Date Created"]')
    login.assert_exact_text(ui_date(date.today()), 'div[data-cy="label-Last Modified Date"]')
    login.assert_exact_text("-", 'div[data-cy="label-Grievance Supporting Documents"]')
    login.assert_exact_text("Add Individual - TEST", 'div[data-cy="label-Description"]')
    login.assert_exact_text("Male", 'div[data-cy="label-GENDER"]')
    login.assert_exact_text("Krido", 'div[data-cy="label-full name"]')
    login.assert_exact_text("1986-05-01", 'div[data-cy="label-birth date"]')
    login.assert_exact_text("Wife / Husband", 'div[data-cy="label-relationship"]')
    login.assert_exact_text("Yes", 'div[data-cy="label-estimated birth date"]')


def test_add_member_with_photo(login: HopeTestBrowser, ticket_household: Household) -> None:
    start_add_member_ticket(login, ticket_household, "Add Individual with Photo - TEST")
    fill_mandatory_member_fields(login, "Test Photo Person")
    login.choose_file('input[type="file"]', DOCUMENT_EXAMPLE)
    login.click('button[data-cy="button-submit"]')

    login.assert_exact_text("ASSIGN", 'button[data-cy="button-assign"]')
    login.assert_exact_text("Add Individual with Photo - TEST", 'div[data-cy="label-Description"]')
    login.assert_exact_text("Male", 'div[data-cy="label-GENDER"]')
    login.assert_exact_text("Test Photo Person", 'div[data-cy="label-full name"]')
    individual_data = GrievanceTicket.objects.get(
        description="Add Individual with Photo - TEST"
    ).add_individual_ticket_details.individual_data
    assert individual_data["photo"]


def test_group_data_update_lists_requested_change(login: HopeTestBrowser, household_without_roles: Household) -> None:
    start_new_ticket(login)
    choose_ticket_type(login, "Data Change", "Group Data Update")
    select_household(login, household_without_roles)
    give_consent(login)
    login.type('textarea[data-cy="input-description"]', "Add Group - TEST")
    login.click('div[data-cy="select-householdDataUpdateFields[0].fieldName"]')
    login.select_listbox_element("Females age 12 - 17 with disability")
    login.type('input[data-cy="input-householdDataUpdateFields[0].fieldValue"]', "1")
    login.click('button[data-cy="button-submit"]')

    # the field name is lower case in the DOM and capitalized with CSS
    row = 'tr[role="checkbox"]:contains("female age group 12 17 disabled count")'
    login.assert_exact_text("Female Age Group 12 17 Disabled Count", f'{row} td[data-cy="field-name"]')
    login.assert_exact_text("-", f'{row} td[data-cy="current-value"]')
    login.assert_exact_text("1", f'{row} td[data-cy="new-value"]')


def test_member_data_update_lists_requested_changes(login: HopeTestBrowser, ticket_household: Household) -> None:
    start_member_data_update_ticket(login, ticket_household, "Add Member Data Update - TEST")
    login.click('div[data-cy="select-individualDataUpdateFields[0].fieldName"]')
    login.select_listbox_element("Gender")
    login.click('div[data-cy="input-individual-data-Gender"]')
    login.select_listbox_element("Female")
    login.click('div[data-cy="select-individualDataUpdateFields[1].fieldName"]')
    login.select_listbox_element("Preferred language")
    login.click('div[data-cy="input-individual-data-Preferred language"]')
    login.select_listbox_element("English | English")
    login.click('button[data-cy="button-submit"]')

    gender = 'tr[role="checkbox"]:contains("gender")'
    language = 'tr[role="checkbox"]:contains("preferred language")'
    login.assert_exact_text("Male", f'{gender} td[data-cy="current-value"]')
    login.assert_exact_text("Female", f'{gender} td[data-cy="new-value"]')
    login.assert_exact_text("Preferred Language", f'{language} td[data-cy="field-name"]')
    login.assert_exact_text("English | English", f'{language} td[data-cy="new-value"]')


def test_member_data_update_with_photo(login: HopeTestBrowser, ticket_household: Household) -> None:
    start_member_data_update_ticket(login, ticket_household, "Individual Data Update with Photo - TEST")
    login.click('div[data-cy="select-individualDataUpdateFields[0].fieldName"]')
    login.select_listbox_element("Individual's photo")
    login.choose_file('input[type="file"]', DOCUMENT_EXAMPLE)
    login.click('button[data-cy="button-submit"]')

    login.assert_exact_text("ASSIGN", 'button[data-cy="button-assign"]')
    login.assert_exact_text("Individual Data Update with Photo - TEST", 'div[data-cy="label-Description"]')
    individual_data = GrievanceTicket.objects.get(
        description="Individual Data Update with Photo - TEST"
    ).individual_data_update_ticket_details.individual_data
    assert individual_data["photo"]["value"]


def test_identity_verification_shows_household_and_member_data(
    login: HopeTestBrowser, ticket_household: Household
) -> None:
    head = ticket_household.head_of_household
    start_new_ticket(login)
    choose_ticket_type(login, "Data Change", "Member Data Update")
    login.click('button[data-cy="look-up-individual"]')
    login.click(member_row(head))
    login.click('button[data-cy="button-submit"]')

    login.check_checkbox('[data-cy="input-questionnaire_size"]')
    login.assert_exact_text("3", 'div[data-cy="label-Group Size"]')
    login.check_checkbox('[data-cy="input-questionnaire_maleChildrenCount"]')
    login.assert_exact_text("-", 'div[data-cy="label-Number of Male Children"]')
    login.check_checkbox('[data-cy="input-questionnaire_femaleChildrenCount"]')
    login.assert_exact_text("-", 'div[data-cy="label-Number of Female Children"]')
    login.check_checkbox('[data-cy="input-questionnaire_childrenDisabledCount"]')
    login.assert_exact_text("-", 'div[data-cy="label-Number of Disabled Children"]')
    login.check_checkbox('[data-cy="input-questionnaire_headOfHousehold"]')
    login.assert_exact_text("Jan Kowalski", 'div[data-cy="label-Head of Group"]')
    login.check_checkbox('[data-cy="input-questionnaire_countryOrigin"]')
    login.assert_exact_text("Afghanistan", 'div[data-cy="label-Country of Origin"]')
    login.check_checkbox('[data-cy="input-questionnaire_address"]')
    login.assert_exact_text("Karta-e-Mamorin", 'div[data-cy="label-Address"]')
    login.check_checkbox('[data-cy="input-questionnaire_village"]')
    login.assert_exact_text("Wroclaw", 'div[data-cy="label-Village"]')
    login.check_checkbox('[data-cy="input-questionnaire_admin1"]')
    login.assert_exact_text("-", 'div[data-cy="label-Administrative Level 1"]')
    login.check_checkbox('[data-cy="input-questionnaire_admin2"]')
    login.assert_exact_text("-", 'div[data-cy="label-Administrative Level 2"]')
    login.check_checkbox('[data-cy="input-questionnaire_admin3"]')
    login.assert_exact_text("-", 'div[data-cy="label-Administrative Level 3"]')
    login.check_checkbox('[data-cy="input-questionnaire_admin4"]')
    login.assert_exact_text("-", 'div[data-cy="label-Administrative Level 4"]')
    login.check_checkbox('[data-cy="input-questionnaire_months_displaced_h_f"]')
    login.assert_exact_text("-", 'div[data-cy="label-LENGTH OF TIME SINCE ARRIVAL"]')
    login.check_checkbox('[data-cy="input-questionnaire_fullName"]')
    login.assert_exact_text("Jan Kowalski", 'div[data-cy="label-Member full name"]')
    login.check_checkbox('[data-cy="input-questionnaire_birthDate"]')
    login.assert_exact_text("1985-03-14", 'div[data-cy="label-Birth Date"]')
    login.check_checkbox('[data-cy="input-questionnaire_sex"]')
    login.assert_exact_text("Male", 'div[data-cy="label-Gender"]')
    login.check_checkbox('[data-cy="input-questionnaire_phoneNo"]')
    login.assert_exact_text("+48609456008", 'div[data-cy="label-Phone Number"]')
    login.check_checkbox('[data-cy="input-questionnaire_relationship"]')
    login.assert_exact_text("Head of household (self)", 'div[data-cy="label-Relationship to Head of Group"]')
    login.check_checkbox('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')

    login.assert_element_visible('textarea[data-cy="input-description"]')

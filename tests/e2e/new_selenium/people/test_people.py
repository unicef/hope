from datetime import date

from dateutil.relativedelta import relativedelta
import pytest

from e2e.new_selenium.people.conftest import PEOPLE_MENU
from e2e.new_selenium.programme_population.conftest import assert_labels, label, open_from_menu
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.household.const import FEMALE
from hope.models import Individual, Payment, Program

pytestmark = pytest.mark.django_db()

DETAILS_LABELS = {
    "Full Name": "Stacey Freeman",
    "Given Name": "Stacey",
    "Middle Name": "-",
    "Family Name": "Freeman",
    "Gender": "Male",
    "Date of Birth": "15 Jan 1986",
    "Estimated Date of Birth": "No",
    "Marital Status": "Married",
    "Work Status": "Not provided",
    "Pregnant": "No",
    "Role": "Primary collector",
    "Preferred language": "-",
    "Residence Status": "Non-displaced | Host",
    "Type": "Beneficiary",
    "Country": "-",
    "Country of Origin": "-",
    "Address": "-",
    "Vilage": "Test Village",
    "Zip Code": "-",
    "Administrative Level 1": "-",
    "Administrative Level 2": "-",
    "Administrative Level 3": "-",
    "Administrative Level 4": "-",
    "Geolocation": "-",
    "Observed disabilities": "Difficulty seeing (even if wearing glasses)",
    "Seeing disability severity": "None",
    "Hearing disability severity": "None",
    "Physical disability severity": "None",
    "Remembering or concentrating disability severity": "None",
    "Communicating disability severity": "None",
    "Disability": "Not Disabled",
    "issued": "-",
    "Email": "stacey@example.com",
    "Phone Number": "-",
    "Alternative Phone Number": "-",
    "Date of last screening against sanctions list": "-",
    "Linked Grievances": "-",
}


def js_click(browser: HopeTestBrowser, selector: str) -> None:
    # toolbar buttons sit under the sticky page header in headless Chrome
    browser.wait_for_element_clickable(selector)
    browser.js_click(selector)


def test_people_list_is_empty_without_people(program: Program, login: HopeTestBrowser) -> None:
    open_from_menu(login, program, *PEOPLE_MENU)

    login.assert_exact_text("People", 'h6[data-cy="table-title"]')
    login.assert_exact_text("Rows per page:\n10\n0–0 of 0", 'div[data-cy="table-pagination"]')
    login.assert_exact_text("Individual ID Individual Status Type Age Gender Administrative Level 2", "thead tr")


def test_person_details_shows_person(person: Individual, program: Program, login: HopeTestBrowser) -> None:
    open_from_menu(login, program, *PEOPLE_MENU)
    login.assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')
    login.assert_exact_text("Stacey Freeman", 'tr[data-cy="individual-table-row"] td:nth-child(3)')

    login.click('tr[data-cy="individual-table-row"]')

    login.assert_exact_text(f"Individual ID: {person.unicef_id}", 'h5[data-cy="page-header-title"]')
    assert_labels(login, DETAILS_LABELS)
    age = relativedelta(date.today(), person.birth_date).years
    login.assert_exact_text(str(age), label("Age"))
    rdi = person.registration_data_import
    login.assert_exact_text(program.data_collecting_type.label, label("Data Collecting Type"))
    login.assert_exact_text("Rows per page:\n5\n0–0 of 0", 'div[data-cy="table-pagination"]')
    login.assert_exact_text(rdi.data_source, label("Source"))
    login.assert_exact_text(rdi.name, label("Import name"))
    login.assert_exact_text(rdi.imported_by.email, label("User name"))
    login.assert_exact_text(ui_date(person.household.last_registration_date), label("Registration Date"))


def test_person_details_shows_payment(payment: Payment, program: Program, login: HopeTestBrowser) -> None:
    open_from_menu(login, program, *PEOPLE_MENU)

    login.click('tr[data-cy="individual-table-row"]')

    login.assert_exact_text("USD 21.36", label("Total Cash Received"))
    login.assert_exact_text(payment.unicef_id, 'tr[role="checkbox"] td:nth-child(1)')
    login.assert_exact_text("DELIVERED FULLY", 'tr[role="checkbox"] td:nth-child(2)')
    login.assert_exact_text("PLN 21.36", 'tr[role="checkbox"] td:nth-child(7)')
    assert len(login.find_elements('tr[role="checkbox"]')) == 1


@pytest.mark.parametrize(
    ("category", "issue_type"),
    [pytest.param("Data Change", "Member Data Update", id="data-change-member-data-update")],
)
def test_person_data_updated_after_grievance_ticket_processed(
    category: str, issue_type: str, person: Individual, program: Program, login: HopeTestBrowser
) -> None:
    login.open(f"/{program.business_area.slug}/programs/all/list")
    login.click('a[data-cy="nav-Grievance"]')
    login.assert_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]')
    login.click('a[data-cy="button-new-ticket"]')
    login.select_dropdown_option("category", category)
    login.select_dropdown_option("issueType", issue_type)
    login.assert_exact_text(category, 'div[data-cy="select-category"]')
    login.assert_exact_text(issue_type, 'div[data-cy="select-issueType"]')
    login.click('button[data-cy="button-submit"]')
    login.click('button[data-cy="look-up-individual"]')
    login.click('tr[data-cy="individual-table-row"]')
    login.click('button[data-cy="button-submit"]')
    login.check_checkbox('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')

    login.type('textarea[name="description"]', "Update person - TEST")
    login.click('button[data-cy="button-add-new-field"]')
    login.click('div[data-cy="select-individualDataUpdateFields[0].fieldName"]')
    login.select_listbox_element("Gender")
    login.click('div[data-cy="input-individual-data-Gender"]')
    login.select_listbox_element("Female")
    login.click('div[data-cy="select-individualDataUpdateFields[1].fieldName"]')
    login.select_listbox_element("Preferred language")
    login.click('div[data-cy="input-individual-data-Preferred language"]')
    login.select_listbox_element("English | English")
    login.click('button[data-cy="button-submit"]')

    login.wait_for_element_visible('span[data-cy="checkbox-requested-data-change"]', timeout=60)
    gender_row = 'tr[role="checkbox"]:nth-child(1)'
    language_row = 'tr[role="checkbox"]:nth-child(2)'
    login.assert_exact_text("Gender", f"{gender_row} td:nth-child(2)")
    login.assert_exact_text("Female", f"{gender_row} td:nth-child(4)")
    login.assert_exact_text("Preferred Language", f"{language_row} td:nth-child(2)")
    login.assert_exact_text("English | English", f"{language_row} td:nth-child(4)")

    js_click(login, 'button[data-cy="button-assign"]')
    js_click(login, 'button[data-cy="button-confirm-assign"]')
    js_click(login, 'button[data-cy="button-set-to-in-progress"]')
    js_click(login, 'button[data-cy="button-send-for-approval"]')
    login.wait_for_element_clickable('button[data-cy="button-close-ticket"]')
    login.check_checkbox(f'{gender_row} span[data-cy="checkbox-requested-data-change"]')
    login.check_checkbox(f'{language_row} span[data-cy="checkbox-requested-data-change"]')
    js_click(login, 'button[data-cy="button-approve"]')
    js_click(login, 'button[data-cy="button-confirm"]')
    login.wait_for_element_absent('button[data-cy="button-confirm"]')
    js_click(login, 'button[data-cy="button-close-ticket"]')
    js_click(login, 'button[data-cy="button-confirm"]')
    login.wait_for_text("Closed", label("Status"), timeout=60)
    login.assert_exact_text("Closed", label("Status"))
    login.assert_exact_text(f"Ticket ID: {GrievanceTicket.objects.get().unicef_id}", 'h5[data-cy="page-header-title"]')

    open_from_menu(login, program, *PEOPLE_MENU)
    login.click('tr[data-cy="individual-table-row"]')
    login.assert_exact_text("Female", label("Gender"))
    login.assert_exact_text("en-us", label("Preferred language"))
    person.refresh_from_db()
    assert person.sex == FEMALE
    assert person.preferred_language == "en-us"

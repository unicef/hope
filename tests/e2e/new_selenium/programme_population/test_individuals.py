from datetime import date

from dateutil.relativedelta import relativedelta
import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels, label, open_from_menu
from extras.test_utils.factories import (
    HouseholdFactory,
    IndividualFactory,
    RegistrationDataImportFactory,
)
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.household.const import FEMALE, HEAD, MARRIED
from hope.models import BusinessArea, Household, Program

pytestmark = pytest.mark.django_db()

# Born a day past her 83rd birthday, so the age shown is 83 whatever day the test runs.
BIRTH_DATE = date.today() - relativedelta(years=83, days=1)

DETAILS_LABELS = {
    "Full Name": "Alicja Kowalska",
    "Given Name": "Alicja",
    "Middle Name": "-",
    "Family Name": "Kowalska",
    "Gender": "Female",
    "Age": "83",
    "Date of Birth": BIRTH_DATE.strftime("%-d %b %Y"),
    "Estimated Date of Birth": "No",
    "Marital Status": "Married",
    "Work Status": "Not provided",
    "Pregnant": "Yes",
    "Role": "Primary collector",
    "Relationship to Head Of Items Group": "Head of household (self)",
    "Preferred language": "-",
    "Observed disabilities": "None",
    "Seeing disability severity": "None",
    "Hearing disability severity": "None",
    "Physical disability severity": "None",
    "Remembering or concentrating disability severity": "None",
    "Communicating disability severity": "None",
    "Disability": "Not Disabled",
    "Email": "fake111test@email.com",
    "Phone Number": "Invalid Phone Number",
    "Alternative Phone Number": "-",
    "Date of last screening against sanctions list": "-",
}


@pytest.fixture
def household(program: Program, business_area: BusinessArea) -> Household:
    rdi = RegistrationDataImportFactory(business_area=business_area, program=program)
    head = IndividualFactory(
        household=None,
        business_area=business_area,
        program=program,
        registration_data_import=rdi,
        full_name="Alicja Kowalska",
        given_name="Alicja",
        middle_name="",
        family_name="Kowalska",
        sex=FEMALE,
        birth_date=BIRTH_DATE,
        marital_status=MARRIED,
        pregnant=True,
        email="fake111test@email.com",
        phone_no="0048503123555",
        relationship=HEAD,
    )
    return HouseholdFactory(
        unicef_id="HH-00-0000.1380",
        business_area=business_area,
        program=program,
        registration_data_import=rdi,
        head_of_household=head,
        size=1,
    )


def test_individuals_list_shows_individual(household: Household, program: Program, login: HopeTestBrowser) -> None:
    head = household.head_of_household
    open_from_menu(login, program, "Main Menu", "Items")

    login.assert_exact_text("Items", 'h6[data-cy="table-title"]')
    login.assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')
    login.assert_exact_text(head.unicef_id, 'tr[data-cy="individual-table-row"] td:nth-child(2)')
    login.assert_exact_text("Alicja Kowalska", 'tr[data-cy="individual-table-row"] td:nth-child(3)')
    login.assert_exact_text(household.unicef_id, 'tr[data-cy="individual-table-row"] td:nth-child(4)')
    login.assert_exact_text("Head of household (self)", 'tr[data-cy="individual-table-row"] td:nth-child(5)')
    login.assert_exact_text("Female", 'tr[data-cy="individual-table-row"] td:nth-child(7)')
    login.assert_exact_text(
        "Item ID Item Items Group ID Relationship to Head of Items Group Age Gender Administrative Level 2",
        "thead tr",
    )


def test_individual_details_shows_individual(household: Household, program: Program, login: HopeTestBrowser) -> None:
    head = household.head_of_household
    open_from_menu(login, program, "Main Menu", "Items")

    login.click('tr[data-cy="individual-table-row"]')

    login.assert_exact_text(f"Item ID: {head.unicef_id}", 'h5[data-cy="page-header-title"]')
    assert_labels(login, DETAILS_LABELS)
    login.assert_exact_text(household.unicef_id, label("Items Group ID"))
    login.assert_exact_text(f"{household.unicef_id} -Primary collector", label("Linked Items Groups"))

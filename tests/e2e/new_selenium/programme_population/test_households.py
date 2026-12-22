from datetime import UTC, datetime

import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels, label, open_from_menu
from extras.test_utils.factories import (
    HouseholdFactory,
    IndividualFactory,
    RegistrationDataImportFactory,
    UserFactory,
)
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.household.const import REFUGEE
from hope.models import Area, BusinessArea, Country, Household, Program

pytestmark = pytest.mark.django_db()

DETAILS_LABELS = {
    "Items Group Size": "3",
    "Residence Status": "Displaced | Refugee / Asylum Seeker",
    "Head of Items Group": "Agata Kowalska",
    "Country": "Afghanistan",
    "Country of Origin": "Afghanistan",
    "Address": "938 Luna Cliffs Apt. 551 Jameschester, SC 24934",
    "Village": "Small One",
    "Zip code": "-",
    "Administrative Level 1": "Kabul",
    "Administrative Level 2": "-",
    "Administrative Level 3": "-",
    "Administrative Level 4": "-",
    "Geolocation": "-",
    "UNHCR CASE ID": "-",
    "LENGTH OF TIME SINCE ARRIVAL": "-",
    "NUMBER OF TIMES DISPLACED": "-",
    "Linked Grievances": "-",
    "Cash received": "USD 0.00",
    "Total Cash Received": "USD 0.00",
}


@pytest.fixture
def household(program: Program, business_area: BusinessArea) -> Household:
    rdi = RegistrationDataImportFactory(
        imported_by=UserFactory(email="importer@example.com"),
        business_area=business_area,
        program=program,
        import_date=datetime(2022, 1, 29, tzinfo=UTC),
    )
    afghanistan = Country.objects.get(name="Afghanistan")
    head = IndividualFactory(
        household=None,
        business_area=business_area,
        program=program,
        full_name="Agata Kowalska",
        registration_data_import=rdi,
    )
    return HouseholdFactory(
        unicef_id="HH-00-0000.1380",
        business_area=business_area,
        program=program,
        registration_data_import=rdi,
        head_of_household=head,
        admin1=Area.objects.get(name="Kabul", area_type__area_level=1),
        size=7,
        residence_status=REFUGEE,
        address="938 Luna Cliffs Apt. 551 Jameschester, SC 24934",
        village="Small One",
        country_origin=afghanistan,
        country=afghanistan,
        kab_female_age_group_0_5_count=2,
        kab_female_age_group_0_5_disabled_count=1,
        kab_male_age_group_0_5_count=0,
        kab_size=3,
    )


def test_households_list_shows_household(household: Household, program: Program, login: HopeTestBrowser) -> None:
    open_from_menu(login, program, "Main Menu", "Items Groups")

    login.assert_exact_text("Items Groups", 'h6[data-cy="table-title"]')
    login.assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')
    login.assert_exact_text(household.unicef_id, 'tr[data-cy="household-table-row"] td:nth-child(2)')
    login.assert_exact_text("Agata Kowalska", 'tr[data-cy="household-table-row"] td:nth-child(4)')
    login.assert_exact_text("7", 'tr[data-cy="household-table-row"] td:nth-child(5)')
    login.assert_exact_text("Displaced | Refugee / Asylum Seeker", 'tr[data-cy="household-table-row"] td:nth-child(7)')
    login.assert_exact_text(
        "Items Group ID\nStatus\nHead of Items Group\nItems Group Size\nAdministrative Level 2\nResidence Status\n"
        "Total Cash Received\nRegistration Date\nFacility Name",
        "thead tr",
    )


def test_household_details_shows_household(household: Household, program: Program, login: HopeTestBrowser) -> None:
    rdi = household.registration_data_import
    open_from_menu(login, program, "Main Menu", "Items Groups")

    login.click('tr[data-cy="household-table-row"]')

    login.assert_exact_text(f"Items Group: {household.unicef_id}", 'h5[data-cy="page-header-title"]')
    assert_labels(login, DETAILS_LABELS)
    login.assert_exact_text("ACTIVE", 'div[data-cy="status-container"]')
    login.assert_exact_text("Items Group Members", 'h6[data-cy="table-title"]')
    login.assert_exact_text("Item ID", 'span[data-cy="table-label"]')
    login.assert_exact_text(
        household.head_of_household.unicef_id, 'tr[data-cy="household-members-row"] td:nth-child(1)'
    )
    login.assert_exact_text("Agata Kowalska", 'tr[data-cy="household-members-row"] td:nth-child(2)')
    login.assert_exact_text(
        "No results\nTry adjusting your search or your filters to find what you are looking for.",
        '[data-cy="payments-household-table"] tbody',
    )
    login.assert_exact_text(rdi.data_source, label("Source"))
    login.assert_exact_text(rdi.name, label("Import name"))
    login.assert_exact_text(household.last_registration_date.strftime("%-d %b %Y"), label("Registration Date"))
    login.assert_exact_text("importer@example.com", label("User name"))
    # The "Main Menu" beneficiary group labels members as "Items".
    login.assert_exact_text("Items Reported by Data Subjects", 'h6[data-cy="kab-title"]')
    # age group, females, with disability, pregnant, (spacer), males, with disability;
    # both the unset male disabled counter and the zero male counter render as "-"
    login.assert_exact_text("0 - 5 2 1 - - -", '[data-cy="row05"]')
    login.assert_exact_text("3", '[data-cy="kab-size"] div[data-cy="label-Size"]')
    login.assert_element_visible('[data-cy="kab-info"]')

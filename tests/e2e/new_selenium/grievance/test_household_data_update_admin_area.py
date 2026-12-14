import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.models import Household, Program

pytestmark = pytest.mark.django_db()


ADMIN_AREA_FIELD_LABEL = "Household resides in which Admin 2?"
ADMIN_AREA_VALUE = "AF0102"
ADMIN_AREA_LABEL = "Dehsabz-AF0102"


def test_household_data_update_admin_area_resolves_pcode_to_label(
    login: HopeTestBrowser,
    household_update_program: Program,
    household_for_update: Household,
) -> None:
    """Admin 2 can be selected in a Household Data Update ticket."""
    browser = login
    program = household_update_program

    browser.open(f"/{program.business_area.slug}/programs/{program.code}/grievance/tickets/user-generated")
    browser.wait_for_text("Grievance Tickets", 'h5[data-cy="page-header-title"]', timeout=60)

    browser.click('a[data-cy="button-new-ticket"]')
    browser.select_dropdown_option("category", "Data Change")
    browser.select_dropdown_option("issueType", "Household Data Update")
    browser.click('button[data-cy="button-submit"]')

    browser.wait_for_ready_state_complete()
    browser.wait_for_element_visible('[data-cy="input-radio-household"]').click()
    browser.click('button[data-cy="button-submit"]')

    browser.wait_for_ready_state_complete()
    browser.check_checkbox('[data-cy="input-consent"]')
    browser.click('button[data-cy="button-submit"]')

    browser.type('textarea[name="description"]', "Admin area update regression #6006")
    browser.select_dropdown_option("householdDataUpdateFields[0].fieldName", ADMIN_AREA_FIELD_LABEL)

    browser.select_dropdown_option("householdDataUpdateFields[0].fieldValue", ADMIN_AREA_VALUE)

    browser.click('button[data-cy="button-submit"]')

    browser.wait_for_element_visible('[data-cy="table-cell-new-value"]', timeout=60)
    browser.assert_text(ADMIN_AREA_LABEL)

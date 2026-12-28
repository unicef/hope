import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.models import Household, Program

pytestmark = pytest.mark.django_db()


ADMIN_AREA_FIELD_LABEL = "Household resides in which admin area?"
ADMIN_AREA_OPTION = "Dehsabz - AF0102"


def test_household_data_update_admin_area_resolves_pcode_to_label(
    login: HopeTestBrowser,
    household_update_program: Program,
    household_for_update: Household,
) -> None:
    """Regression test for PR #6006.
    Adding an "Admin Area" (admin_area_title) change to a Household Data Update ticket must
    populate the value dropdown
    """
    program = household_update_program

    login.open(f"/{program.business_area.slug}/programs/{program.code}/grievance/tickets/user-generated")
    login.assert_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]', timeout=60)

    login.click('a[data-cy="button-new-ticket"]')
    login.select_dropdown_option("category", "Data Change")
    login.select_dropdown_option("issueType", "Household Data Update")
    login.click('button[data-cy="button-submit"]')

    login.wait_for_ready_state_complete()
    login.wait_for_element_visible('[data-cy="input-radio-household"]').click()
    login.click('button[data-cy="button-submit"]')

    login.wait_for_ready_state_complete()
    login.check_checkbox('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')

    login.type('textarea[name="description"]', "Admin area update regression #6006")
    login.select_dropdown_option("householdDataUpdateFields[0].fieldName", ADMIN_AREA_FIELD_LABEL)

    admin_area_input = '[data-cy="input-householdDataUpdateFields[0].fieldValue"]'
    login.wait_for_element_visible(admin_area_input).click()
    login.type(admin_area_input, "Dehsabz")
    login.select_listbox_element(ADMIN_AREA_OPTION, timeout=30)

    login.click('button[data-cy="button-submit"]')

    login.assert_exact_text(ADMIN_AREA_OPTION, 'td[data-cy="new-value"]', timeout=60)

from collections.abc import Callable

import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BusinessArea, Household, PaymentPlan, PaymentPlanGroup, User

from .conftest import (
    CREATE_PERMISSIONS,
    accept_missing_fsp_warning,
    open_new_tp_form,
    save_criteria_dialog,
    save_new_tp,
    targeted_household_ids,
)

pytestmark = pytest.mark.django_db()

HOUSEHOLD_IDS = '[data-cy="input-included-household-ids"] textarea'
INDIVIDUAL_IDS = '[data-cy="input-included-individual-ids"] input'


@pytest.mark.parametrize(
    ("ids_input", "beneficiary_id"),
    [
        pytest.param(HOUSEHOLD_IDS, lambda household: household.unicef_id, id="household"),
        pytest.param(INDIVIDUAL_IDS, lambda household: household.head_of_household.unicef_id, id="individual"),
    ],
)
def test_create_tp_by_ids(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlanGroup,
    sized_households: list[Household],
    ids_input: str,
    beneficiary_id: Callable[[Household], str],
) -> None:
    household = sized_households[1]
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, "By IDs")
        browser.assert_text("New Target Population", 'h5[data-cy="page-header-title"]')
        browser.assert_text("SAVE", 'button[data-cy="button-target-population-create"]')
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.assert_element_visible(HOUSEHOLD_IDS)
        browser.assert_element_visible(INDIVIDUAL_IDS)
        browser.type(ids_input, beneficiary_id(household))
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        tp = save_new_tp(browser, "By IDs")

        browser.wait_for_exact_text("1", 'div[data-cy="label-Total Number of Households"]')
        browser.assert_text("OPEN", 'div[data-cy="label-Status"]')
        tp.refresh_from_db()
        assert tp.status == PaymentPlan.Status.TP_OPEN
        assert tp.total_households_count == 1
        assert tp.total_individuals_count == 1
        browser.assert_exact_text("1", 'div[data-cy="label-Targeted Individuals"]')
        assert targeted_household_ids(tp) == {household.unicef_id}

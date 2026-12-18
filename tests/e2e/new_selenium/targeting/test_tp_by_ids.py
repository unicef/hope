from collections.abc import Callable

import pytest

from e2e.new_selenium.conftest import grant_permission
from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BusinessArea, Household, PaymentList, PaymentPlan, User

from .conftest import (
    CREATE_PERMISSIONS,
    accept_missing_fsp_warning,
    open_new_tp_form,
    save_criteria_dialog,
    save_new_tp,
    targeted_household_ids,
)

pytestmark = pytest.mark.django_db()


@pytest.mark.parametrize(
    ("ids_input", "beneficiary_id"),
    [
        pytest.param(
            '[data-cy="input-included-household-ids"] textarea', lambda household: household.unicef_id, id="household"
        ),
        pytest.param(
            '[data-cy="input-included-individual-ids"] input',
            lambda household: household.head_of_household.unicef_id,
            id="individual",
        ),
    ],
)
def test_create_tp_by_ids(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    targeting_group: PaymentPlan,
    sized_households: list[Household],
    ids_input: str,
    beneficiary_id: Callable[[Household], str],
) -> None:
    household = sized_households[1]
    with grant_permission(user_with_no_permissions, business_area, *CREATE_PERMISSIONS):
        browser.login(username="noperm_user")
        open_new_tp_form(browser, targeting_group, "By IDs")
        browser.assert_exact_text("New Target Population", 'h5[data-cy="page-header-title"]')
        browser.assert_exact_text("SAVE", 'button[data-cy="button-target-population-create"]')
        browser.click('[data-cy="button-target-population-add-criteria"]')
        browser.assert_element_visible('[data-cy="input-included-household-ids"] textarea')
        browser.assert_element_visible('[data-cy="input-included-individual-ids"] input')
        browser.type(ids_input, beneficiary_id(household))
        save_criteria_dialog(browser)
        accept_missing_fsp_warning(browser)
        tp = save_new_tp(browser, "By IDs")

        assert_labels(browser, {"Total Number of Households": "1", "Status": "OPEN", "Targeted Individuals": "1"})
        tp.refresh_from_db()
        assert tp.status == PaymentList.Status.TP_OPEN
        assert tp.total_households_count == 1
        assert tp.total_individuals_count == 1
        assert targeted_household_ids(tp) == {household.unicef_id}

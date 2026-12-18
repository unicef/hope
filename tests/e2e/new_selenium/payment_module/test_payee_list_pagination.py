import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.models import PaymentList

from .conftest import payment_list_url

pytestmark = pytest.mark.django_db()

# Regression test for PR #6064 -- https://github.com/unicef/hope/pull/6064
# "Hotfix // Payments ordering by created_at". The Payment Plan Payee List rendered blank


def test_payee_list_second_page_is_not_blank(
    login: HopeTestBrowser,
    payment_list_for_pagination: tuple[PaymentList, str, str],
) -> None:
    payment_list, page_one_unicef_id, page_two_unicef_id = payment_list_for_pagination
    login.open(payment_list_url(payment_list))

    # Payee List loaded; the newest payment is shown first on page 1.
    login.assert_exact_text("Payee List", 'div[data-cy="eligible-payments-table"] h6[data-cy="table-title"]')
    login.assert_exact_text(
        page_one_unicef_id,
        'div[data-cy="eligible-payments-table"] tr[data-cy^="payment-row-"]:first-child td[data-cy="payment-id-cell"]',
    )

    login.wait_for_element_clickable(
        'div[data-cy="eligible-payments-table"] [data-cy="table-pagination"] button[aria-label="next page"]'
    ).click()

    # Regression: page 2 must render the oldest payment last, not a blank list (PR #6064).
    login.assert_exact_text(
        page_two_unicef_id,
        'div[data-cy="eligible-payments-table"] tr[data-cy^="payment-row-"]:last-child td[data-cy="payment-id-cell"]',
    )
    login.assert_exact_text(
        "Rows per page:\n10\n11–12 of 12", 'div[data-cy="eligible-payments-table"] div[data-cy="table-pagination"]'
    )

import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.models import PaymentList

from .conftest import PAYMENT_PLANS_PROGRAM_NAME, payment_list_url

pytestmark = pytest.mark.django_db()


def test_payment_plans_list_shows_payment_plan_of_payment_list(
    login: HopeTestBrowser,
    accepted_payment_list_without_payments: PaymentList,
) -> None:
    payment_plan = accepted_payment_list_without_payments.payment_plan

    login.select_global_program(PAYMENT_PLANS_PROGRAM_NAME)
    login.open_nav_section("Payment Module")
    login.click('a[data-cy="nav-Payment Plans"]')

    login.assert_exact_text("Payment Plans", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("Payment Plans", 'h6[data-cy="table-title"]')
    login.assert_exact_text("Cycle\nName\nPayment Plan ID\nStatus", "thead tr")
    row = f'tr[data-cy="payment-plan-row-{payment_plan.unicef_id}"]'
    login.assert_exact_text(payment_plan.name, f'{row} td[data-cy="payment-plan-name"]')
    login.assert_exact_text(payment_plan.unicef_id, f"{row} td:nth-child(3)")


def test_payment_list_details_shows_summary(
    login: HopeTestBrowser,
    accepted_payment_list_without_payments: PaymentList,
) -> None:
    payment_list = accepted_payment_list_without_payments

    login.open(payment_list_url(payment_list))

    login.assert_exact_text(payment_list.unicef_id, 'span[data-cy="pp-unicef-id"]')
    login.assert_exact_text("ACCEPTED", 'div[data-cy="status-container"]')
    login.assert_exact_text("EXPORT XLSX", 'button[data-cy="button-export-xlsx"]')
    login.assert_exact_text("CREATE", 'button[data-cy="button-create-exclusions"]')
    login.assert_element_present('div[data-cy="chart-container"]')
    assert_labels(
        login,
        {
            "Currency": "USD",
            "Dispersion Start Date": ui_date(payment_list.dispersion_start_date),
            "Dispersion End Date": ui_date(payment_list.dispersion_end_date),
            "Related Follow-Up Payment Lists": "-",
            "Female Children": "0",
            "Female Adults": "0",
            "Male Children": "0",
            "Male Adults": "0",
            "Total Number of Items Groups": "0",
            "Targeted Items": "0",
        },
    )
    login.assert_exact_text("Payee List", 'div[data-cy="eligible-payments-table"] h6[data-cy="table-title"]')
    login.assert_exact_text("UPLOAD FILE", 'button[data-cy="button-import"]')
    login.assert_exact_text(
        "Payment ID\nItems Group ID\nItems Group Size\nAdministrative Level 2\nCollector\nFSP\nEntitlement\n"
        "Delivered Quantity\nStatus\nFSP Auth Code\nReconciliation",
        'div[data-cy="eligible-payments-table"] thead tr',
    )

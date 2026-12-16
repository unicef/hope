import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.models import PaymentPlan

from .conftest import PAYMENT_PLANS_PROGRAM_NAME

pytestmark = pytest.mark.django_db()


def open_payment_plans(browser: HopeTestBrowser) -> None:
    browser.select_global_program(PAYMENT_PLANS_PROGRAM_NAME)
    browser.open_nav_section("Payment Module")
    browser.click('a[data-cy="nav-Payment Plans"]')
    browser.assert_exact_text("Payment Module", 'h5[data-cy="page-header-title"]')


def test_payment_plan_list_shows_payment_plan(
    login: HopeTestBrowser,
    accepted_payment_plan_without_payments: PaymentPlan,
) -> None:
    payment_plan = accepted_payment_plan_without_payments

    open_payment_plans(login)

    login.assert_exact_text("Status", 'div[data-cy="select-filter"] label')
    login.assert_element_visible('div[data-cy="filters-total-entitled-quantity-from"] input')
    login.assert_element_visible('div[data-cy="filters-total-entitled-quantity-to"] input')
    login.assert_element_visible('div[data-cy="date-picker-filter-From"]')
    login.assert_element_visible('div[data-cy="date-picker-filter-To"]')
    login.assert_exact_text("CLEAR", 'button[data-cy="button-filters-clear"]')
    login.assert_exact_text("APPLY", 'button[data-cy="button-filters-apply"]')
    login.assert_exact_text("Payment Plans", 'h6[data-cy="table-title"]')
    login.assert_exact_text(
        "Payment Plan ID\nStatus\nTarget Population\nNum. of Items Groups\nCurrency\nTotal Entitled Quantity\n"
        "Total Delivered Quantity\nTotal Undelivered Quantity\nDispersion Start Date\nDispersion End Date\n"
        "Export Batch\nLinked Payment Plans",
        "thead tr",
    )
    row = f'tr[data-cy="payment-plan-row-{payment_plan.unicef_id}"]'
    login.assert_exact_text(payment_plan.unicef_id, f"{row} td:nth-child(1)")
    login.assert_exact_text("ACCEPTED", f'{row} div[data-cy="status-container"]')
    login.assert_exact_text("Rows per page:\n5\n1–1 of 1", 'div[data-cy="table-pagination"]')


def test_payment_plan_details_shows_summary(
    login: HopeTestBrowser,
    accepted_payment_plan_without_payments: PaymentPlan,
) -> None:
    payment_plan = accepted_payment_plan_without_payments
    open_payment_plans(login)

    login.click_link(payment_plan.unicef_id)

    login.assert_exact_text(payment_plan.unicef_id, '[data-cy="pp-unicef-id"]')
    login.assert_exact_text("ACCEPTED", 'div[data-cy="status-container"]')
    login.assert_exact_text("EXPORT XLSX", 'button[data-cy="button-export-xlsx"]')
    login.assert_exact_text("CREATE", 'button[data-cy="button-create-exclusions"]')
    login.assert_exact_text("Supporting Documents", 'h6[data-cy="supporting-documents-title"]')
    login.assert_exact_text("No documents uploaded", 'div[data-cy="supporting-documents-empty"]')
    login.assert_element_present('div[data-cy="chart-container"]')
    assert_labels(
        login,
        {
            "Currency": "USD",
            "Dispersion Start Date": ui_date(payment_plan.dispersion_start_date),
            "Dispersion End Date": ui_date(payment_plan.dispersion_end_date),
            "Related Follow-Up Payment Plans": "-",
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

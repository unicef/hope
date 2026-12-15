import pytest

from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.models import PaymentList

from .conftest import PAYMENT_PLANS_PROGRAM_NAME, payment_list_url

pytestmark = pytest.mark.django_db()

PAGE_HEADER_TITLE = 'h5[data-cy="page-header-title"]'
TABLE_LABEL = 'span[data-cy="table-label"]'
PAYMENT_PLAN_LIST_FIRST_COLUMNS = ["Cycle", "Name", "Payment Plan ID", "Status"]
PAYEE_LIST_COLUMNS = [
    "Payment ID",
    "Items Group ID",
    "Items Group Size",
    "Administrative Level 2",
    "Collector",
    "FSP",
    "Entitlement",
    "Delivered Quantity",
    "Status",
    "FSP Auth Code",
    "Reconciliation",
]


def table_labels(browser: HopeTestBrowser) -> list[str]:
    return [label.text for label in browser.find_elements(TABLE_LABEL) if label.text]


def test_payment_plans_list_shows_payment_plan_of_payment_list(
    login: HopeTestBrowser,
    accepted_payment_list_without_payments: PaymentList,
) -> None:
    payment_plan = accepted_payment_list_without_payments.payment_plan

    login.select_global_program(PAYMENT_PLANS_PROGRAM_NAME)
    login.open_nav_section("Payment Module")
    login.click('a[data-cy="nav-Payment Plans"]')

    login.wait_for_text("Payment Plans", PAGE_HEADER_TITLE)
    login.assert_text("Payment Plans", 'h6[data-cy="table-title"]')
    login.wait_for_text(payment_plan.unicef_id, "table")
    assert table_labels(login)[:4] == PAYMENT_PLAN_LIST_FIRST_COLUMNS


def test_payment_list_details_shows_summary(
    login: HopeTestBrowser,
    accepted_payment_list_without_payments: PaymentList,
) -> None:
    payment_list = accepted_payment_list_without_payments

    login.open(payment_list_url(payment_list))

    login.wait_for_text(payment_list.unicef_id, PAGE_HEADER_TITLE)
    login.assert_text("ACCEPTED", 'div[data-cy="status-container"]')
    login.assert_text("EXPORT XLSX", 'button[data-cy="button-export-xlsx"]')
    login.assert_exact_text("USD", 'div[data-cy="label-Currency"]')
    login.assert_exact_text(ui_date(payment_list.dispersion_start_date), 'div[data-cy="label-Dispersion Start Date"]')
    login.assert_exact_text(ui_date(payment_list.dispersion_end_date), 'div[data-cy="label-Dispersion End Date"]')
    login.assert_exact_text("-", 'div[data-cy="label-Related Follow-Up Payment Lists"]')
    login.assert_text("CREATE", 'button[data-cy="button-create-exclusions"]')
    login.assert_exact_text("0", 'div[data-cy="label-Female Children"]')
    login.assert_exact_text("0", 'div[data-cy="label-Female Adults"]')
    login.assert_exact_text("0", 'div[data-cy="label-Male Children"]')
    login.assert_exact_text("0", 'div[data-cy="label-Male Adults"]')
    login.assert_element_present('div[data-cy="chart-container"]')
    login.assert_exact_text("0", 'div[data-cy="label-Total Number of Items Groups"]')
    login.assert_exact_text("0", 'div[data-cy="label-Targeted Items"]')
    login.assert_text("Payee List", 'h6[data-cy="table-title"]')
    login.assert_text("UPLOAD FILE", 'button[data-cy="button-import"]')
    assert table_labels(login) == PAYEE_LIST_COLUMNS

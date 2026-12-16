from datetime import date, timedelta

import pytest

from e2e.new_selenium.payment_verification.conftest import PROGRAM_NAME
from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.models import PaymentVerification

pytestmark = pytest.mark.django_db()


def open_verification_list(browser: HopeTestBrowser) -> None:
    browser.select_global_program(PROGRAM_NAME)
    browser.click('a[data-cy="nav-Payment Verification"]')
    browser.assert_exact_text("Payment Verification", 'h5[data-cy="page-header-title"]')


def test_verification_list_shows_payment_plan(
    login: HopeTestBrowser,
    manual_verification: PaymentVerification,
) -> None:
    payment_plan = manual_verification.payment.parent

    open_verification_list(login)

    login.assert_exact_text("List of Payment Plans", 'h6[data-cy="table-title"]')
    login.assert_exact_text(
        "Payment Plan ID\nVerification Status\nTotal Amount\nPayment Disbursement Dates\nProgramme Cycle Title\n"
        "Last Modified Date",
        "thead tr",
    )
    login.assert_exact_text(payment_plan.unicef_id, 'tr[data-cy="cash-plan-table-row"] td:nth-child(1)')
    login.assert_exact_text("PENDING", 'tr[data-cy="cash-plan-table-row"] div[data-cy="status-container"]')
    login.assert_exact_text(payment_plan.program_cycle.title, 'td[data-cy="cycle-title"]')
    login.assert_exact_text("Rows per page:\n5\n1–1 of 1", 'div[data-cy="table-pagination"]')


def test_verification_details_shows_payment_plan_and_verification_plan(
    login: HopeTestBrowser,
    manual_verification: PaymentVerification,
) -> None:
    verification_plan = manual_verification.payment_verification_plan
    payment_plan = verification_plan.payment_plan

    open_verification_list(login)
    login.click('tr[data-cy="cash-plan-table-row"]')

    login.assert_exact_text(f"Payment Plan {payment_plan.unicef_id}", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("CREATE VERIFICATION PLAN", 'button[data-cy="button-new-plan"]')
    login.assert_exact_text("Payment Plan Details", 'div[data-cy="div-payment-plan-details"] h6')
    login.assert_exact_text(
        "Reconciliation Summary", 'div[data-cy="grid-bank-reconciliation"] h6[data-cy="table-label"]'
    )
    login.assert_exact_text(
        "Verification Plans Summary", 'div[data-cy="grid-verification-plans-summary"] h6[data-cy="table-label"]'
    )
    login.assert_exact_text("PENDING", 'div[data-cy="verification-plans-summary-status"]')
    login.assert_exact_text(
        f"Verification Plan #{verification_plan.unicef_id}",
        f'h6[data-cy="verification-plan-{verification_plan.unicef_id}"]',
    )
    login.assert_exact_text("DELETE", 'button[data-cy="button-delete-plan"]')
    login.assert_exact_text("EDIT", 'button[data-cy="button-edit-plan"]')
    login.assert_exact_text("ACTIVATE", 'button[data-cy="button-activate-plan"]')
    login.assert_exact_text("PENDING", 'div[data-cy="verification-plan-status"]')
    assert_labels(
        login,
        {
            "PROGRAMME NAME": PROGRAM_NAME,
            "PAYMENT RECORDS": "1",
            "START DATE": ui_date(date.today() - timedelta(days=30)),
            "END DATE": ui_date(date.today() + timedelta(days=30)),
            "SUCCESSFUL": "100%",
            "ERRONEOUS": "0%",
            "Completion Date": "-",
            "Number of Verification Plans": "1",
            "SAMPLING": "Full list",
            "VERIFICATION CHANNEL": "MANUAL",
            "RESPONDED": "0",
            "RECEIVED WITH ISSUES": "0",
            "SAMPLE SIZE": "0",
            "RECEIVED": "0",
            "NOT RECEIVED": "0",
        },
    )

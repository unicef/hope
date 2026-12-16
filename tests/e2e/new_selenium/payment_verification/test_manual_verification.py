from collections.abc import Callable
from decimal import Decimal
from functools import partial

import pytest

from e2e.new_selenium.payment_verification.conftest import (
    DELIVERED_QUANTITY,
    activate_plan,
    verification_url,
)
from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.models import GrievanceTicket
from hope.models import PaymentVerification

pytestmark = pytest.mark.django_db()


def _js_click(browser: HopeTestBrowser, selector: str) -> None:
    # toolbar buttons sit under the sticky page header in headless Chrome
    browser.wait_for_element_visible(selector)
    browser.js_click(selector)


def open_payment(browser: HopeTestBrowser, verification: PaymentVerification) -> None:
    # The plan has one payment, so its row is the only one.
    browser.assert_exact_text(verification.payment.unicef_id, 'tr[role="checkbox"] td:nth-child(1)')
    browser.click('tr[role="checkbox"] td:nth-child(1) a')
    browser.assert_exact_text(f"Payment ID {verification.payment.unicef_id}", 'h5[data-cy="page-header-title"]')


def mark_received(browser: HopeTestBrowser, amount: Decimal) -> None:
    browser.type('input[data-cy="input-receivedAmount"]', str(amount))


def mark_not_received(browser: HopeTestBrowser) -> None:
    browser.click('[data-cy="choice-not-received"]')


def verify_payment(browser: HopeTestBrowser, fill_form: Callable[[HopeTestBrowser], None]) -> None:
    _js_click(browser, 'button[data-cy="button-ed-plan"]')
    fill_form(browser)
    browser.click('button[data-cy="button-submit"]')
    browser.assert_exact_text("Payment has been verified.", 'div[data-cy="snackbar"]')


def test_payment_details_shows_payment_and_verification(
    login: HopeTestBrowser,
    manual_verification: PaymentVerification,
) -> None:
    payment = manual_verification.payment
    activate_plan(login, payment.parent)

    open_payment(login, manual_verification)

    login.assert_exact_text("VERIFY", 'button[data-cy="button-ed-plan"]')
    login.assert_exact_text("DELIVERED FULLY", 'div[data-cy="payment-status"]')
    login.assert_exact_text("PENDING", 'div[data-cy="payment-verification-status"]')
    assert_labels(
        login,
        {
            "Items Group ID": payment.household.unicef_id,
            "TARGET POPULATION": payment.parent.name,
            "DISTRIBUTION MODALITY": "Cash",
            "AMOUNT RECEIVED": "-",
            "ENTITLEMENT QUANTITY": "21.36",
            "DELIVERED QUANTITY": "21.36",
            "CURRENCY": "PLN",
            "DELIVERY TYPE": "Cash",
            "FSP": payment.financial_service_provider.name,
        },
    )


@pytest.mark.parametrize(
    ("fill_form", "status", "received_amount"),
    [
        pytest.param(
            partial(mark_received, amount=DELIVERED_QUANTITY),
            "RECEIVED",
            DELIVERED_QUANTITY,
            id="received-full-amount",
        ),
        pytest.param(
            partial(mark_received, amount=Decimal(100)),
            "RECEIVED WITH ISSUES",
            Decimal(100),
            id="received-other-amount",
        ),
        pytest.param(mark_not_received, "NOT RECEIVED", Decimal(0), id="not-received"),
    ],
)
def test_manual_verification_sets_payment_status(
    login: HopeTestBrowser,
    manual_verification: PaymentVerification,
    fill_form: Callable[[HopeTestBrowser], None],
    status: str,
    received_amount: Decimal,
) -> None:
    payment_plan = manual_verification.payment.parent
    activate_plan(login, payment_plan)
    open_payment(login, manual_verification)

    verify_payment(login, fill_form)

    login.assert_exact_text("EDIT", 'button[data-cy="button-ed-plan"]')
    login.assert_exact_text(status, 'div[data-cy="payment-verification-status"]')
    login.click('div[data-cy="arrow_back"]')
    login.assert_exact_text(status, 'tr[role="checkbox"] div[data-cy="status-container"]')
    manual_verification.refresh_from_db()
    assert manual_verification.status == status.replace(" ", "_")
    assert manual_verification.received_amount == received_amount


def test_grievance_ticket_for_partially_received_payment_updates_verification(
    login: HopeTestBrowser,
    manual_verification: PaymentVerification,
) -> None:
    payment_plan = manual_verification.payment.parent
    activate_plan(login, payment_plan)
    open_payment(login, manual_verification)
    verify_payment(login, partial(mark_received, amount=DELIVERED_QUANTITY - 1))
    login.click('div[data-cy="arrow_back"]')
    login.assert_exact_text("RECEIVED WITH ISSUES", 'tr[role="checkbox"] div[data-cy="status-container"]')

    _js_click(login, 'button[data-cy="button-ed-plan"]')
    login.assert_exact_text("Finish Verification Plan", 'div[role="dialog"] h2')
    login.click('button[data-cy="button-submit"]')
    login.assert_exact_text("FINISHED", 'div[data-cy="verification-plan-status"]')

    login.open_nav_section("Grievance")
    login.click('a[data-cy="nav-Grievance Tickets"]')
    login.wait_for_element_clickable('button[data-cy="tab-SYSTEM-GENERATED"]').click()
    ticket = GrievanceTicket.objects.get(payment_verification_ticket_details__payment_verification=manual_verification)
    login.wait_for_text(ticket.unicef_id, 'tr[role="checkbox"]')
    assert len(login.find_elements('tr[role="checkbox"]')) == 1
    login.click('tr[role="checkbox"]')
    login.assert_exact_text(f"Ticket ID: {ticket.unicef_id}", 'h5[data-cy="page-header-title"]')

    _js_click(login, 'button[data-cy="button-assign"]')
    _js_click(login, 'button[data-cy="button-confirm-assign"]')
    _js_click(login, 'button[data-cy="button-set-to-in-progress"]')
    login.wait_for_element_clickable('[data-cy="grievance-verify"]').click()
    login.type('[data-cy="input-newReceivedAmount"]', str(DELIVERED_QUANTITY))
    login.click('button[data-cy="button-submit"]')
    login.assert_exact_text("Payment has been verified.", 'div[data-cy="snackbar"]')
    _js_click(login, 'button[data-cy="button-send-for-approval"]')
    login.wait_for_element_clickable('[data-cy="grievance-approve"]').click()
    login.wait_for_element_clickable('button[data-cy="button-confirm"]').click()
    login.assert_exact_text("Changes Approved", 'div[data-cy="snackbar"]')
    _js_click(login, 'button[data-cy="button-close-ticket"]')
    _js_click(login, 'button[data-cy="button-confirm"]')
    # Closing the ticket is what sets the verification to RECEIVED.
    login.assert_exact_text("Closed", 'div[data-cy="label-Status"]', timeout=60)

    login.open(verification_url(payment_plan))
    login.assert_exact_text("RECEIVED", 'tr[role="checkbox"] div[data-cy="status-container"]')
    manual_verification.refresh_from_db()
    assert manual_verification.status == PaymentVerification.STATUS_RECEIVED
    assert manual_verification.received_amount == DELIVERED_QUANTITY

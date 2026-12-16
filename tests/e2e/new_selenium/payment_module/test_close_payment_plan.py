import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.models import PaymentPlan

from .conftest import payment_plan_url

pytestmark = pytest.mark.django_db()


def test_close_payment_plan_flow(
    login: HopeTestBrowser,
    finished_payment_plan: PaymentPlan,
) -> None:
    login.open(payment_plan_url(finished_payment_plan))
    login.assert_exact_text("FINISHED", 'div[data-cy="status-container"]')

    login.wait_for_element_clickable('button[data-cy="button-set-ready-for-closure"]').click()
    login.assert_exact_text("READY FOR CLOSURE", 'div[data-cy="status-container"]')

    login.wait_for_element_clickable('button[data-cy="button-close"]').click()
    login.wait_for_element_visible('button[data-cy="button-close-payment-plan"]')

    # No payment verification was carried out, so a justification comment is mandatory.
    login.type('textarea[data-cy="input-comment"]', "Closed without verification for e2e test.")
    login.click('button[data-cy="button-close-payment-plan"]')

    login.assert_exact_text("CLOSED", 'div[data-cy="status-container"]')
    finished_payment_plan.refresh_from_db()
    assert finished_payment_plan.status == PaymentPlan.Status.CLOSED


def test_send_back_to_finished(
    login: HopeTestBrowser,
    finished_payment_plan: PaymentPlan,
) -> None:
    login.open(payment_plan_url(finished_payment_plan))
    login.assert_exact_text("FINISHED", 'div[data-cy="status-container"]')

    login.wait_for_element_clickable('button[data-cy="button-set-ready-for-closure"]').click()
    login.assert_exact_text("READY FOR CLOSURE", 'div[data-cy="status-container"]')

    login.wait_for_element_clickable('button[data-cy="button-send-back"]').click()
    login.assert_exact_text("FINISHED", 'div[data-cy="status-container"]')
    login.wait_for_element_visible('button[data-cy="button-set-ready-for-closure"]')


def test_close_requires_comment_when_no_verification(
    login: HopeTestBrowser,
    ready_for_closure_payment_plan: PaymentPlan,
) -> None:
    login.open(payment_plan_url(ready_for_closure_payment_plan))
    login.wait_for_element_clickable('button[data-cy="button-close"]').click()
    login.assert_element_present('button[data-cy="button-close-payment-plan"]:disabled')

    login.type('textarea[name="comment"]', "Verified manually")

    login.assert_element_present('button[data-cy="button-close-payment-plan"]:enabled')


def test_finance_closure_card_shows_closed_by(
    login: HopeTestBrowser,
    closed_payment_plan: PaymentPlan,
) -> None:
    login.open(payment_plan_url(closed_payment_plan))
    login.assert_exact_text("CLOSED", 'div[data-cy="status-container"]')
    login.assert_exact_text("Test Selenium", 'span[data-cy="finance-closure-closed-by"]')

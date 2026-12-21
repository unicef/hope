import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.models import PaymentList, PaymentPlan

pytestmark = pytest.mark.django_db()


def group_url(group: PaymentPlan) -> str:
    program = group.cycle.program
    return f"/{program.business_area.slug}/programs/{program.code}/payment-module/payment-plans/{group.id}"


def test_close_payment_plan_group_flow(login: HopeTestBrowser, finished_group: PaymentPlan) -> None:
    login.open(group_url(finished_group))
    login.assert_exact_text("FINISHED", 'div[data-cy="group-status"]')

    login.wait_for_element_clickable('button[data-cy="button-set-ready-for-closure"]').click()
    login.assert_exact_text("READY FOR CLOSURE", 'div[data-cy="group-status"]')

    login.wait_for_element_clickable('button[data-cy="button-close"]').click()
    login.assert_element_present('button[data-cy="button-close-payment-plan"]:disabled')

    # No payment verification was carried out, so a justification comment is mandatory.
    login.type('textarea[name="comment"]', "Closed without verification for e2e test.")
    login.click('button[data-cy="button-close-payment-plan"]')

    login.assert_exact_text("CLOSED", 'div[data-cy="group-status"]')
    assert finished_group.payment_lists.get().status == PaymentList.Status.CLOSED


def test_send_group_back_to_finished(login: HopeTestBrowser, finished_group: PaymentPlan) -> None:
    login.open(group_url(finished_group))
    login.assert_exact_text("FINISHED", 'div[data-cy="group-status"]')

    login.wait_for_element_clickable('button[data-cy="button-set-ready-for-closure"]').click()
    login.assert_exact_text("READY FOR CLOSURE", 'div[data-cy="group-status"]')

    login.wait_for_element_clickable('button[data-cy="button-send-back"]').click()
    login.assert_exact_text("FINISHED", 'div[data-cy="group-status"]')
    login.wait_for_element_visible('button[data-cy="button-set-ready-for-closure"]')


def test_abort_and_reactivate_group(login: HopeTestBrowser, locked_payment_plan: PaymentPlan) -> None:
    login.open(group_url(locked_payment_plan))

    login.wait_for_element_clickable('button[data-cy="button-abort"]').click()
    login.type('textarea[name="comment"]', "Wrong cycle")
    login.click('button[data-cy="button-submit-abort"]')
    login.assert_exact_text("ABORTED", 'div[data-cy="group-status"]')

    login.wait_for_element_clickable('button[data-cy="button-reactivate-payment-plan"]').click()
    login.assert_exact_text("OPEN", 'div[data-cy="group-status"]')


def test_finance_closure_card_shows_closed_by(login: HopeTestBrowser, closed_group: PaymentPlan) -> None:
    login.open(group_url(closed_group))
    login.assert_exact_text("CLOSED", 'div[data-cy="group-status"]')
    login.assert_exact_text("Test Selenium", 'span[data-cy="finance-closure-closed-by"]')

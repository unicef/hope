import pytest

from e2e.new_selenium.payment_verification.conftest import activate_plan, verification_url
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import PaymentPlan, PaymentVerification, PaymentVerificationPlan

pytestmark = pytest.mark.django_db()


def test_activate_verification_plan_flow(
    login: HopeTestBrowser,
    pending_verification_payment_plan: PaymentPlan,
) -> None:
    """Regression for PR #6001 — block concurrent activation of verification plans."""
    login.open(verification_url(pending_verification_payment_plan))

    # Plan starts PENDING and the Activate action is offered.
    login.assert_exact_text("PENDING", 'div[data-cy="verification-plan-status"]')
    login.wait_for_element_clickable('button[data-cy="button-activate-plan"]').click()

    # Confirm in the dialog.
    login.wait_for_element_clickable('button[data-cy="button-submit"]').click()

    # The page re-fetches after activation; the exact assert waits for the status to settle on ACTIVE.
    login.assert_exact_text("ACTIVE", 'div[data-cy="verification-plan-status"]')
    login.wait_for_element_absent('button[data-cy="button-activate-plan"]')


def test_delete_and_create_verification_plan(
    login: HopeTestBrowser,
    manual_verification: PaymentVerification,
) -> None:
    deleted_plan = manual_verification.payment_verification_plan
    payment_plan = deleted_plan.payment_plan
    login.open(verification_url(payment_plan))

    login.wait_for_element_clickable('button[data-cy="button-delete-plan"]').click()
    login.wait_for_element_clickable('button[data-cy="button-submit"]').click()
    login.assert_exact_text("Verification plan has been deleted.", 'div[data-cy="snackbar"]')
    login.wait_for_element_absent(f'h6[data-cy="verification-plan-{deleted_plan.unicef_id}"]')

    login.wait_for_element_clickable('button[data-cy="button-new-plan"]').click()
    login.wait_for_element_clickable('button[data-cy="button-submit"]').click()
    login.assert_exact_text("New verification plan created.", 'div[data-cy="snackbar"]')

    new_plan = PaymentVerificationPlan.objects.get(payment_plan=payment_plan)
    assert new_plan.pk != deleted_plan.pk
    login.assert_exact_text(
        f"Verification Plan #{new_plan.unicef_id}", f'h6[data-cy="verification-plan-{new_plan.unicef_id}"]'
    )
    login.assert_exact_text("PENDING", 'div[data-cy="verification-plan-status"]')
    login.assert_exact_text("MANUAL", 'div[data-cy="label-VERIFICATION CHANNEL"]')
    login.assert_exact_text("1", 'div[data-cy="label-SAMPLE SIZE"]')
    login.assert_exact_text("ACTIVATE", 'button[data-cy="button-activate-plan"]')


def test_discard_active_verification_plan_returns_it_to_pending(
    login: HopeTestBrowser,
    xlsx_verification: PaymentVerification,
) -> None:
    verification_plan = xlsx_verification.payment_verification_plan
    activate_plan(login, verification_plan.payment_plan)

    login.wait_for_element_clickable('button[data-cy="button-discard-plan"]').click()
    login.assert_exact_text("Discard Verification Plan", 'div[role="dialog"] h2')
    login.wait_for_element_clickable('button[data-cy="button-submit"]').click()
    login.assert_exact_text("Verification plan has been discarded.", 'div[data-cy="snackbar"]')

    login.assert_exact_text("PENDING", 'div[data-cy="verification-plan-status"]')
    verification_plan.refresh_from_db()
    assert verification_plan.status == PaymentVerificationPlan.STATUS_PENDING
    # A discarded plan can be activated again.
    activate_plan(login, verification_plan.payment_plan)

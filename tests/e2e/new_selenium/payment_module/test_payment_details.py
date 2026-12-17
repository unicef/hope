import datetime as dt
from decimal import Decimal

from django.utils import timezone
import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, Payment, PaymentPlan, User

from .conftest import PM_VIEW_PERMISSIONS, _lifecycle_payment_plan, payment_plan_url

pytestmark = pytest.mark.django_db()


def program_url(payment_plan: PaymentPlan) -> str:
    return f"/{payment_plan.business_area.slug}/programs/{payment_plan.program.code}"


def open_payment_as(browser: HopeTestBrowser, payment: Payment, status: str) -> None:
    browser.login(username="noperm_user")
    browser.open(f"{program_url(payment.parent)}/payment-module/payments/{payment.id}")
    browser.assert_exact_text(status, 'div[data-cy="label-STATUS"]')


def first_payment(payment_plan: PaymentPlan) -> Payment:
    return payment_plan.payment_items.order_by("unicef_id").first()


def _delivered_payment_plan(business_area: BusinessArea, status: str, force_failed_count: int = 0) -> PaymentPlan:
    """Released plan with 3 fully delivered payments, the first `force_failed_count` of them marked failed."""
    payment_plan = _lifecycle_payment_plan(business_area, status)
    for index, payment in enumerate(payment_plan.payment_items.order_by("unicef_id")):
        failed = index < force_failed_count
        payment.status = Payment.STATUS_FORCE_FAILED if failed else Payment.STATUS_DISTRIBUTION_SUCCESS
        payment.delivered_quantity = Decimal(0) if failed else payment.entitlement_quantity
        payment.delivered_quantity_usd = Decimal(0) if failed else payment.entitlement_quantity_usd
        payment.delivery_date = None if failed else timezone.now()
        payment.save()
        payment.household.total_cash_received = payment.delivered_quantity
        payment.household.total_cash_received_usd = payment.delivered_quantity_usd
        payment.household.save(update_fields=["total_cash_received", "total_cash_received_usd"])
    payment_plan.update_money_fields()
    return payment_plan


@pytest.fixture
def delivered_payment_plan(business_area: BusinessArea) -> PaymentPlan:
    return _delivered_payment_plan(business_area, PaymentPlan.Status.ACCEPTED)


@pytest.fixture
def finished_delivered_payment_plan(business_area: BusinessArea) -> PaymentPlan:
    return _delivered_payment_plan(business_area, PaymentPlan.Status.FINISHED)


@pytest.fixture
def payment_plan_with_force_failed_payment(business_area: BusinessArea) -> PaymentPlan:
    return _delivered_payment_plan(business_area, PaymentPlan.Status.ACCEPTED, force_failed_count=1)


def test_mark_payment_as_failed(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    delivered_payment_plan: PaymentPlan,
) -> None:
    payment = first_payment(delivered_payment_plan)
    with grant_permission(
        user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_MARK_PAYMENT_AS_FAILED
    ):
        open_payment_as(browser, payment, "DELIVERED FULLY")
        browser.wait_for_element_clickable('button[data-cy="button-mark-as-failed"]').click()
        browser.wait_for_element_clickable('button[data-cy="button-mark-as-failed-submit"]').click()
        browser.assert_exact_text("Payment has been marked as failed successfully.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("FORCE FAILED", 'div[data-cy="label-STATUS"]')
        browser.wait_for_element_clickable('button[data-cy="button-revert-mark-as-failed"]')
        browser.assert_element_absent('button[data-cy="button-mark-as-failed"]')

    payment.refresh_from_db()
    assert payment.status == Payment.STATUS_FORCE_FAILED
    assert payment.delivered_quantity == 0
    assert payment.delivery_date is None
    payment.household.refresh_from_db()
    assert payment.household.total_cash_received == 0


def test_revert_mark_as_failed(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_with_force_failed_payment: PaymentPlan,
) -> None:
    payment = first_payment(payment_plan_with_force_failed_payment)
    with grant_permission(
        user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_MARK_PAYMENT_AS_FAILED
    ):
        open_payment_as(browser, payment, "FORCE FAILED")
        browser.wait_for_element_clickable('button[data-cy="button-revert-mark-as-failed"]').click()
        browser.set_value('input[data-cy="input-deliveredQuantity"]', "4")
        browser.fill_date('input[name="deliveryDate"]', "2026-01-15")
        browser.wait_for_element_clickable('button[data-cy="button-revert-mark-as-failed-submit"]').click()
        browser.assert_exact_text("Force failed has been reverted.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("DELIVERED PARTIALLY", 'div[data-cy="label-STATUS"]')
        browser.assert_exact_text("4", 'div[data-cy="label-DELIVERED QUANTITY"]')
        browser.wait_for_element_clickable('button[data-cy="button-mark-as-failed"]')

    payment.refresh_from_db()
    assert payment.status == Payment.STATUS_DISTRIBUTION_PARTIAL
    assert payment.delivered_quantity == Decimal("4.00")
    assert payment.delivery_date.date().isoformat() == "2026-01-15"
    payment.household.refresh_from_db()
    assert payment.household.total_cash_received == Decimal("4.00")


def test_create_follow_up_from_force_failed_payment(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_with_force_failed_payment: PaymentPlan,
) -> None:
    source = payment_plan_with_force_failed_payment
    failed_payment = first_payment(source)
    start_date = dt.date.today() + dt.timedelta(days=10)
    end_date = start_date + dt.timedelta(days=20)
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_CREATE):
        browser.login(username="noperm_user")
        browser.open(payment_plan_url(source))
        browser.assert_exact_text(source.unicef_id, '[data-cy="pp-unicef-id"]')
        browser.wait_for_element_clickable('button[data-cy="button-create-followup"]').click()
        browser.fill_date('input[name="dispersionStartDate"]', start_date.isoformat())
        browser.wait_for_element_clickable('input[name="dispersionEndDate"]')
        browser.fill_date('input[name="dispersionEndDate"]', end_date.isoformat())
        browser.wait_for_element_clickable('button[data-cy="button-submit"]').click()
        browser.assert_exact_text("Payment Plan Created", 'div[data-cy="snackbar"]')

        follow_up = PaymentPlan.objects.get(source_payment_plan=source, plan_type=PaymentPlan.PlanType.FOLLOW_UP)
        browser.assert_exact_text(follow_up.unicef_id, '[data-cy="pp-unicef-id"]')
        assert f"followup-payment-plans/{follow_up.id}" in browser.get_current_url()

    assert list(follow_up.payment_items.values_list("household_id", "is_follow_up", "entitlement_quantity")) == [
        (failed_payment.household_id, True, failed_payment.entitlement_quantity)
    ]


DELIVERED_PLAN_FIXTURES = pytest.mark.parametrize(
    "payment_plan_fixture",
    [
        pytest.param("delivered_payment_plan", id="accepted"),
        pytest.param("finished_delivered_payment_plan", id="finished"),
    ],
)


@DELIVERED_PLAN_FIXTURES
def test_mark_as_failed_shown_with_permission(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_fixture: str,
) -> None:
    payment = first_payment(request.getfixturevalue(payment_plan_fixture))
    with grant_permission(
        user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_MARK_PAYMENT_AS_FAILED
    ):
        open_payment_as(browser, payment, "DELIVERED FULLY")
        browser.wait_for_element_clickable('button[data-cy="button-mark-as-failed"]')


@DELIVERED_PLAN_FIXTURES
def test_mark_as_failed_hidden_without_permission(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_fixture: str,
) -> None:
    payment = first_payment(request.getfixturevalue(payment_plan_fixture))
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS):
        open_payment_as(browser, payment, "DELIVERED FULLY")
        browser.assert_element_absent('button[data-cy="button-mark-as-failed"]')


def test_create_follow_up_needs_pm_create(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_with_force_failed_payment: PaymentPlan,
) -> None:
    source = payment_plan_with_force_failed_payment
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS):
        browser.login(username="noperm_user")
        browser.open(payment_plan_url(source))
        browser.assert_exact_text(source.unicef_id, '[data-cy="pp-unicef-id"]')
        assert not browser.wait_for_element_visible('button[data-cy="button-create-followup"]').is_enabled()

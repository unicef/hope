import datetime as dt
from decimal import Decimal
from unittest import mock

import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.factories import CurrencyFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.apps.payment.celery_tasks import payment_plan_refresh_payees_async_task
from hope.models import Approval, BusinessArea, Currency, PaymentPlan, PaymentPlanSplit, User

from .conftest import PM_VIEW_PERMISSIONS, _lifecycle_payment_plan, payment_plan_url

pytestmark = pytest.mark.django_db()

REJECT_COMMENT = "Wrong entitlements, please recheck"
ABORT_COMMENT = "Funds are no longer available"


def open_payment_plan_as(
    browser: HopeTestBrowser,
    payment_plan: PaymentPlan,
    status: str,
) -> None:
    browser.login(username="noperm_user")
    browser.open(payment_plan_url(payment_plan))
    browser.assert_exact_text(status, 'div[data-cy="status-container"]')


@pytest.fixture
def pln_currency() -> Currency:
    return CurrencyFactory(code="PLN", name="Polish Zloty")


@pytest.fixture
def aborted_payment_plan(business_area: BusinessArea) -> PaymentPlan:
    payment_plan = _lifecycle_payment_plan(business_area, PaymentPlan.Status.ABORTED)
    payment_plan.abort_comment = "Aborted before the e2e run"
    payment_plan.save(update_fields=["abort_comment"])
    return payment_plan


@pytest.mark.parametrize(
    ("payment_plan_fixture", "status", "permission"),
    [
        pytest.param(
            "in_approval_payment_plan", "IN APPROVAL", Permissions.PM_ACCEPTANCE_PROCESS_APPROVE, id="approval"
        ),
        pytest.param(
            "in_authorization_payment_plan",
            "IN AUTHORIZATION",
            Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE,
            id="authorization",
        ),
    ],
)
def test_reject_payment_plan(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_fixture: str,
    status: str,
    permission: Permissions,
) -> None:
    payment_plan = request.getfixturevalue(payment_plan_fixture)
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, permission):
        open_payment_plan_as(browser, payment_plan, status)
        browser.wait_for_element_clickable('button[data-cy="button-reject"]').click()
        browser.set_value('textarea[data-cy="input-comment"]', REJECT_COMMENT)
        browser.wait_for_element_clickable('button[data-cy="button-reject-submit"]').click()
        browser.assert_exact_text("Payment Plan has been rejected.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("LOCKED FSP", 'div[data-cy="status-container"]')

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.LOCKED_FSP
    approvals = Approval.objects.filter(approval_process__payment_plan=payment_plan)
    assert list(approvals.values_list("type", "comment", "created_by")) == [
        (Approval.REJECT, REJECT_COMMENT, user_with_no_permissions.pk)
    ]


def test_abort_payment_plan(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    locked_fsp_payment_plan: PaymentPlan,
) -> None:
    payment_plan = locked_fsp_payment_plan
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_ABORT):
        open_payment_plan_as(browser, payment_plan, "LOCKED FSP")
        browser.wait_for_element_clickable('button[data-cy="button-abort"]').click()
        browser.set_value('textarea[data-cy="input-comment"]', ABORT_COMMENT)
        browser.wait_for_element_clickable('button[data-cy="button-submit-abort"]').click()
        browser.assert_exact_text("Payment Plan has been aborted.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("ABORTED", 'div[data-cy="status-container"]')

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.ABORTED
    assert payment_plan.abort_comment == ABORT_COMMENT


def test_abort_and_reactivate_payment_plan(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    locked_fsp_payment_plan: PaymentPlan,
) -> None:
    payment_plan = locked_fsp_payment_plan
    payment_ids = set(payment_plan.payment_items.values_list("id", flat=True))
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PM_VIEW_PERMISSIONS,
        Permissions.PM_ABORT,
        Permissions.PM_REACTIVATE_ABORT,
    ):
        open_payment_plan_as(browser, payment_plan, "LOCKED FSP")
        browser.wait_for_element_clickable('button[data-cy="button-abort"]').click()
        browser.set_value('textarea[data-cy="input-comment"]', ABORT_COMMENT)
        browser.wait_for_element_clickable('button[data-cy="button-submit-abort"]').click()
        browser.assert_exact_text("Payment Plan has been aborted.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("ABORTED", 'div[data-cy="status-container"]')
        # Celery runs eagerly here, so the rebuild is held back to keep the plan in the rebuilding state.
        with mock.patch("hope.apps.payment.services.payment_plan_services.payment_plan_refresh_payees_async_task"):
            browser.wait_for_element_clickable('button[data-cy="button-reactivate-payment-plan"]').click()
            browser.assert_exact_text(
                "Payment Plan rebuild has started. It will be reactivated when the rebuild finishes.",
                'div[data-cy="snackbar"]',
            )
            browser.assert_exact_text("REBUILDING", 'div[data-cy="background-action-status"]')
            browser.wait_for_element_present('button[data-cy="button-reactivate-payment-plan"]:disabled')
        payment_plan.refresh_from_db()
        assert payment_plan.status == PaymentPlan.Status.ABORTED
        assert payment_plan.background_action_status == PaymentPlan.BackgroundActionStatus.REBUILDING
        payment_plan_refresh_payees_async_task(payment_plan)
        browser.assert_exact_text("OPEN", 'div[data-cy="status-container"]')

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.OPEN
    assert payment_plan.background_action_status is None
    assert payment_plan.build_status == PaymentPlan.BuildStatus.BUILD_STATUS_OK
    assert payment_plan.total_entitled_quantity == Decimal("0.00")
    assert set(payment_plan.payment_items.values_list("id", flat=True)) == payment_ids
    assert len(payment_ids) == 3
    assert not payment_plan.payment_items.filter(entitlement_quantity__isnull=False).exists()


def test_split_payment_plan_by_records(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    accepted_payment_plan: PaymentPlan,
) -> None:
    payment_plan = accepted_payment_plan
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_SPLIT):
        open_payment_plan_as(browser, payment_plan, "ACCEPTED")
        browser.wait_for_element_clickable('button[data-cy="button-split-payment-plan"]').click()
        browser.wait_for_element_clickable('div[data-cy="select-splitType"]').click()
        browser.select_listbox_element("By Records")
        browser.set_value('input[data-cy="input-paymentsNo"]', "10")
        browser.wait_for_element_clickable('button[data-cy="button-split"]').click()
        browser.assert_exact_text("Split was successful!", 'div[data-cy="snackbar"]')

    splits = payment_plan.splits.order_by("order")
    assert [split.split_payment_items.count() for split in splits] == [10, 10, 5]
    assert {split.split_type for split in splits} == {PaymentPlanSplit.SplitType.BY_RECORDS}
    assert not payment_plan.eligible_payments.filter(parent_split__isnull=True).exists()


def test_split_payment_plan_by_collector(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    accepted_shared_collectors_payment_plan: PaymentPlan,
) -> None:
    payment_plan = accepted_shared_collectors_payment_plan
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_SPLIT):
        open_payment_plan_as(browser, payment_plan, "ACCEPTED")
        browser.wait_for_element_clickable('button[data-cy="button-split-payment-plan"]').click()
        browser.wait_for_element_clickable('div[data-cy="select-splitType"]').click()
        browser.select_listbox_element("By Collector")
        browser.wait_for_element_clickable('button[data-cy="button-split"]').click()
        browser.assert_exact_text("Split was successful!", 'div[data-cy="snackbar"]')

    splits = [
        (
            split.split_type,
            split.split_payment_items.values("collector").distinct().count(),
            split.split_payment_items.count(),
        )
        for split in payment_plan.splits.all()
    ]
    assert splits == [(PaymentPlanSplit.SplitType.BY_COLLECTOR, 1, 4)] * 3


def test_edit_payment_plan(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    open_payment_plan: PaymentPlan,
    pln_currency: Currency,
) -> None:
    payment_plan = open_payment_plan
    start_date = dt.date.today() + dt.timedelta(days=10)
    end_date = start_date + dt.timedelta(days=20)
    # No target population or cycle list permission: the edit page must not need them.
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_CREATE):
        open_payment_plan_as(browser, payment_plan, "OPEN")
        browser.wait_for_element_clickable('a[data-cy="button-edit-payment-plan"]').click()
        browser.assert_exact_text(payment_plan.name, '[data-cy="select-paymentPlanId"]')
        browser.assert_exact_text(payment_plan.program_cycle.title, '[data-cy="select-programCycle"]')
        browser.fill_date('input[name="dispersionStartDate"]', start_date.isoformat())
        browser.fill_date('input[name="dispersionEndDate"]', end_date.isoformat())
        browser.set_value('div[data-cy="input-currency"] input', "Polish")
        browser.select_listbox_element("Polish złoty")
        browser.wait_for_element_clickable('button[data-cy="button-save"]').click()
        browser.assert_exact_text("Payment Plan Edited", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("OPEN", 'div[data-cy="status-container"]')

    payment_plan.refresh_from_db()
    assert payment_plan.dispersion_start_date == start_date
    assert payment_plan.dispersion_end_date == end_date
    assert payment_plan.currency.code == "PLN"


def test_delete_payment_plan(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    open_payment_plan: PaymentPlan,
) -> None:
    payment_plan = open_payment_plan
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, Permissions.PM_CREATE):
        open_payment_plan_as(browser, payment_plan, "OPEN")
        browser.wait_for_element_clickable('button[data-cy="button-delete-pp"]').click()
        browser.wait_for_element_clickable('button[data-cy="button-submit"]').click()
        browser.assert_exact_text("Payment Plan Deleted", 'div[data-cy="snackbar"]')
        browser.assert_exact_text(
            "No results\nTry adjusting your search or your filters to find what you are looking for.",
            'tr[data-cy="table-row"]',
        )

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.DRAFT
    assert payment_plan.payment_items.count() == 3


@pytest.mark.parametrize(
    ("payment_plan_fixture", "status", "permission", "button"),
    [
        pytest.param(
            "in_approval_payment_plan",
            "IN APPROVAL",
            Permissions.PM_ACCEPTANCE_PROCESS_APPROVE,
            'button[data-cy="button-reject"]',
            id="reject-at-approval",
        ),
        pytest.param(
            "in_authorization_payment_plan",
            "IN AUTHORIZATION",
            Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE,
            'button[data-cy="button-reject"]',
            id="reject-at-authorization",
        ),
        pytest.param(
            "locked_fsp_payment_plan", "LOCKED FSP", Permissions.PM_ABORT, 'button[data-cy="button-abort"]', id="abort"
        ),
        pytest.param(
            "aborted_payment_plan",
            "ABORTED",
            Permissions.PM_REACTIVATE_ABORT,
            'button[data-cy="button-reactivate-payment-plan"]',
            id="reactivate",
        ),
        pytest.param(
            "accepted_payment_plan",
            "ACCEPTED",
            Permissions.PM_SPLIT,
            'button[data-cy="button-split-payment-plan"]:enabled',
            id="split",
        ),
        pytest.param(
            "open_payment_plan", "OPEN", Permissions.PM_CREATE, 'a[data-cy="button-edit-payment-plan"]', id="edit"
        ),
        pytest.param(
            "open_payment_plan", "OPEN", Permissions.PM_CREATE, 'button[data-cy="button-delete-pp"]', id="delete"
        ),
    ],
)
def test_lifecycle_action_shown_with_permission(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_fixture: str,
    status: str,
    permission: Permissions,
    button: str,
) -> None:
    payment_plan = request.getfixturevalue(payment_plan_fixture)
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, permission):
        open_payment_plan_as(browser, payment_plan, status)
        browser.wait_for_element_present(button)


@pytest.mark.parametrize(
    ("payment_plan_fixture", "status", "button"),
    [
        pytest.param(
            "in_approval_payment_plan", "IN APPROVAL", 'button[data-cy="button-reject"]', id="reject-at-approval"
        ),
        pytest.param(
            "in_authorization_payment_plan",
            "IN AUTHORIZATION",
            'button[data-cy="button-reject"]',
            id="reject-at-authorization",
        ),
        pytest.param("locked_fsp_payment_plan", "LOCKED FSP", 'button[data-cy="button-abort"]', id="abort"),
        pytest.param(
            "aborted_payment_plan", "ABORTED", 'button[data-cy="button-reactivate-payment-plan"]', id="reactivate"
        ),
        pytest.param("open_payment_plan", "OPEN", 'a[data-cy="button-edit-payment-plan"]', id="edit"),
        pytest.param("open_payment_plan", "OPEN", 'button[data-cy="button-delete-pp"]', id="delete"),
    ],
)
def test_lifecycle_action_hidden_without_permission(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_fixture: str,
    status: str,
    button: str,
) -> None:
    payment_plan = request.getfixturevalue(payment_plan_fixture)
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS):
        open_payment_plan_as(browser, payment_plan, status)
        browser.assert_element_absent(button)


def test_split_disabled_without_permission(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    accepted_payment_plan: PaymentPlan,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS):
        open_payment_plan_as(browser, accepted_payment_plan, "ACCEPTED")
        browser.wait_for_element_present('button[data-cy="button-split-payment-plan"]:disabled')

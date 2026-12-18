import datetime as dt

import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.factories import CurrencyFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import Approval, BusinessArea, Currency, PaymentList, PaymentListSplit, PaymentPlan, User

pytestmark = pytest.mark.django_db()

PAYMENT_PLAN_VIEW_PERMISSIONS = (
    Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    Permissions.PM_VIEW_LIST,
    Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
)
REJECT_COMMENT = "Wrong entitlements, please recheck"
ABORT_COMMENT = "Funds are no longer available"


def open_payment_plan_as(browser: HopeTestBrowser, payment_plan: PaymentPlan, status: str) -> None:
    program = payment_plan.cycle.program
    browser.login(username="noperm_user")
    browser.open(
        f"/{program.business_area.slug}/programs/{program.code}/payment-module/payment-plans/{payment_plan.id}"
    )
    browser.assert_exact_text(status, 'div[data-cy="group-status"]')


@pytest.fixture
def pln_currency() -> Currency:
    return CurrencyFactory(code="PLN", name="Polish Zloty")


@pytest.mark.parametrize(
    ("payment_plan_fixture", "status", "permission"),
    [
        pytest.param("in_approval_group", "IN APPROVAL", Permissions.PM_ACCEPTANCE_PROCESS_APPROVE, id="approval"),
        pytest.param(
            "in_authorization_group",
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
    group = request.getfixturevalue(payment_plan_fixture)
    with grant_permission(user_with_no_permissions, business_area, *PAYMENT_PLAN_VIEW_PERMISSIONS, permission):
        open_payment_plan_as(browser, group, status)
        browser.wait_for_element_clickable('button[data-cy="button-reject"]').click()
        browser.set_value('textarea[data-cy="input-comment"]', REJECT_COMMENT)
        browser.wait_for_element_clickable('[role="dialog"] button[data-cy="button-submit"]').click()
        browser.assert_exact_text("Payment Plan has been rejected.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("LOCKED", 'div[data-cy="group-status"]')

    group.refresh_from_db()
    assert group.status == PaymentPlan.Status.LOCKED
    assert group.payment_lists.get().status == PaymentList.Status.LOCKED_FSP
    approvals = Approval.objects.filter(approval_process__payment_plan=group)
    assert list(approvals.values_list("type", "comment", "created_by")) == [
        (Approval.REJECT, REJECT_COMMENT, user_with_no_permissions.pk)
    ]


def test_abort_payment_plan(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    locked_lifecycle_group: PaymentPlan,
) -> None:
    group = locked_lifecycle_group
    with grant_permission(
        user_with_no_permissions, business_area, *PAYMENT_PLAN_VIEW_PERMISSIONS, Permissions.PM_ABORT
    ):
        open_payment_plan_as(browser, group, "LOCKED")
        browser.wait_for_element_clickable('button[data-cy="button-abort"]').click()
        browser.set_value('textarea[data-cy="input-comment"]', ABORT_COMMENT)
        browser.wait_for_element_clickable('button[data-cy="button-submit-abort"]').click()
        browser.assert_exact_text("Payment Plan has been aborted.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("ABORTED", 'div[data-cy="group-status"]')

    group.refresh_from_db()
    payment_list = group.payment_lists.get()
    assert group.status == PaymentPlan.Status.ABORTED
    assert group.abort_comment == ABORT_COMMENT
    assert payment_list.status == PaymentList.Status.ABORTED
    assert payment_list.abort_comment == ABORT_COMMENT


def test_reactivate_aborted_payment_plan(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    aborted_targeted_group: PaymentPlan,
) -> None:
    group = aborted_targeted_group
    payment_list = group.payment_lists.get()
    payment_ids = set(payment_list.payment_items.values_list("id", flat=True))
    with grant_permission(
        user_with_no_permissions, business_area, *PAYMENT_PLAN_VIEW_PERMISSIONS, Permissions.PM_REACTIVATE_ABORT
    ):
        open_payment_plan_as(browser, group, "ABORTED")
        browser.wait_for_element_clickable('button[data-cy="button-reactivate-payment-plan"]').click()
        browser.assert_exact_text("Payment Plan has been reactivated.", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("OPEN", 'div[data-cy="group-status"]')

    group.refresh_from_db()
    payment_list.refresh_from_db()
    assert group.status == PaymentPlan.Status.OPEN
    assert payment_list.status == PaymentList.Status.OPEN
    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_OK
    assert payment_list.background_action_status is None
    assert set(payment_list.payment_items.values_list("id", flat=True)) == payment_ids
    assert len(payment_ids) == 3
    assert not payment_list.payment_items.filter(entitlement_quantity__isnull=False).exists()


def test_split_payment_plan_by_records(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    accepted_lifecycle_group: PaymentPlan,
) -> None:
    group = accepted_lifecycle_group
    with grant_permission(
        user_with_no_permissions, business_area, *PAYMENT_PLAN_VIEW_PERMISSIONS, Permissions.PM_SPLIT
    ):
        open_payment_plan_as(browser, group, "ACCEPTED")
        browser.wait_for_element_clickable('button[data-cy="button-split-group"]').click()
        browser.wait_for_element_clickable('div[data-cy="select-splitType"]').click()
        browser.select_listbox_element("By Records")
        browser.set_value('input[name="paymentsNo"]', "10")
        browser.wait_for_element_clickable('button[data-cy="button-split"]').click()
        browser.assert_exact_text("Split was successful!", 'div[data-cy="snackbar"]')

    payment_list = group.payment_lists.get()
    splits = payment_list.splits.order_by("order")
    assert [split.split_payment_items.count() for split in splits] == [10, 10, 5]
    assert {split.split_type for split in splits} == {PaymentListSplit.SplitType.BY_RECORDS}
    assert not payment_list.eligible_payments.filter(parent_split__isnull=True).exists()


def test_split_payment_plan_by_collector(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    accepted_shared_collectors_group: PaymentPlan,
) -> None:
    group = accepted_shared_collectors_group
    with grant_permission(
        user_with_no_permissions, business_area, *PAYMENT_PLAN_VIEW_PERMISSIONS, Permissions.PM_SPLIT
    ):
        open_payment_plan_as(browser, group, "ACCEPTED")
        browser.wait_for_element_clickable('button[data-cy="button-split-group"]').click()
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
        for split in group.payment_lists.get().splits.all()
    ]
    assert splits == [(PaymentListSplit.SplitType.BY_COLLECTOR, 1, 4)] * 3


def test_edit_payment_plan_settings(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    open_lifecycle_group: PaymentPlan,
    pln_currency: Currency,
) -> None:
    group = open_lifecycle_group
    start_date = dt.date.today() + dt.timedelta(days=10)
    end_date = start_date + dt.timedelta(days=20)
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PAYMENT_PLAN_VIEW_PERMISSIONS,
        Permissions.PM_PAYMENT_PLAN_UPDATE,
    ):
        open_payment_plan_as(browser, group, "OPEN")
        browser.wait_for_element_clickable('button[data-cy="button-edit-group-name"]').click()
        browser.fill_date('input[name="dispersionStartDate"]', start_date.isoformat())
        browser.fill_date('input[name="dispersionEndDate"]', end_date.isoformat())
        browser.set_value('div[data-cy="input-group-currency"] input', "Polish")
        browser.select_listbox_element("Polish złoty")
        browser.wait_for_element_clickable('[role="dialog"] button[data-cy="button-submit"]').click()
        browser.assert_exact_text("Payment Plan updated", 'div[data-cy="snackbar"]')

    group.refresh_from_db()
    assert group.dispersion_start_date == start_date
    assert group.dispersion_end_date == end_date
    assert group.currency.code == "PLN"


@pytest.mark.parametrize(
    ("payment_plan_fixture", "status", "permission", "button"),
    [
        pytest.param(
            "in_approval_group",
            "IN APPROVAL",
            Permissions.PM_ACCEPTANCE_PROCESS_APPROVE,
            'button[data-cy="button-reject"]',
            id="reject-at-approval",
        ),
        pytest.param(
            "in_authorization_group",
            "IN AUTHORIZATION",
            Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE,
            'button[data-cy="button-reject"]',
            id="reject-at-authorization",
        ),
        pytest.param(
            "locked_lifecycle_group", "LOCKED", Permissions.PM_ABORT, 'button[data-cy="button-abort"]', id="abort"
        ),
        pytest.param(
            "aborted_targeted_group",
            "ABORTED",
            Permissions.PM_REACTIVATE_ABORT,
            'button[data-cy="button-reactivate-payment-plan"]',
            id="reactivate",
        ),
        pytest.param(
            "accepted_lifecycle_group",
            "ACCEPTED",
            Permissions.PM_SPLIT,
            'button[data-cy="button-split-group"]',
            id="split",
        ),
        pytest.param(
            "open_lifecycle_group",
            "OPEN",
            Permissions.PM_PAYMENT_PLAN_UPDATE,
            'button[data-cy="button-edit-group-name"]',
            id="edit",
        ),
    ],
)
def test_payment_plan_lifecycle_action_shown_with_permission(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_fixture: str,
    status: str,
    permission: Permissions,
    button: str,
) -> None:
    group = request.getfixturevalue(payment_plan_fixture)
    with grant_permission(user_with_no_permissions, business_area, *PAYMENT_PLAN_VIEW_PERMISSIONS, permission):
        open_payment_plan_as(browser, group, status)
        browser.wait_for_element_present(button)


@pytest.mark.parametrize(
    ("payment_plan_fixture", "status", "button"),
    [
        pytest.param("in_approval_group", "IN APPROVAL", 'button[data-cy="button-reject"]', id="reject-at-approval"),
        pytest.param(
            "in_authorization_group",
            "IN AUTHORIZATION",
            'button[data-cy="button-reject"]',
            id="reject-at-authorization",
        ),
        pytest.param("locked_lifecycle_group", "LOCKED", 'button[data-cy="button-abort"]', id="abort"),
        pytest.param(
            "aborted_targeted_group", "ABORTED", 'button[data-cy="button-reactivate-payment-plan"]', id="reactivate"
        ),
        pytest.param("accepted_lifecycle_group", "ACCEPTED", 'button[data-cy="button-split-group"]', id="split"),
        pytest.param("open_lifecycle_group", "OPEN", 'button[data-cy="button-edit-group-name"]', id="edit"),
    ],
)
def test_payment_plan_lifecycle_action_hidden_without_permission(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    payment_plan_fixture: str,
    status: str,
    button: str,
) -> None:
    group = request.getfixturevalue(payment_plan_fixture)
    with grant_permission(user_with_no_permissions, business_area, *PAYMENT_PLAN_VIEW_PERMISSIONS):
        open_payment_plan_as(browser, group, status)
        browser.assert_elements_absent(button)

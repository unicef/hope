import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, PaymentList, User

from .conftest import payment_list_url

pytestmark = pytest.mark.django_db()

PAYMENT_LIST_VIEW_PERMISSIONS = (
    Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    Permissions.PM_VIEW_LIST,
    Permissions.PM_VIEW_DETAILS,
)


def open_payment_list_as(browser: HopeTestBrowser, payment_list: PaymentList, status: str) -> None:
    browser.login(username="noperm_user")
    browser.open(payment_list_url(payment_list))
    browser.assert_exact_text(status, 'div[data-cy="status-container"]')


def test_delete_payment_list_from_open_payment_plan(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    open_payment_list: PaymentList,
) -> None:
    payment_list = open_payment_list
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PAYMENT_LIST_VIEW_PERMISSIONS,
        Permissions.PM_CREATE,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
    ):
        open_payment_list_as(browser, payment_list, "OPEN")
        browser.wait_for_element_clickable('button[data-cy="button-delete-pp"]').click()
        browser.wait_for_element_clickable('button[data-cy="button-submit"]').click()
        browser.assert_exact_text("Payment List Deleted", 'div[data-cy="snackbar"]')

    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.DRAFT
    assert payment_list.payment_items.count() == 3


def test_delete_payment_list_hidden_without_permission(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    open_payment_list: PaymentList,
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *PAYMENT_LIST_VIEW_PERMISSIONS):
        open_payment_list_as(browser, open_payment_list, "OPEN")
        browser.assert_element_absent('button[data-cy="button-delete-pp"]')

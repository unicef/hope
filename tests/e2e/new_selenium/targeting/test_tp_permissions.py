import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, User

from .conftest import tp_url

pytestmark = pytest.mark.django_db()


@pytest.mark.parametrize(
    ("tp_fixture", "status", "permissions", "visible", "hidden"),
    [
        pytest.param(
            "built_tp",
            "OPEN",
            (Permissions.TARGETING_LOCK,),
            ('button[data-cy="button-target-population-lock"]', 'button[data-cy="button-rebuild"]'),
            (
                'button[data-cy="button-delete"]',
                '[data-cy="button-edit"]',
                'button[data-cy="button-target-population-duplicate"]',
            ),
            id="lock",
        ),
        pytest.param(
            "built_tp",
            "OPEN",
            (Permissions.TARGETING_REMOVE,),
            ('button[data-cy="button-delete"]',),
            (
                'button[data-cy="button-target-population-lock"]',
                '[data-cy="button-edit"]',
                'button[data-cy="button-target-population-duplicate"]',
            ),
            id="remove",
        ),
        pytest.param(
            "built_tp",
            "OPEN",
            (Permissions.TARGETING_UPDATE,),
            ('[data-cy="button-edit"]',),
            (
                'button[data-cy="button-target-population-lock"]',
                'button[data-cy="button-rebuild"]',
                'button[data-cy="button-delete"]',
                'button[data-cy="button-target-population-duplicate"]',
            ),
            id="update",
        ),
        # The duplicate dialog picks a cycle, so it also needs the cycle list.
        pytest.param(
            "built_tp",
            "OPEN",
            (Permissions.TARGETING_DUPLICATE, Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST),
            ('button[data-cy="button-target-population-duplicate"]',),
            (
                'button[data-cy="button-target-population-lock"]',
                'button[data-cy="button-delete"]',
                '[data-cy="button-edit"]',
            ),
            id="duplicate",
        ),
        pytest.param(
            "locked_tp",
            "LOCKED",
            (Permissions.TARGETING_UNLOCK,),
            ('button[data-cy="button-target-population-unlocked"]',),
            ('button[data-cy="button-target-population-send-to-hope"]',),
            id="unlock",
        ),
        pytest.param(
            "locked_tp",
            "LOCKED",
            (Permissions.TARGETING_SEND,),
            ('button[data-cy="button-target-population-send-to-hope"]',),
            ('button[data-cy="button-target-population-unlocked"]',),
            id="send",
        ),
    ],
)
def test_each_targeting_permission_shows_only_its_action(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    tp_fixture: str,
    status: str,
    permissions: tuple[Permissions, ...],
    visible: tuple[str, ...],
    hidden: tuple[str, ...],
) -> None:
    tp = request.getfixturevalue(tp_fixture)
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
        *permissions,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(tp))
        browser.assert_exact_text(status, 'div[data-cy="target-population-status"]')
        browser.assert_exact_text(tp.name, 'h5[data-cy="page-header-title"]')
        browser.assert_elements_present(*visible)
        browser.assert_elements_absent(*hidden)


@pytest.mark.parametrize(
    ("tp_fixture", "status", "actions"),
    [
        pytest.param(
            "built_tp",
            "OPEN",
            (
                'button[data-cy="button-target-population-lock"]',
                'button[data-cy="button-delete"]',
                '[data-cy="button-edit"]',
                'button[data-cy="button-rebuild"]',
                'button[data-cy="button-target-population-duplicate"]',
            ),
            id="open",
        ),
        pytest.param(
            "locked_tp",
            "LOCKED",
            (
                'button[data-cy="button-target-population-unlocked"]',
                'button[data-cy="button-target-population-send-to-hope"]',
                'button[data-cy="button-target-population-duplicate"]',
            ),
            id="locked",
        ),
    ],
)
def test_view_only_user_sees_no_targeting_actions(
    request: pytest.FixtureRequest,
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    tp_fixture: str,
    status: str,
    actions: tuple[str, ...],
) -> None:
    tp = request.getfixturevalue(tp_fixture)
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_DETAILS,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_url(tp))
        browser.assert_exact_text(status, 'div[data-cy="target-population-status"]')
        browser.assert_exact_text(tp.name, 'h5[data-cy="page-header-title"]')
        browser.assert_elements_absent(*actions)

from collections.abc import Callable
from datetime import timedelta

from django.utils import timezone
import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.factories import UserFactory
from extras.test_utils.factories.payment import PaymentListFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, PaymentList, PaymentPlan, Program, User

from .conftest import BUILT_TP_NAME

pytestmark = pytest.mark.django_db()

LOCKED_TP_NAME = "Locked Large TP"


@pytest.fixture
def locked_large_tp(built_tp: PaymentList) -> PaymentList:
    return PaymentListFactory(
        name=LOCKED_TP_NAME,
        program_cycle=built_tp.program_cycle,
        payment_plan=built_tp.payment_plan,
        status=PaymentList.Status.TP_LOCKED,
        business_area=built_tp.business_area,
        total_households_count=10,
    )


def tp_list_url(program: Program) -> str:
    return f"/{program.business_area.slug}/programs/{program.code}/target-population"


def filter_by_name(browser: HopeTestBrowser) -> None:
    browser.type('[data-cy="filters-search"] input', "Locked")


def filter_by_open_status(browser: HopeTestBrowser) -> None:
    browser.click('[data-cy="filters-status"]')
    browser.select_listbox_element("Open")


def filter_by_min_households(browser: HopeTestBrowser) -> None:
    browser.type('[data-cy="filters-total-households-count-min"] input', "5")


@pytest.fixture
def finished_programme_tp(built_tp: PaymentList) -> PaymentList:
    Program.objects.filter(id=built_tp.program_cycle.program_id).update(status=Program.FINISHED)
    return built_tp


@pytest.mark.parametrize(
    ("apply_filter", "shown", "hidden"),
    [
        pytest.param(filter_by_name, LOCKED_TP_NAME, BUILT_TP_NAME, id="name"),
        pytest.param(filter_by_open_status, BUILT_TP_NAME, LOCKED_TP_NAME, id="status"),
        pytest.param(filter_by_min_households, LOCKED_TP_NAME, BUILT_TP_NAME, id="household-count"),
    ],
)
def test_tp_list_filter(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    built_tp: PaymentList,
    locked_large_tp: PaymentList,
    apply_filter: Callable[[HopeTestBrowser], None],
    shown: str,
    hidden: str,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_list_url(built_tp.program_cycle.program))
        browser.wait_for_text(BUILT_TP_NAME, "table")
        browser.wait_for_text(LOCKED_TP_NAME, "table")

        apply_filter(browser)
        browser.click('button[data-cy="button-filters-apply"]')

        browser.wait_for_text_not_visible(hidden, "table")
        browser.assert_exact_text(shown, 'tr[data-cy="group-header-row"] + tr td:nth-child(1)')
        assert len(browser.find_elements('tbody tr:not([data-cy="group-header-row"])')) == 1


def test_create_button_disabled_when_programme_not_active(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    finished_programme_tp: PaymentList,
) -> None:
    program = finished_programme_tp.program_cycle.program
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_LIST,
        Permissions.TARGETING_CREATE,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_list_url(program))
        browser.wait_for_text(BUILT_TP_NAME, "table")
        browser.assert_element_absent('a[data-cy="button-new-tp"]')
        browser.hover('[data-cy="button-new-tp-disabled"]')
        browser.assert_exact_text("Program has to be active to create a new Target Population", 'div[role="tooltip"]')


def create_sortable_tp(
    group: PaymentPlan, name: str, status: str, households: int, age_in_days: int, creator_id: str
) -> PaymentList:
    tp = PaymentListFactory(
        name=name,
        program_cycle=group.cycle,
        payment_plan=group,
        status=status,
        business_area=group.cycle.program.business_area,
        total_households_count=households,
        created_by=UserFactory(pk=creator_id),
    )
    # created_at and updated_at are set on save, so date them afterwards.
    moment = timezone.now() - timedelta(days=age_in_days)
    PaymentList.objects.filter(pk=tp.pk).update(created_at=moment, updated_at=moment)
    return tp


@pytest.fixture
def sortable_tps(targeting_group: PaymentPlan) -> tuple[PaymentList, PaymentList]:
    """Two target populations; the first one comes first in ascending order of every column."""
    first = create_sortable_tp(
        targeting_group, "A Locked TP", PaymentList.Status.TP_LOCKED, 1, 2, "00000000-0000-0000-0000-000000000001"
    )
    second = create_sortable_tp(
        targeting_group, "B Open TP", PaymentList.Status.TP_OPEN, 5, 1, "ffffffff-ffff-ffff-ffff-fffffffffff1"
    )
    return first, second


@pytest.mark.parametrize(
    "column",
    ["name", "status", "num-of-households", "date-created", "last-edited", "created-by"],
)
def test_tp_list_sorting(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    sortable_tps: tuple[PaymentList, PaymentList],
    column: str,
) -> None:
    first, second = sortable_tps
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.TARGETING_VIEW_LIST,
    ):
        browser.login(username="noperm_user")
        browser.open(tp_list_url(first.program_cycle.program))
        browser.wait_for_text(first.name, "table")

        browser.click(f'th[data-cy="{column}"] span[role="button"]')
        browser.assert_exact_text(first.name, 'tr[data-cy="group-header-row"] + tr td:nth-child(1)')
        browser.click(f'th[data-cy="{column}"] span[role="button"]')
        browser.assert_exact_text(second.name, 'tr[data-cy="group-header-row"] + tr td:nth-child(1)')

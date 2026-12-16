import pytest

from extras.test_utils.factories import (
    ApprovalProcessFactory,
    CurrencyFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    ProgramFactory,
)
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import Approval, BusinessArea, PaymentPlan, Program

pytestmark = pytest.mark.django_db()


PROGRAM_NAME = "Managerial Console Programme"
OTHER_PROGRAM_NAME = "Other Programme"
APPROVE_COMMENT = "Approved from the managerial console"


def _payment_plan(program: Program, status: PaymentPlan.Status, **kwargs) -> PaymentPlan:
    payment_plan = PaymentPlanFactory(
        cycle=program.cycles.first(),
        status=status,
        currency=CurrencyFactory(code="USD", name="United States Dollar"),
        **kwargs,
    )
    PaymentListFactory(
        business_area=program.business_area,
        program_cycle=payment_plan.cycle,
        payment_plan=payment_plan,
        status=status,
    )
    ApprovalProcessFactory(payment_plan=payment_plan)
    return payment_plan


@pytest.fixture
def payment_plan(business_area: BusinessArea) -> PaymentPlan:
    program = ProgramFactory(name=PROGRAM_NAME, status=Program.ACTIVE, business_area=business_area)
    return _payment_plan(program, PaymentPlan.Status.IN_APPROVAL, name="Managerial Console Plan")


@pytest.fixture
def plan_in_authorization(business_area: BusinessArea) -> PaymentPlan:
    program = ProgramFactory(name=PROGRAM_NAME, status=Program.ACTIVE, business_area=business_area)
    return _payment_plan(program, PaymentPlan.Status.IN_AUTHORIZATION)


@pytest.fixture
def released_plan(business_area: BusinessArea) -> PaymentPlan:
    program = ProgramFactory(name=PROGRAM_NAME, status=Program.ACTIVE, business_area=business_area)
    return _payment_plan(program, PaymentPlan.Status.ACCEPTED)


@pytest.fixture
def other_released_plan(other_program: Program) -> PaymentPlan:
    return _payment_plan(other_program, PaymentPlan.Status.ACCEPTED)


@pytest.fixture
def other_program(business_area: BusinessArea) -> Program:
    return ProgramFactory(name=OTHER_PROGRAM_NAME, status=Program.ACTIVE, business_area=business_area)


@pytest.fixture
def other_plan_in_approval(other_program: Program) -> PaymentPlan:
    return _payment_plan(other_program, PaymentPlan.Status.IN_APPROVAL)


@pytest.fixture
def other_plan_in_authorization(other_program: Program) -> PaymentPlan:
    return _payment_plan(other_program, PaymentPlan.Status.IN_AUTHORIZATION)


@pytest.fixture
def other_plan_in_review(other_program: Program) -> PaymentPlan:
    return _payment_plan(other_program, PaymentPlan.Status.IN_REVIEW)


def open_managerial_console(browser: HopeTestBrowser) -> None:
    browser.wait_for_element_clickable('a[data-cy="nav-Managerial Console"]').click()
    browser.assert_exact_text("Managerial Console", 'h5[data-cy="page-header-title"]')


def filter_by_program(browser: HopeTestBrowser, program_select: str, program_name: str) -> None:
    browser.click(program_select)
    browser.select_listbox_element(program_name, 'ul[role="listbox"]')


def save_dialog(browser: HopeTestBrowser, *plans: PaymentPlan) -> None:
    browser.assert_exact_text(", ".join(plan.unicef_id for plan in plans), 'span[data-cy="plans-ids"]')
    browser.click('button[data-cy="button-save"]')
    browser.wait_for_element_absent('div[role="dialog"]')


def test_managerial_console_renders_all_sections(login: HopeTestBrowser) -> None:
    open_managerial_console(login)

    login.wait_for_element_visible('h6[data-cy="title"]')
    assert [title.text for title in login.find_elements('h6[data-cy="title"]')] == [
        "Payment Plans pending for Approval",
        "Payment Plans pending for Authorization",
        "Payment Plans pending for Release",
        "Released Payment Plans",
    ]


def test_managerial_console_approve_authorize_and_release_payment_plan(
    payment_plan: PaymentPlan,
    other_plan_in_approval: PaymentPlan,
    other_plan_in_authorization: PaymentPlan,
    other_plan_in_review: PaymentPlan,
    login: HopeTestBrowser,
) -> None:
    open_managerial_console(login)

    filter_by_program(login, 'div[data-cy="program-select-approval"]', PROGRAM_NAME)
    login.assert_element_not_present(f'tr[data-cy="row-approval-{other_plan_in_approval.unicef_id}"]')
    login.check_checkbox('span[data-cy="select-all-approval"]')
    login.click('button[data-cy="approve-button"]')
    login.type('div[data-cy="comment-approve"] textarea', APPROVE_COMMENT)
    save_dialog(login, payment_plan)

    login.assert_element(f'tr[data-cy="row-authorization-{payment_plan.unicef_id}"]')
    filter_by_program(login, 'div[data-cy="program-select-authorization"]', PROGRAM_NAME)
    login.assert_element_not_present(f'tr[data-cy="row-authorization-{other_plan_in_authorization.unicef_id}"]')
    login.check_checkbox('span[data-cy="select-all-authorization"]')
    login.click('button[data-cy="authorize-button"]')
    login.assert_exact_text(payment_plan.unicef_id, 'span[data-cy="plans-ids"]')
    login.click('button[data-cy="button-save"]')
    # Authorizing checks the UN exchange rate of every plan and reports the outcome before the lists refresh.
    authorization_summary = 'div[aria-labelledby="bulk-authorization-summary-title"]'
    login.wait_for_text("Bulk authorization completed", authorization_summary)
    login.assert_exact_text(f"{payment_plan.unicef_id} — {payment_plan.name}", f"{authorization_summary} h6")
    login.click(f"{authorization_summary} button")
    login.wait_for_element_absent('div[role="dialog"]')

    login.assert_element(f'tr[data-cy="row-release-{payment_plan.unicef_id}"]')
    filter_by_program(login, 'div[data-cy="program-select-release"]', PROGRAM_NAME)
    login.assert_element_not_present(f'tr[data-cy="row-release-{other_plan_in_review.unicef_id}"]')
    login.check_checkbox('span[data-cy="select-all-release"]')
    login.click('button[data-cy="release-button"]')
    save_dialog(login, payment_plan)

    login.assert_exact_text(payment_plan.unicef_id, 'td[data-cy="column-field-released"]')
    payment_plan.refresh_from_db()
    other_plan_in_approval.refresh_from_db()
    other_plan_in_authorization.refresh_from_db()
    other_plan_in_review.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.ACCEPTED
    assert other_plan_in_approval.status == PaymentPlan.Status.IN_APPROVAL
    assert other_plan_in_authorization.status == PaymentPlan.Status.IN_AUTHORIZATION
    assert other_plan_in_review.status == PaymentPlan.Status.IN_REVIEW
    approvals = Approval.objects.filter(approval_process__payment_plan=payment_plan).order_by("created_at")
    assert list(approvals.values_list("type", "comment")) == [
        (Approval.APPROVAL, APPROVE_COMMENT),
        (Approval.AUTHORIZATION, ""),
        (Approval.FINANCE_RELEASE, ""),
    ]


def test_managerial_console_filter_change_clears_selection(
    plan_in_authorization: PaymentPlan,
    other_plan_in_authorization: PaymentPlan,
    login: HopeTestBrowser,
) -> None:
    open_managerial_console(login)

    filter_by_program(login, 'div[data-cy="program-select-authorization"]', PROGRAM_NAME)
    login.assert_element_not_present(f'tr[data-cy="row-authorization-{other_plan_in_authorization.unicef_id}"]')
    login.check_checkbox('span[data-cy="select-authorization"]')
    login.assert_element('button[data-cy="authorize-button"]:enabled')

    filter_by_program(login, 'div[data-cy="program-select-authorization"]', OTHER_PROGRAM_NAME)
    login.assert_exact_text(other_plan_in_authorization.unicef_id, 'td[data-cy="column-field-authorization"]')
    login.assert_element('button[data-cy="authorize-button"]:disabled')

    filter_by_program(login, 'div[data-cy="program-select-authorization"]', PROGRAM_NAME)
    login.assert_exact_text(plan_in_authorization.unicef_id, 'td[data-cy="column-field-authorization"]')
    login.assert_element_not_present('span[data-cy="select-authorization"] input:checked')
    login.assert_element('button[data-cy="authorize-button"]:disabled')


def test_managerial_console_search_filters_released_plans(
    released_plan: PaymentPlan,
    other_released_plan: PaymentPlan,
    login: HopeTestBrowser,
) -> None:
    open_managerial_console(login)
    login.assert_element(f'tr[data-cy="row-released-{released_plan.unicef_id}"]')
    login.assert_element(f'tr[data-cy="row-released-{other_released_plan.unicef_id}"]')

    login.type('div[data-cy="search-released"] input', released_plan.unicef_id)
    login.assert_element_not_present(f'tr[data-cy="row-released-{other_released_plan.unicef_id}"]')
    login.assert_exact_text(released_plan.unicef_id, 'td[data-cy="column-field-released"]')

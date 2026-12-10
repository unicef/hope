import pytest

from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.models import PaymentList, PaymentPlan, Program, Rule

from .conftest import PAYMENT_PLANS_PROGRAM_NAME, TARGET_POPULATION_NAME, payment_plan_url

pytestmark = pytest.mark.django_db()

PAGE_HEADER_TITLE = 'h5[data-cy="page-header-title"]'
STATUS = 'div[data-cy="status-container"]'
PAYMENT_PLAN_STATUS = 'div[data-cy="group-status"]'
SAVE = 'button[data-cy="button-save-payment-list"]'
TARGET_POPULATION = 'div[data-cy="input-target-population"]'
PAYMENT_PLAN_CURRENCY = 'div[data-cy="labelized-field-container-group-currency"]'
PAYMENT_PLAN_DISPERSION_START_DATE = 'div[data-cy="labelized-field-container-group-dispersion-start-date"]'
PAYMENT_PLAN_DISPERSION_END_DATE = 'div[data-cy="labelized-field-container-group-dispersion-end-date"]'
SUBMIT = 'button[data-cy="button-submit"]'


def open_new_payment_list_form(browser: HopeTestBrowser, program: Program) -> None:
    browser.select_global_program(PAYMENT_PLANS_PROGRAM_NAME)
    browser.open_nav_section("Payment Module")
    browser.click('a[data-cy="nav-Programme Cycles"]')
    cycle = program.cycles.get()
    browser.assert_text("Draft", 'td[data-cy="program-cycle-status"]')
    browser.click_link(cycle.title)
    browser.wait_for_element_clickable('a[data-cy="button-create-payment-list"]').click()
    browser.wait_for_text("New Payment List", PAGE_HEADER_TITLE)


def submit_payment_plan_action(browser: HopeTestBrowser, button: str, message: str, status: str) -> None:
    browser.wait_for_element_clickable(button).click()
    browser.wait_for_element_clickable(SUBMIT).click()
    browser.wait_for_text(message)
    browser.wait_for_text(status, PAYMENT_PLAN_STATUS)


def test_new_payment_list_form_shows_fields(login: HopeTestBrowser, payment_lists_program: Program) -> None:
    open_new_payment_list_form(login, payment_lists_program)

    login.assert_text("SAVE", SAVE)
    login.assert_text("Target Population", TARGET_POPULATION)
    # Currency and dispersion dates belong to the payment plan; the form only displays them.
    login.assert_text("CURRENCY", PAYMENT_PLAN_CURRENCY)
    login.assert_text("DISPERSION START DATE", PAYMENT_PLAN_DISPERSION_START_DATE)
    login.assert_text("DISPERSION END DATE", PAYMENT_PLAN_DISPERSION_END_DATE)


def test_saving_empty_payment_list_form_shows_required_errors(
    login: HopeTestBrowser,
    draft_target_population: PaymentList,
) -> None:
    open_new_payment_list_form(login, draft_target_population.program_cycle.program)

    login.click(SAVE)

    login.wait_for_text("Target Population is required", TARGET_POPULATION)
    assert PaymentList.objects.get(pk=draft_target_population.pk).status == PaymentList.Status.DRAFT


def test_create_payment_list_and_take_its_payment_plan_to_accepted(
    login: HopeTestBrowser,
    draft_target_population: PaymentList,
    household_size_entitlement_rule: Rule,
) -> None:
    payment_plan = draft_target_population.payment_plan
    open_new_payment_list_form(login, draft_target_population.program_cycle.program)

    login.click(TARGET_POPULATION)
    login.select_listbox_element(TARGET_POPULATION_NAME)
    login.wait_for_text("AFN", PAYMENT_PLAN_CURRENCY)
    login.assert_text(payment_plan.dispersion_start_date.isoformat(), PAYMENT_PLAN_DISPERSION_START_DATE)
    login.assert_text(payment_plan.dispersion_end_date.isoformat(), PAYMENT_PLAN_DISPERSION_END_DATE)
    login.click(SAVE)

    login.wait_for_text("OPEN", STATUS)
    login.assert_text("AFN", 'div[data-cy="label-Currency"]')
    login.assert_text(ui_date(payment_plan.dispersion_start_date), 'div[data-cy="label-Dispersion Start Date"]')
    login.assert_text(ui_date(payment_plan.dispersion_end_date), 'div[data-cy="label-Dispersion End Date"]')

    login.wait_for_element_clickable('button[data-cy="button-lock-plan"]').click()
    login.wait_for_element_clickable(SUBMIT).click()
    login.wait_for_text("LOCKED", STATUS)
    login.wait_for_element_clickable('div[data-cy="input-entitlement-formula"]').click()
    login.select_listbox_element(household_size_entitlement_rule.name)
    login.wait_for_element_clickable('button[data-cy="button-apply-steficon"]').click()
    login.wait_for_text("Formula is executing, please wait until completed")
    login.wait_for_text("60 AFN", '[data-cy="total-entitled-quantity-usd"]')  # 3 households x size 2 x 10

    # Every later step of the workflow happens on the payment plan, for all its payment lists at once.
    login.open(payment_plan_url(draft_target_population))
    login.wait_for_element_clickable('button[data-cy="button-lock-group"]').click()
    login.wait_for_element_clickable('button[data-cy="button-confirm"]').click()
    login.wait_for_text("LOCKED", PAYMENT_PLAN_STATUS)
    login.wait_for_element_clickable('button[data-cy="button-send-for-approval"]').click()
    login.wait_for_text("Payment Plan has been sent for approval.")
    login.wait_for_text("IN APPROVAL", PAYMENT_PLAN_STATUS)
    submit_payment_plan_action(
        login, 'button[data-cy="button-approve"]', "Payment Plan has been approved.", "IN AUTHORIZATION"
    )
    submit_payment_plan_action(
        login, 'button[data-cy="button-authorize"]', "Payment Plan has been authorized", "IN REVIEW"
    )
    submit_payment_plan_action(
        login, 'button[data-cy="button-mark-as-released"]', "Payment Plan has been marked as released.", "ACCEPTED"
    )

    payment_list = PaymentList.objects.get(pk=draft_target_population.pk)
    assert payment_list.status == PaymentList.Status.ACCEPTED
    assert PaymentPlan.objects.get(pk=payment_plan.pk).status == PaymentPlan.Status.ACCEPTED
    assert payment_list.steficon_rule.rule == household_size_entitlement_rule
    assert list(payment_list.eligible_payments.values_list("entitlement_quantity", flat=True)) == [20, 20, 20]

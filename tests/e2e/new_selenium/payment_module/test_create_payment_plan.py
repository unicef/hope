import datetime as dt

import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.factories import CurrencyFactory
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.models import Currency, PaymentPlan, Program, Rule

from .conftest import PAYMENT_PLANS_PROGRAM_NAME, TARGET_POPULATION_NAME

pytestmark = pytest.mark.django_db()


@pytest.fixture
def afn_currency() -> Currency:
    return CurrencyFactory(code="AFN", name="Afghan afghani")


def open_new_payment_plan_form(browser: HopeTestBrowser, program: Program) -> None:
    browser.select_global_program(PAYMENT_PLANS_PROGRAM_NAME)
    browser.open_nav_section("Payment Module")
    browser.click('a[data-cy="nav-Programme Cycles"]')
    cycle = program.cycles.get()
    browser.assert_exact_text("Draft", 'td[data-cy="program-cycle-status"]')
    browser.click_link(cycle.title)
    browser.wait_for_element_clickable('a[data-cy="button-create-payment-plan"]').click()
    browser.assert_exact_text("New Payment Plan", 'h5[data-cy="page-header-title"]')


def submit_action(browser: HopeTestBrowser, button: str, message: str, status: str) -> None:
    browser.wait_for_element_clickable(button).click()
    browser.wait_for_element_clickable('button[data-cy="button-submit"]').click()
    browser.assert_exact_text(message, 'div[data-cy="snackbar"]')
    browser.assert_exact_text(status, 'div[data-cy="status-container"]')


def test_new_payment_plan_form_shows_fields(login: HopeTestBrowser, payment_plans_program: Program) -> None:
    open_new_payment_plan_form(login, payment_plans_program)

    login.assert_exact_text("SAVE", 'button[data-cy="button-save-payment-plan"]')
    login.assert_exact_text("Target Population\u2009*", 'div[data-cy="input-target-population"] label')
    login.assert_exact_text("Currency\u2009*", 'div[data-cy="input-currency"] label')
    # MUI renders the required-field asterisk after a thin space (U+2009).
    login.assert_exact_text("Dispersion Start Date\u2009*", 'div[data-cy="input-dispersion-start-date"] label')
    login.assert_exact_text("Dispersion End Date\u2009*", 'div[data-cy="input-dispersion-end-date"] label')


def test_saving_empty_payment_plan_form_shows_required_errors(
    login: HopeTestBrowser,
    draft_target_population: PaymentPlan,
) -> None:
    open_new_payment_plan_form(login, draft_target_population.program_cycle.program)

    login.click('button[data-cy="button-save-payment-plan"]')

    login.assert_exact_text("Target Population is required", '[data-cy="helper-text-paymentPlanId"]')
    login.assert_exact_text("Dispersion Start Date is required", '[data-cy="helper-text-dispersionStartDate"]')
    login.assert_exact_text("Dispersion End Date is required", '[data-cy="helper-text-dispersionEndDate"]')
    login.assert_exact_text("Currency is required", '[data-cy="helper-text-currency"]')
    assert PaymentPlan.objects.get(pk=draft_target_population.pk).status == PaymentPlan.Status.DRAFT


def test_create_payment_plan_and_take_it_to_accepted(
    login: HopeTestBrowser,
    draft_target_population: PaymentPlan,
    household_size_entitlement_rule: Rule,
    afn_currency: Currency,
) -> None:
    start_date = dt.date.today() + dt.timedelta(days=1)
    end_date = start_date + dt.timedelta(days=30)
    open_new_payment_plan_form(login, draft_target_population.program_cycle.program)

    login.click('div[data-cy="input-target-population"]')
    login.select_listbox_element(TARGET_POPULATION_NAME)
    login.click('div[data-cy="input-currency"]')
    login.select_listbox_element("Afghan afghani")
    login.fill_date('input[name="dispersionStartDate"]', start_date.isoformat())
    login.fill_date('input[name="dispersionEndDate"]', end_date.isoformat())
    login.click('button[data-cy="button-save-payment-plan"]')

    login.assert_exact_text("OPEN", 'div[data-cy="status-container"]')
    assert_labels(
        login,
        {
            "Currency": "AFN",
            "Dispersion Start Date": ui_date(start_date),
            "Dispersion End Date": ui_date(end_date),
        },
    )

    submit_action(login, 'button[data-cy="button-lock-plan"]', "Payment Plan has been locked.", "LOCKED")
    login.wait_for_element_clickable('div[data-cy="input-entitlement-formula"]').click()
    login.select_listbox_element(household_size_entitlement_rule.name)
    login.wait_for_element_clickable('button[data-cy="button-apply-steficon"]').click()
    login.assert_exact_text("Formula is executing, please wait until completed", 'div[data-cy="snackbar"]')
    # 3 households x size 2 x 10 AFN; USD per payment is 20 / 88.42 (committed exchange_rates.json) = 0.23.
    login.assert_exact_text("60 AFN (0.69 USD)", '[data-cy="total-entitled-quantity-usd"]')
    login.assert_exact_text("LOCK FSP", 'button[data-cy="button-lock-plan"]:enabled')
    submit_action(login, 'button[data-cy="button-lock-plan"]', "Payment Plan FSPs are locked.", "LOCKED FSP")
    login.wait_for_element_clickable('button[data-cy="button-send-for-approval"]').click()
    login.assert_exact_text("Payment Plan has been sent for approval.", 'div[data-cy="snackbar"]')
    login.assert_exact_text("IN APPROVAL", 'div[data-cy="status-container"]')
    submit_action(login, 'button[data-cy="button-approve"]', "Payment Plan has been approved.", "IN AUTHORIZATION")
    submit_action(login, 'button[data-cy="button-authorize"]', "Payment Plan has been authorized.", "IN REVIEW")
    submit_action(
        login, 'button[data-cy="button-mark-as-released"]', "Payment Plan has been marked as released.", "ACCEPTED"
    )

    payment_plan = PaymentPlan.objects.get(pk=draft_target_population.pk)
    assert payment_plan.status == PaymentPlan.Status.ACCEPTED
    assert payment_plan.currency == afn_currency
    assert (payment_plan.dispersion_start_date, payment_plan.dispersion_end_date) == (start_date, end_date)
    assert payment_plan.steficon_rule.rule == household_size_entitlement_rule
    assert list(payment_plan.eligible_payments.values_list("entitlement_quantity", flat=True)) == [20, 20, 20]

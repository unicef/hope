import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.models import PaymentList, PaymentPlan, Program, Rule

from .conftest import PAYMENT_PLANS_PROGRAM_NAME, TARGET_POPULATION_NAME, payment_plan_url

pytestmark = pytest.mark.django_db()


def open_new_payment_list_form(browser: HopeTestBrowser, program: Program) -> None:
    browser.select_global_program(PAYMENT_PLANS_PROGRAM_NAME)
    browser.open_nav_section("Payment Module")
    browser.click('a[data-cy="nav-Programme Cycles"]')
    cycle = program.cycles.get()
    browser.assert_exact_text("Draft", 'td[data-cy="program-cycle-status"]')
    browser.click_link(cycle.title)
    browser.wait_for_element_clickable('a[data-cy="button-create-payment-list"]').click()
    browser.assert_exact_text("New Payment List", 'h5[data-cy="page-header-title"]')


def submit_payment_plan_action(browser: HopeTestBrowser, button: str, message: str, status: str) -> None:
    browser.wait_for_element_clickable(button).click()
    browser.wait_for_element_clickable('button[data-cy="button-submit"]').click()
    browser.assert_exact_text(message, 'div[data-cy="snackbar"]')
    browser.assert_exact_text(status, 'div[data-cy="group-status"]')


def test_new_payment_list_form_shows_fields(login: HopeTestBrowser, payment_lists_program: Program) -> None:
    open_new_payment_list_form(login, payment_lists_program)

    login.assert_exact_text("SAVE", 'button[data-cy="button-save-payment-list"]')
    # MUI renders the required-field asterisk after a thin space (U+2009).
    login.assert_exact_text("Target Population *", 'div[data-cy="input-target-population"] label')
    # Currency and dispersion dates belong to the payment plan; the form only displays them.
    assert_labels(login, {"Dispersion Start Date": "-", "Dispersion End Date": "-", "Currency": "-"})


def test_saving_empty_payment_list_form_shows_required_errors(
    login: HopeTestBrowser,
    draft_target_population: PaymentList,
) -> None:
    open_new_payment_list_form(login, draft_target_population.program_cycle.program)

    login.click('button[data-cy="button-save-payment-list"]')

    login.assert_exact_text("Target Population is required", '[data-cy="helper-text-paymentListId"]')
    assert PaymentList.objects.get(pk=draft_target_population.pk).status == PaymentList.Status.DRAFT


def test_create_payment_list_and_take_its_payment_plan_to_accepted(
    login: HopeTestBrowser,
    draft_target_population: PaymentList,
    household_size_entitlement_rule: Rule,
) -> None:
    payment_plan = draft_target_population.payment_plan
    open_new_payment_list_form(login, draft_target_population.program_cycle.program)

    login.click('div[data-cy="input-target-population"]')
    login.select_listbox_element(TARGET_POPULATION_NAME)
    assert_labels(
        login,
        {
            "Dispersion Start Date": payment_plan.dispersion_start_date.isoformat(),
            "Dispersion End Date": payment_plan.dispersion_end_date.isoformat(),
            "Currency": "AFN",
        },
    )
    login.click('button[data-cy="button-save-payment-list"]')

    login.assert_exact_text("OPEN", 'div[data-cy="status-container"]')
    assert_labels(
        login,
        {
            "Currency": "AFN",
            "Dispersion Start Date": ui_date(payment_plan.dispersion_start_date),
            "Dispersion End Date": ui_date(payment_plan.dispersion_end_date),
        },
    )

    login.wait_for_element_clickable('button[data-cy="button-lock-plan"]').click()
    login.wait_for_element_clickable('button[data-cy="button-submit"]').click()
    login.assert_exact_text("Payment List has been locked.", 'div[data-cy="snackbar"]')
    login.assert_exact_text("LOCKED", 'div[data-cy="status-container"]')
    login.wait_for_element_clickable('div[data-cy="input-entitlement-formula"]').click()
    login.select_listbox_element(household_size_entitlement_rule.name)
    login.wait_for_element_clickable('button[data-cy="button-apply-steficon"]').click()
    login.assert_exact_text("Formula is executing, please wait until completed", 'div[data-cy="snackbar"]')
    # 3 households x size 2 x 10 AFN; USD per payment is 20 / 88.42 (committed exchange_rates.json) = 0.23.
    login.assert_exact_text("60 AFN (0.69 USD)", '[data-cy="total-entitled-quantity-usd"]')

    # Every later step of the workflow happens on the payment plan, for all its payment lists at once.
    login.open(payment_plan_url(draft_target_population))
    login.wait_for_element_clickable('button[data-cy="button-lock-group"]').click()
    login.wait_for_element_clickable('button[data-cy="button-confirm"]').click()
    login.assert_exact_text("Payment Plan locked", 'div[data-cy="snackbar"]')
    login.assert_exact_text("LOCKED", 'div[data-cy="group-status"]')
    login.wait_for_element_clickable('button[data-cy="button-send-for-approval"]').click()
    login.assert_exact_text("Payment Plan has been sent for approval.", 'div[data-cy="snackbar"]')
    login.assert_exact_text("IN APPROVAL", 'div[data-cy="group-status"]')
    submit_payment_plan_action(
        login, 'button[data-cy="button-approve"]', "Payment Plan has been approved.", "IN AUTHORIZATION"
    )
    submit_payment_plan_action(
        login, 'button[data-cy="button-authorize"]', "Payment Plan has been authorized.", "IN REVIEW"
    )
    submit_payment_plan_action(
        login, 'button[data-cy="button-mark-as-released"]', "Payment Plan has been marked as released.", "ACCEPTED"
    )

    payment_list = PaymentList.objects.get(pk=draft_target_population.pk)
    assert payment_list.status == PaymentList.Status.ACCEPTED
    assert PaymentPlan.objects.get(pk=payment_plan.pk).status == PaymentPlan.Status.ACCEPTED
    assert payment_list.steficon_rule.rule == household_size_entitlement_rule
    assert list(payment_list.eligible_payments.values_list("entitlement_quantity", flat=True)) == [20, 20, 20]

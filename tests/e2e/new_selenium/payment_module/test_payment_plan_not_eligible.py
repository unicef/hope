import pytest

from extras.test_utils.factories import (
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    PaymentFactory,
    PaymentPlanFactory,
    ProgramFactory,
)
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BusinessArea, Payment, PaymentPlan, Program

from .conftest import payment_plan_url

pytestmark = pytest.mark.django_db()


@pytest.fixture
def payment_plan_with_not_eligible_and_pending_breakdown(
    business_area: BusinessArea,
) -> tuple[PaymentPlan, Payment, Payment, Payment, Payment]:
    program = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    payment_plan = PaymentPlanFactory(
        business_area=business_area,
        program_cycle=program.cycles.first(),
        status=PaymentPlan.Status.ACCEPTED,
        financial_service_provider=FinancialServiceProviderFactory(),
        delivery_mechanism=DeliveryMechanismFactory(),
    )
    pending_payment = PaymentFactory(
        parent=payment_plan,
        program=program,
        status=Payment.STATUS_PENDING,
    )
    sent_to_gateway_payment = PaymentFactory(
        parent=payment_plan,
        program=program,
        status=Payment.STATUS_SENT_TO_PG,
    )
    sent_to_fsp_payment = PaymentFactory(
        parent=payment_plan,
        program=program,
        status=Payment.STATUS_SENT_TO_FSP,
    )
    not_eligible_payment = PaymentFactory(
        parent=payment_plan,
        program=program,
        status=Payment.STATUS_NOT_ELIGIBLE,
        conflicted=True,
        excluded=True,
        has_valid_wallet=False,
    )
    return (
        payment_plan,
        pending_payment,
        sent_to_gateway_payment,
        sent_to_fsp_payment,
        not_eligible_payment,
    )


def payment_id_cell(table: str, payment: Payment) -> str:
    return f'div[data-cy="{table}"] tr[data-cy="payment-row-{payment.unicef_id}"] td[data-cy="payment-id-cell"]'


def test_not_eligible_table_status_filter_and_pending_breakdown(
    login: HopeTestBrowser,
    payment_plan_with_not_eligible_and_pending_breakdown: tuple[PaymentPlan, Payment, Payment, Payment, Payment],
) -> None:
    payment_plan, pending_payment, sent_to_gateway_payment, sent_to_fsp_payment, not_eligible_payment = (
        payment_plan_with_not_eligible_and_pending_breakdown
    )
    login.open(payment_plan_url(payment_plan))

    login.assert_exact_text("Payee List", 'div[data-cy="eligible-payments-table"] h6[data-cy="table-title"]')
    login.assert_exact_text(pending_payment.unicef_id, payment_id_cell("eligible-payments-table", pending_payment))
    login.assert_exact_text(
        sent_to_gateway_payment.unicef_id, payment_id_cell("eligible-payments-table", sent_to_gateway_payment)
    )
    login.assert_exact_text(
        sent_to_fsp_payment.unicef_id, payment_id_cell("eligible-payments-table", sent_to_fsp_payment)
    )
    login.assert_exact_text(
        "Not Eligible Payee List", 'div[data-cy="not-eligible-payments-table"] h6[data-cy="table-title"]'
    )
    login.assert_exact_text(
        not_eligible_payment.unicef_id, payment_id_cell("not-eligible-payments-table", not_eligible_payment)
    )
    login.assert_exact_text(
        "Hard Conflict\nManual Exclusion\nInvalid Wallet",
        f'tr[data-cy="payment-row-{not_eligible_payment.unicef_id}"] td[data-cy="ineligibility-causes-cell"]',
    )
    # Household size, admin area, FSP, delivery and reconciliation columns are left out of the not eligible list.
    login.assert_exact_text(
        "Payment ID\nHousehold ID\nCollector\nEntitlement\nStatus Ineligibility Cause",
        'div[data-cy="not-eligible-payments-table"] thead tr',
    )

    login.assert_exact_text("3", 'div[data-cy="label-Pending"]')
    login.hover_on_element('[data-cy="pending-breakdown-icon"]')
    login.assert_exact_text("Pending: 1\nSent to Payment Gateway: 1\nSent to FSP: 1", '[role="tooltip"]')

    login.click('[data-cy="eligible-payments-filters"] [data-cy="filter-payment-status"] [role="combobox"]')
    login.wait_for_element_visible('li[data-value="Distribution Successful"]')
    login.assert_elements_absent('li[data-value="Not Eligible"]', 'li[data-value="Transaction Successful"]')
    login.select_option_by_name("Pending", selector='li[data-value="Pending"]')
    login.click('[data-cy="eligible-payments-filters"] button[data-cy="button-filters-apply"]')

    login.wait_for_element_absent(f'tr[data-cy="payment-row-{sent_to_gateway_payment.unicef_id}"]', timeout=30)
    login.assert_element_absent(f'tr[data-cy="payment-row-{sent_to_fsp_payment.unicef_id}"]')
    login.assert_exact_text(pending_payment.unicef_id, payment_id_cell("eligible-payments-table", pending_payment))
    login.assert_exact_text(
        not_eligible_payment.unicef_id, payment_id_cell("not-eligible-payments-table", not_eligible_payment)
    )

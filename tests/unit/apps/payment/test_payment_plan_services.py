from collections.abc import Generator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.db.backends.postgresql.psycopg_any import NumericRange
from flags.models import FlagState
from freezegun import freeze_time
import pytest
import requests_mock as requests_mock_lib
from rest_framework.exceptions import ValidationError

from extras.test_utils.factories import (
    PaymentFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    ProgramCycleFactory,
    UserFactory,
)
from extras.test_utils.factories.core import CurrencyFactory, FileTempFactory
from extras.test_utils.factories.payment import (
    ApprovalProcessFactory,
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    FspXlsxTemplatePerDeliveryMechanismFactory,
    PaymentListSplitFactory,
    PaymentVerificationPlanFactory,
)
from hope.apps.account.actor_snapshot import ActorSnapshot
from hope.apps.payment.services.payment_list_services import PaymentListService
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.contrib.vision.choices import VisionStatus
from hope.models import (
    AcceptanceProcessThreshold,
    Approval,
    ApprovalProcess,
    DeliveryMechanism,
    FinancialServiceProvider,
    LogEntry,
    Payment,
    PaymentList,
    PaymentListSplit,
    PaymentPlan,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def cycle():
    return ProgramCycleFactory()


@pytest.fixture
def delivery_mechanism():
    return DeliveryMechanismFactory()


@pytest.fixture
def financial_service_provider(delivery_mechanism):
    fsp = FinancialServiceProviderFactory()
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
    )
    return fsp


@pytest.fixture
def currency():
    return CurrencyFactory()


@pytest.fixture
def open_group(cycle, financial_service_provider, currency):
    return PaymentPlanFactory(
        cycle=cycle,
        status=PaymentPlan.Status.OPEN,
        financial_service_provider=financial_service_provider,
        currency=currency,
    )


@pytest.fixture
def locked_payment_list(cycle, open_group, financial_service_provider, delivery_mechanism, currency):
    return PaymentListFactory(
        name="First Plan",
        program_cycle=cycle,
        payment_plan=open_group,
        status=PaymentList.Status.LOCKED,
        financial_service_provider=financial_service_provider,
        delivery_mechanism=delivery_mechanism,
        currency=currency,
    )


@pytest.fixture
def older_approval_process(finished_group: PaymentPlan) -> ApprovalProcess:
    process = ApprovalProcessFactory(payment_plan=finished_group)
    ApprovalProcess.objects.filter(pk=process.pk).update(created_at=datetime(2020, 1, 1, tzinfo=UTC))
    return process


def test_lock_sets_group_locked(open_group, locked_payment_list):
    PaymentPlanService(open_group).lock()

    open_group.refresh_from_db()
    assert open_group.status == PaymentPlan.Status.LOCKED


def test_lock_sets_status_date(open_group, locked_payment_list):
    PaymentPlanService(open_group).lock()

    open_group.refresh_from_db()
    assert open_group.status_date is not None


def test_lock_locks_fsp_on_every_payment_list(
    cycle, open_group, locked_payment_list, financial_service_provider, delivery_mechanism, currency
):
    second_payment_list = PaymentListFactory(
        program_cycle=cycle,
        payment_plan=open_group,
        status=PaymentList.Status.LOCKED,
        financial_service_provider=financial_service_provider,
        delivery_mechanism=delivery_mechanism,
        currency=currency,
    )

    PaymentPlanService(open_group).lock()

    locked_payment_list.refresh_from_db()
    second_payment_list.refresh_from_db()
    assert locked_payment_list.status == PaymentList.Status.LOCKED_FSP
    assert second_payment_list.status == PaymentList.Status.LOCKED_FSP


def test_lock_rejects_group_that_is_already_locked(cycle, locked_payment_list):
    already_locked = locked_payment_list.payment_plan
    already_locked.status = PaymentPlan.Status.LOCKED
    already_locked.save(update_fields=["status"])

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(already_locked).lock()
    assert error.value.detail[0] == "Lock Payment Plan is possible only within Status OPEN"


def test_lock_rejects_group_without_payment_lists(open_group):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).lock()
    assert error.value.detail[0] == "Lock is not possible for a Payment Plan without Payment Lists."


def test_lock_rejects_payment_list_that_is_not_locked(
    cycle, open_group, locked_payment_list, financial_service_provider, delivery_mechanism, currency
):
    open_payment_list = PaymentListFactory(
        program_cycle=cycle,
        payment_plan=open_group,
        status=PaymentList.Status.OPEN,
        financial_service_provider=financial_service_provider,
        delivery_mechanism=delivery_mechanism,
        currency=currency,
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).lock()
    assert error.value.detail[0] == (
        f"Every Payment List must be locked before the Payment Plan can be locked. "
        f"Not locked: {open_payment_list.unicef_id}."
    )


def test_lock_rejects_group_without_fsp(open_group, locked_payment_list):
    open_group.financial_service_provider = None
    open_group.save(update_fields=["financial_service_provider"])

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).lock()
    assert error.value.detail[0] == "Payment Plan needs a Financial Service Provider before it can be locked."


def test_lock_rejects_group_without_currency(open_group, locked_payment_list):
    open_group.currency = None
    open_group.save(update_fields=["currency"])

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).lock()
    assert error.value.detail[0] == "Payment Plan needs a Currency before it can be locked."


def test_lock_rejects_payment_list_without_delivery_template(
    cycle, open_group, locked_payment_list, financial_service_provider, currency
):
    payment_list_without_template = PaymentListFactory(
        program_cycle=cycle,
        payment_plan=open_group,
        status=PaymentList.Status.LOCKED,
        financial_service_provider=financial_service_provider,
        delivery_mechanism=DeliveryMechanismFactory(),
        currency=currency,
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).lock()
    assert error.value.detail[0] == (
        f"Every Payment List needs an FSP XLSX Template for its Financial Service Provider and "
        f"Delivery Mechanism. Missing for: {payment_list_without_template.unicef_id}."
    )


@pytest.fixture
def api_fsp_without_template():
    return FinancialServiceProviderFactory(communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API)


@pytest.fixture
def open_api_plan(cycle, api_fsp_without_template, currency):
    return PaymentPlanFactory(
        cycle=cycle,
        status=PaymentPlan.Status.OPEN,
        financial_service_provider=api_fsp_without_template,
        currency=currency,
    )


@pytest.fixture
def locked_api_payment_list(cycle, open_api_plan, api_fsp_without_template, delivery_mechanism, currency):
    return PaymentListFactory(
        program_cycle=cycle,
        payment_plan=open_api_plan,
        status=PaymentList.Status.LOCKED,
        financial_service_provider=api_fsp_without_template,
        delivery_mechanism=delivery_mechanism,
        currency=currency,
    )


def test_lock_accepts_payment_gateway_plan_without_delivery_template(open_api_plan, locked_api_payment_list):
    PaymentPlanService(open_api_plan).lock()

    open_api_plan.refresh_from_db()
    assert open_api_plan.status == PaymentPlan.Status.LOCKED


def test_unlock_sets_group_open(open_group, locked_payment_list):
    PaymentPlanService(open_group).lock()

    PaymentPlanService(open_group).unlock()

    open_group.refresh_from_db()
    assert open_group.status == PaymentPlan.Status.OPEN


def test_unlock_releases_fsp_lock_on_every_payment_list(open_group, locked_payment_list):
    PaymentPlanService(open_group).lock()

    PaymentPlanService(open_group).unlock()

    locked_payment_list.refresh_from_db()
    assert locked_payment_list.status == PaymentList.Status.LOCKED


def test_unlock_rejects_group_that_is_open(open_group, locked_payment_list):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).unlock()
    assert error.value.detail[0] == "Unlock Payment Plan is possible only within Status LOCKED"


def test_assign_fsp_copies_it_to_open_target_populations(cycle):
    group = PaymentPlanFactory(cycle=cycle)
    target_population = PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.TP_OPEN,
        financial_service_provider=None,
    )
    fsp = FinancialServiceProviderFactory()

    PaymentPlanService(group).assign_financial_service_provider(fsp)
    group.save()

    target_population.refresh_from_db()
    assert group.financial_service_provider == fsp
    assert target_population.financial_service_provider == fsp


@patch("hope.apps.payment.services.payment_list_services.payment_list_full_rebuild_async_task")
def test_assign_fsp_rebuilds_every_target_population(mock_full_rebuild, cycle, django_capture_on_commit_callbacks):
    group = PaymentPlanFactory(cycle=cycle)
    first = PaymentListFactory(program_cycle=cycle, payment_plan=group, status=PaymentList.Status.TP_OPEN)
    second = PaymentListFactory(program_cycle=cycle, payment_plan=group, status=PaymentList.Status.TP_OPEN)

    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(group).assign_financial_service_provider(FinancialServiceProviderFactory())

    rebuilt = {call.args[0].pk for call in mock_full_rebuild.call_args_list}
    assert rebuilt == {first.pk, second.pk}


def test_assign_fsp_rejected_when_a_target_population_is_locked(cycle):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(program_cycle=cycle, payment_plan=group, status=PaymentList.Status.TP_LOCKED)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group).assign_financial_service_provider(FinancialServiceProviderFactory())
    assert error.value.detail[0] == (
        "Financial Service Provider can be changed only while every Target Population in the payment plan is Open."
    )


def test_assign_fsp_rejected_when_it_does_not_support_a_payment_list_delivery_mechanism(cycle):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.TP_OPEN,
        delivery_mechanism=DeliveryMechanismFactory(name="Cash"),
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group).assign_financial_service_provider(FinancialServiceProviderFactory(name="Bank FSP"))
    assert error.value.detail[0] == (
        "Financial Service Provider Bank FSP does not support the delivery mechanisms used in the payment plan: Cash."
    )


def test_assign_fsp_ignores_delivery_mechanism_of_removed_payment_list(cycle):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.TP_OPEN,
        delivery_mechanism=DeliveryMechanismFactory(),
        is_removed=True,
    )
    fsp = FinancialServiceProviderFactory()

    PaymentPlanService(group).assign_financial_service_provider(fsp)

    assert group.financial_service_provider == fsp


def test_assign_fsp_sets_it_when_it_supports_every_payment_list_delivery_mechanism(cycle, delivery_mechanism):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.TP_OPEN,
        delivery_mechanism=delivery_mechanism,
    )
    fsp = FinancialServiceProviderFactory(delivery_mechanisms=[delivery_mechanism])

    PaymentPlanService(group).assign_financial_service_provider(fsp)

    assert group.financial_service_provider == fsp


def test_assign_currency_rejected_when_a_payment_list_is_opened(cycle, currency):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(program_cycle=cycle, payment_plan=group, status=PaymentList.Status.OPEN)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group).assign_currency(currency)
    assert (
        error.value.detail[0] == "Currency can be changed only before any Payment List in the payment plan is opened."
    )


@pytest.fixture
def group_with_custom_rate_before_open(open_group, cycle):
    open_group.exchange_rate = Decimal("1.25000000")
    open_group.custom_exchange_rate = True
    open_group.save(update_fields=["exchange_rate", "custom_exchange_rate"])
    PaymentListFactory(program_cycle=cycle, payment_plan=open_group, status=PaymentList.Status.TP_OPEN)
    return open_group


@pytest.fixture
def replacement_currency():
    return CurrencyFactory(code="EUR", name="Euro")


def test_changing_group_currency_clears_its_previous_rate(group_with_custom_rate_before_open, replacement_currency):
    PaymentPlanService(group_with_custom_rate_before_open).assign_currency(replacement_currency)

    assert group_with_custom_rate_before_open.currency == replacement_currency
    assert group_with_custom_rate_before_open.exchange_rate is None
    assert group_with_custom_rate_before_open.custom_exchange_rate is False


@pytest.fixture
def group_with_unore_rate_and_open_plan(open_group, cycle):
    open_group.exchange_rate = Decimal("1.25000000")
    open_group.exchange_rate_last_changed_on = date(2020, 1, 1)
    open_group.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on"])
    PaymentListFactory(program_cycle=cycle, payment_plan=open_group, status=PaymentList.Status.OPEN)
    return open_group


def test_changing_group_dates_keeps_previous_unore_rate(group_with_unore_rate_and_open_plan):
    PaymentPlanService(group_with_unore_rate_and_open_plan).assign_dispersion_dates(date(2099, 2, 1), date(2099, 2, 28))

    assert group_with_unore_rate_and_open_plan.exchange_rate == Decimal("1.25000000")
    assert group_with_unore_rate_and_open_plan.exchange_rate_last_changed_on == date(2020, 1, 1)


@pytest.fixture
def group_with_unore_rate_without_plan(open_group):
    open_group.exchange_rate = Decimal("1.25000000")
    open_group.exchange_rate_last_changed_on = date(2020, 1, 1)
    open_group.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on"])
    return open_group


def test_changing_group_dates_without_lists_keeps_previous_unore_rate(group_with_unore_rate_without_plan):
    PaymentPlanService(group_with_unore_rate_without_plan).assign_dispersion_dates(date(2099, 2, 1), date(2099, 2, 28))

    assert group_with_unore_rate_without_plan.exchange_rate == Decimal("1.25000000")
    assert group_with_unore_rate_without_plan.exchange_rate_last_changed_on == date(2020, 1, 1)


def test_assign_currency_usdc_rejected_with_non_digital_delivery_mechanism(cycle, delivery_mechanism):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.TP_OPEN,
        delivery_mechanism=delivery_mechanism,
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group).assign_currency(CurrencyFactory(code="USDC", name="USD Coin", is_crypto=True))
    assert (
        error.value.detail[0] == "For delivery mechanism Transfer to Digital Wallet only currency USDC can be assigned."
    )


def test_assign_currency_non_usdc_rejected_with_digital_wallet_delivery_mechanism(cycle, currency):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.TP_OPEN,
        delivery_mechanism=DeliveryMechanismFactory(transfer_type=DeliveryMechanism.TransferType.DIGITAL),
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group).assign_currency(currency)
    assert (
        error.value.detail[0] == "For delivery mechanism Transfer to Digital Wallet only currency USDC can be assigned."
    )


def test_assign_currency_sets_it_on_the_group(cycle, currency, delivery_mechanism):
    group = PaymentPlanFactory(cycle=cycle)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.DRAFT,
        delivery_mechanism=delivery_mechanism,
    )

    PaymentPlanService(group).assign_currency(currency)

    assert group.currency == currency


def test_assign_currency_none_clears_it_on_the_group(open_group):
    PaymentPlanService(open_group).assign_currency(None)

    assert open_group.currency is None


@pytest.fixture
def user():
    return UserFactory()


@pytest.fixture
def locked_payment_plan(open_group, locked_payment_list):
    PaymentPlanService(open_group).lock()
    open_group.refresh_from_db()
    return open_group


@pytest.fixture
def group_in_approval(locked_payment_plan, user):
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"):
        PaymentPlanService(locked_payment_plan).send_for_approval(user)
    locked_payment_plan.refresh_from_db()
    return locked_payment_plan


@pytest.fixture
def group_in_authorization(group_in_approval, user):
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"):
        PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user)
    group_in_approval.refresh_from_db()
    group_in_approval.exchange_rate = Decimal("1.00000000")
    group_in_approval.exchange_rate_last_changed_on = date.today()
    group_in_approval.custom_exchange_rate = True
    group_in_approval.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on", "custom_exchange_rate"])
    return group_in_approval


@pytest.fixture
def group_in_review(group_in_authorization, user):
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"):
        PaymentPlanService(group_in_authorization).acceptance_process(PaymentList.Action.AUTHORIZE.value, user)
    group_in_authorization.refresh_from_db()
    return group_in_authorization


@pytest.fixture
def locked_group_importing_fsp_extra_fields(locked_payment_plan):
    locked_payment_plan.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS
    locked_payment_plan.save(update_fields=["background_action_status"])
    return locked_payment_plan


@pytest.fixture
def locked_group_after_failed_fsp_extra_fields_import(locked_payment_plan):
    locked_payment_plan.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
    locked_payment_plan.save(update_fields=["background_action_status"])
    return locked_payment_plan


@pytest.fixture
def locked_group_after_failed_recalculation(locked_payment_plan):
    locked_payment_plan.background_action_status = PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR
    locked_payment_plan.save(update_fields=["background_action_status"])
    return locked_payment_plan


def test_unlock_rejects_group_importing_fsp_extra_fields(locked_group_importing_fsp_extra_fields):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(locked_group_importing_fsp_extra_fields).unlock()
    assert error.value.detail[0] == "Another background action is already in progress."


def test_unlock_clears_failed_fsp_extra_fields_import(locked_group_after_failed_fsp_extra_fields_import):
    PaymentPlanService(locked_group_after_failed_fsp_extra_fields_import).unlock()

    locked_group_after_failed_fsp_extra_fields_import.refresh_from_db()
    assert locked_group_after_failed_fsp_extra_fields_import.status == PaymentPlan.Status.OPEN
    assert locked_group_after_failed_fsp_extra_fields_import.background_action_status is None


def test_send_for_approval_rejects_group_importing_fsp_extra_fields(locked_group_importing_fsp_extra_fields, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(locked_group_importing_fsp_extra_fields).send_for_approval(user)
    assert error.value.detail[0] == "Another background action is already in progress."


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_for_approval_clears_failed_fsp_extra_fields_import(
    mock_notify, locked_group_after_failed_fsp_extra_fields_import, user
):
    PaymentPlanService(locked_group_after_failed_fsp_extra_fields_import).send_for_approval(user)

    locked_group_after_failed_fsp_extra_fields_import.refresh_from_db()
    assert locked_group_after_failed_fsp_extra_fields_import.status == PaymentPlan.Status.IN_APPROVAL
    assert locked_group_after_failed_fsp_extra_fields_import.background_action_status is None


def test_unlock_keeps_failed_recalculation(locked_group_after_failed_recalculation):
    PaymentPlanService(locked_group_after_failed_recalculation).unlock()

    locked_group_after_failed_recalculation.refresh_from_db()
    assert locked_group_after_failed_recalculation.status == PaymentPlan.Status.OPEN
    assert (
        locked_group_after_failed_recalculation.background_action_status
        == PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR
    )


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_for_approval_refuses_failed_recalculation(mock_notify, locked_group_after_failed_recalculation, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(locked_group_after_failed_recalculation).send_for_approval(user)

    assert error.value.detail[0] == (
        "USD recalculation failed for this payment plan. Retry it before sending for approval."
    )
    locked_group_after_failed_recalculation.refresh_from_db()
    assert locked_group_after_failed_recalculation.status == PaymentPlan.Status.LOCKED


@pytest.fixture
def open_group_recalculating(open_group):
    open_group.background_action_status = PaymentPlan.BackgroundActionStatus.RECALCULATING
    open_group.save(update_fields=["background_action_status"])
    return open_group


@pytest.fixture
def locked_group_recalculating(locked_payment_plan):
    locked_payment_plan.background_action_status = PaymentPlan.BackgroundActionStatus.RECALCULATING
    locked_payment_plan.save(update_fields=["background_action_status"])
    return locked_payment_plan


def test_lock_refuses_group_with_running_background_action(open_group_recalculating, locked_payment_list):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group_recalculating).lock()

    assert error.value.detail[0] == "Another background action is already in progress."


def test_lock_bumps_the_version(open_group, locked_payment_list):
    version_before = open_group.version

    PaymentPlanService(open_group).lock()

    open_group.refresh_from_db()
    assert open_group.version > version_before


def test_abort_refuses_group_with_running_background_action(locked_group_recalculating, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(locked_group_recalculating).abort("stop", user)

    assert error.value.detail[0] == "Another background action is already in progress."


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_for_approval_moves_group_and_plans(mock_notify, locked_payment_plan, locked_payment_list, user):
    PaymentPlanService(locked_payment_plan).send_for_approval(user)

    locked_payment_plan.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert locked_payment_plan.status == PaymentPlan.Status.IN_APPROVAL
    assert locked_payment_list.status == PaymentList.Status.IN_APPROVAL


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_for_approval_creates_approval_process_on_group(
    mock_notify, locked_payment_plan, locked_payment_list, user
):
    PaymentPlanService(locked_payment_plan).send_for_approval(user)

    approval_process = locked_payment_plan.approval_process.get()
    assert approval_process.payment_list is None
    assert approval_process.sent_for_approval_by == user
    assert approval_process.approval_number_required == 1
    assert locked_payment_list.approval_process.count() == 0


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_for_approval_takes_threshold_from_summed_total(
    mock_notify, cycle, open_group, locked_payment_list, financial_service_provider, delivery_mechanism, currency, user
):
    locked_payment_list.total_entitled_quantity_usd = 60
    locked_payment_list.save(update_fields=["total_entitled_quantity_usd"])
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=open_group,
        status=PaymentList.Status.LOCKED,
        delivery_mechanism=delivery_mechanism,
        total_entitled_quantity_usd=60,
    )
    AcceptanceProcessThreshold.objects.create(
        business_area=open_group.business_area,
        payments_range_usd=NumericRange(100, 200),
        approval_number_required=2,
        authorization_number_required=3,
        finance_release_number_required=4,
    )
    PaymentPlanService(open_group).lock()

    PaymentPlanService(open_group).send_for_approval(user)

    approval_process = open_group.approval_process.get()
    assert approval_process.approval_number_required == 2
    assert approval_process.authorization_number_required == 3
    assert approval_process.finance_release_number_required == 4


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_for_approval_queues_one_notification_for_the_group(
    mock_notify, locked_payment_plan, locked_payment_list, user
):
    PaymentPlanService(locked_payment_plan).send_for_approval(user)

    mock_notify.assert_called_once()
    assert mock_notify.call_args.args[0] == locked_payment_plan
    assert mock_notify.call_args.args[1] == PaymentList.Action.SEND_FOR_APPROVAL.value


def test_send_for_approval_rejects_group_not_locked(open_group, locked_payment_list, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).send_for_approval(user)
    assert error.value.detail[0] == "Send for Approval is possible only within Status LOCKED"


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_approve_below_required_number_keeps_statuses(mock_notify, group_in_approval, locked_payment_list, user):
    approval_process = group_in_approval.approval_process.get()
    approval_process.approval_number_required = 2
    approval_process.save(update_fields=["approval_number_required"])

    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user, "ok")

    group_in_approval.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_in_approval.status == PaymentPlan.Status.IN_APPROVAL
    assert locked_payment_list.status == PaymentList.Status.IN_APPROVAL
    assert approval_process.approvals.get(type=Approval.APPROVAL).comment == "ok"
    mock_notify.assert_not_called()


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_approve_reaching_required_number_moves_group_and_plans(
    mock_notify, group_in_approval, locked_payment_list, user
):
    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user)

    group_in_approval.refresh_from_db()
    locked_payment_list.refresh_from_db()
    approval_process = group_in_approval.approval_process.get()
    assert group_in_approval.status == PaymentPlan.Status.IN_AUTHORIZATION
    assert locked_payment_list.status == PaymentList.Status.IN_AUTHORIZATION
    assert approval_process.sent_for_authorization_by == user
    assert mock_notify.call_args.args[1] == PaymentList.Action.APPROVE.value


def test_approve_rejects_group_in_wrong_status(locked_payment_plan, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(locked_payment_plan).acceptance_process(PaymentList.Action.APPROVE.value, user)
    assert error.value.detail[0] == "Not possible to create APPROVE for Payment Plan within status LOCKED"


@pytest.fixture
def stale_group_in_approval(group_in_approval):
    PaymentPlan.objects.filter(pk=group_in_approval.pk).update(status=PaymentPlan.Status.IN_AUTHORIZATION)
    return group_in_approval


def test_acceptance_process_rejects_stale_group_status(stale_group_in_approval, user):
    assert stale_group_in_approval.status == PaymentPlan.Status.IN_APPROVAL

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(stale_group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user)

    assert error.value.detail[0] == "Not possible to create APPROVE for Payment Plan within status IN_AUTHORIZATION"
    assert PaymentPlan.objects.get(pk=stale_group_in_approval.pk).status == PaymentPlan.Status.IN_AUTHORIZATION
    assert not stale_group_in_approval.approval_process.get().approvals.exists()


@pytest.fixture
def group_in_approval_without_approval_process(cycle):
    return PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.IN_APPROVAL)


def test_approve_rejects_group_without_approval_process(group_in_approval_without_approval_process, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group_in_approval_without_approval_process).acceptance_process(
            PaymentList.Action.APPROVE.value, user
        )
    assert error.value.detail[0] == (
        f"Approval Process object not found for Payment Plan {group_in_approval_without_approval_process.pk}"
    )


@patch("hope.apps.payment.services.payment_list_services.config")
@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_second_approval_by_same_user_rejected(mock_notify, mock_config, group_in_approval, user):
    mock_config.PM_ACCEPTANCE_PROCESS_USER_HAVE_MULTIPLE_APPROVALS = False
    approval_process = group_in_approval.approval_process.get()
    approval_process.approval_number_required = 2
    approval_process.save(update_fields=["approval_number_required"])
    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user)
    assert error.value.detail[0] == "Can't create new APPROVAL. User have already created APPROVAL"


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_reject_returns_group_and_plans_to_locked(mock_notify, group_in_approval, locked_payment_list, user):
    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.REJECT.value, user, "no")

    group_in_approval.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_in_approval.status == PaymentPlan.Status.LOCKED
    assert locked_payment_list.status == PaymentList.Status.LOCKED_FSP
    assert group_in_approval.approval_process.get().approvals.filter(type=Approval.REJECT).exists()
    mock_notify.assert_not_called()


@patch("hope.apps.payment.services.payment_list_services.config")
@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_reject_by_user_who_already_approved_rejected(mock_notify, mock_config, group_in_approval, user):
    mock_config.PM_ACCEPTANCE_PROCESS_USER_HAVE_MULTIPLE_APPROVALS = False
    approval_process = group_in_approval.approval_process.get()
    approval_process.approval_number_required = 2
    approval_process.save(update_fields=["approval_number_required"])
    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.REJECT.value, user)
    assert error.value.detail[0] == "Can't create REJECT. User have already created APPROVAL"


@pytest.fixture
def group_sent_to_vision(group_in_review, locked_payment_list):
    locked_payment_list.refresh_from_db()
    group_in_review.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.WAITING_FOR_CALLBACK.value,
            "vision_id": "VISION-1",
            "fc_numbers": ["FC123"],
        }
    }
    group_in_review.save(update_fields=["internal_data"])
    return group_in_review


@pytest.fixture
def group_sent_to_vision_with_flags_disabled(group_sent_to_vision):
    FlagState.objects.update_or_create(
        name="VISION_INTEGRATION_ACTIVE", condition="boolean", defaults={"value": "False"}
    )
    business_area = group_sent_to_vision.business_area
    business_area.vision_integration_active = False
    business_area.save(update_fields=["vision_integration_active"])
    return group_sent_to_vision


@patch("hope.contrib.vision.tasks.notify_payment_plan_status_to_vision_async_task")
@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_reject_invalidates_vision_attempt_and_tells_vision(
    mock_notify, mock_notify_vision, group_in_review, group_sent_to_vision, user, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(group_in_review).acceptance_process(PaymentList.Action.REJECT.value, user, "no")

    group_sent_to_vision.refresh_from_db()
    assert group_sent_to_vision.status == PaymentPlan.Status.LOCKED
    assert group_sent_to_vision.vision_data["status"] == VisionStatus.NOT_SENT.value
    mock_notify_vision.assert_called_once_with(group_sent_to_vision, str(user.pk), "REJECTED")


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_manual_release_after_vision_flags_are_disabled_invalidates_attempt(
    mock_notify, group_sent_to_vision_with_flags_disabled, locked_payment_list, user
):
    assert group_sent_to_vision_with_flags_disabled.sent_to_vision is True
    assert group_sent_to_vision_with_flags_disabled.vision_managed is False

    PaymentPlanService(group_sent_to_vision_with_flags_disabled).acceptance_process(
        PaymentList.Action.REVIEW.value, user
    )

    group_sent_to_vision_with_flags_disabled.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_sent_to_vision_with_flags_disabled.status == PaymentPlan.Status.ACCEPTED
    assert locked_payment_list.status == PaymentList.Status.ACCEPTED
    assert group_sent_to_vision_with_flags_disabled.vision_data == {"status": VisionStatus.NOT_SENT.value}


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_authorize_moves_group_and_plans_to_in_review(mock_notify, group_in_authorization, locked_payment_list, user):
    PaymentPlanService(group_in_authorization).acceptance_process(PaymentList.Action.AUTHORIZE.value, user)

    group_in_authorization.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_in_authorization.status == PaymentPlan.Status.IN_REVIEW
    assert locked_payment_list.status == PaymentList.Status.IN_REVIEW
    assert group_in_authorization.approval_process.get().sent_for_finance_release_by == user


@patch("hope.contrib.vision.tasks.send_payment_plan_to_vision_async_task")
@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_authorize_queues_one_vision_send_for_group(
    mock_notify,
    mock_send_to_vision,
    group_in_authorization,
    locked_payment_list,
    user,
    django_capture_on_commit_callbacks,
):
    FlagState.objects.get_or_create(name="VISION_INTEGRATION_ACTIVE", condition="boolean", value="True")
    business_area = locked_payment_list.business_area
    business_area.vision_integration_active = True
    business_area.save(update_fields=["vision_integration_active"])

    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(group_in_authorization).acceptance_process(PaymentList.Action.AUTHORIZE.value, user)

    mock_send_to_vision.assert_called_once_with(group_in_authorization, str(user.pk))


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_mark_as_released_moves_group_and_plans_to_accepted(mock_notify, group_in_review, locked_payment_list, user):
    PaymentPlanService(group_in_review).acceptance_process(PaymentList.Action.REVIEW.value, user)

    group_in_review.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_in_review.status == PaymentPlan.Status.ACCEPTED
    assert locked_payment_list.status == PaymentList.Status.ACCEPTED
    assert mock_notify.call_args.args[1] == PaymentList.Action.REVIEW.value


def test_mark_as_released_rejected_when_group_is_vision_managed(group_in_review, locked_payment_list, user):
    FlagState.objects.get_or_create(name="VISION_INTEGRATION_ACTIVE", condition="boolean", value="True")
    business_area = locked_payment_list.business_area
    business_area.vision_integration_active = True
    business_area.save(update_fields=["vision_integration_active"])

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group_in_review).acceptance_process(PaymentList.Action.REVIEW.value, user)
    assert error.value.detail[0] == "Vision-managed Payment Plans are released automatically after FC assignment"


@pytest.fixture
def partially_released_group(group_in_review, locked_payment_list):
    locked_payment_list.status = PaymentList.Status.ACCEPTED
    locked_payment_list.save(update_fields=["status"])
    pending_plan = PaymentListFactory(
        program_cycle=locked_payment_list.program_cycle,
        payment_plan=group_in_review,
        status=PaymentList.Status.IN_REVIEW,
    )
    return group_in_review, pending_plan


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_vision_release_keeps_group_in_review_while_a_plan_is_pending(mock_notify, partially_released_group, user):
    group, _ = partially_released_group
    with pytest.raises(ValidationError, match="Every Payment List must be in review"):
        PaymentPlanService(group).release_from_vision()

    group.refresh_from_db()
    assert group.status == PaymentPlan.Status.IN_REVIEW
    mock_notify.assert_not_called()


@pytest.fixture
def group_with_review_vision_plans(partially_released_group):
    group, pending_plan = partially_released_group
    PaymentList.objects.filter(payment_plan=group).update(status=PaymentList.Status.IN_REVIEW)
    return group


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_vision_release_accepts_group_and_all_review_plans(
    mock_notify, group_with_review_vision_plans, locked_payment_list
):
    result = PaymentPlanService(group_with_review_vision_plans).release_from_vision()

    repeated_result = PaymentPlanService(group_with_review_vision_plans).release_from_vision()

    assert result.status == PaymentPlan.Status.ACCEPTED
    assert repeated_result.status == PaymentPlan.Status.ACCEPTED
    mock_notify.assert_called_once()
    assert mock_notify.call_args.args[:3] == (
        result,
        PaymentList.Action.REVIEW.value,
        str(locked_payment_list.created_by_id),
    )


@pytest.fixture
def gateway_ready_vision_group(group_in_review, locked_payment_list):
    group_in_review.use_payment_gateway = True
    group_in_review.save(update_fields=["use_payment_gateway"])
    PaymentListSplitFactory(payment_list=locked_payment_list, sent_to_payment_gateway=False)
    return group_in_review, locked_payment_list


@pytest.mark.enable_activity_log
@patch("hope.apps.payment.services.payment_list_services.send_to_payment_gateway_async_task")
@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_vision_release_sends_gateway_eligible_list_and_logs_it(
    mock_notify,
    mock_gateway_send,
    gateway_ready_vision_group,
    django_capture_on_commit_callbacks,
):
    group, payment_list = gateway_ready_vision_group

    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(group).release_from_vision()

    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.ACCEPTED
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY
    mock_notify.assert_called_once()
    mock_gateway_send.assert_called_once()
    sent_list, user_id = mock_gateway_send.call_args.args
    assert sent_list.pk == payment_list.pk
    assert user_id == str(payment_list.created_by_id)
    log = LogEntry.objects.get(object_id=payment_list.pk, changes__has_key="background_action_status")
    assert log.changes["background_action_status"] == {
        "from": None,
        "to": PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY,
    }
    assert log.user == payment_list.created_by


@pytest.mark.enable_activity_log
@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_approve_logs_event_on_group(mock_notify, group_in_approval, user):
    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, user, "fine")

    log = LogEntry.objects.get(
        content_type=ContentType.objects.get_for_model(PaymentPlan),
        object_id=group_in_approval.pk,
        changes__has_key="acceptance_process",
    )
    assert log.user == user
    assert log.changes["acceptance_process"] == {"from": None, "to": Approval.APPROVAL}
    assert log.changes["comment"] == {"from": None, "to": "fine"}


@pytest.fixture
def accepted_group(group_in_review, user):
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"):
        PaymentPlanService(group_in_review).acceptance_process(PaymentList.Action.REVIEW.value, user)
    group_in_review.refresh_from_db()
    group_in_review.exchange_rate = Decimal("2.00000000")
    group_in_review.exchange_rate_last_changed_on = date.today()
    group_in_review.custom_exchange_rate = False
    group_in_review.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on", "custom_exchange_rate"])
    return group_in_review


@pytest.fixture
def delivered_payment(locked_payment_list):
    return PaymentFactory(parent=locked_payment_list, status=Payment.STATUS_DISTRIBUTION_SUCCESS)


@pytest.fixture
def finished_group(accepted_group, delivered_payment):
    PaymentPlanService(accepted_group).sync_finished()
    accepted_group.refresh_from_db()
    return accepted_group


@pytest.fixture
def ready_group(finished_group, user):
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"):
        PaymentPlanService(finished_group).ready_for_closure(user)
    finished_group.refresh_from_db()
    return finished_group


def test_sync_finished_moves_group_and_plans_when_every_payment_is_reconciled(
    accepted_group, locked_payment_list, delivered_payment
):
    PaymentPlanService(accepted_group).sync_finished()

    accepted_group.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert accepted_group.status == PaymentPlan.Status.FINISHED
    assert locked_payment_list.status == PaymentList.Status.FINISHED


def test_sync_finished_waits_for_every_payment_in_the_group(
    cycle, accepted_group, locked_payment_list, delivered_payment, delivery_mechanism
):
    second_payment_list = PaymentListFactory(
        program_cycle=cycle,
        payment_plan=accepted_group,
        status=PaymentList.Status.ACCEPTED,
        delivery_mechanism=delivery_mechanism,
    )
    PaymentFactory(parent=second_payment_list, status=Payment.STATUS_PENDING)

    PaymentPlanService(accepted_group).sync_finished()

    accepted_group.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert accepted_group.status == PaymentPlan.Status.ACCEPTED
    assert locked_payment_list.status == PaymentList.Status.ACCEPTED


def test_sync_finished_reopens_group_and_plans_when_a_payment_is_pending_again(
    finished_group, locked_payment_list, delivered_payment
):
    delivered_payment.status = Payment.STATUS_PENDING
    delivered_payment.save(update_fields=["status"])

    PaymentPlanService(finished_group).sync_finished()

    finished_group.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert finished_group.status == PaymentPlan.Status.ACCEPTED
    assert locked_payment_list.status == PaymentList.Status.ACCEPTED


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_ready_for_closure_moves_group_and_plans(mock_notify, finished_group, locked_payment_list, user):
    PaymentPlanService(finished_group).ready_for_closure(user)

    finished_group.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert finished_group.status == PaymentPlan.Status.READY_FOR_CLOSURE
    assert locked_payment_list.status == PaymentList.Status.READY_FOR_CLOSURE
    mock_notify.assert_called_once()
    assert mock_notify.call_args.args[1] == PaymentList.Action.MARK_READY_FOR_CLOSURE.value


def test_ready_for_closure_rejects_group_not_finished(accepted_group, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(accepted_group).ready_for_closure(user)
    assert error.value.detail[0] == "Mark as Ready for Closure is possible only within Status FINISHED"


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_back_to_finished_moves_group_and_plans(mock_notify, ready_group, locked_payment_list, user):
    PaymentPlanService(ready_group).send_back_to_finished(user)

    ready_group.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert ready_group.status == PaymentPlan.Status.FINISHED
    assert locked_payment_list.status == PaymentList.Status.FINISHED
    assert mock_notify.call_args.args[1] == PaymentList.Action.SEND_BACK_TO_FINISHED.value


def test_send_back_to_finished_rejects_group_not_ready_for_closure(finished_group, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(finished_group).send_back_to_finished(user)
    assert error.value.detail[0] == "Send Back is possible only within Status READY_FOR_CLOSURE"


def test_close_rejects_group_not_ready_for_closure(finished_group, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(finished_group).close("all paid", user)
    assert error.value.detail[0] == "Close Payment Plan is possible only within Status READY_FOR_CLOSURE"


def test_close_requires_comment_when_no_plan_was_verified(ready_group, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(ready_group).close(None, user)
    assert error.value.detail[0] == "Closure comment is required when no payment verification was carried out."


def test_close_with_comment_closes_group_and_plans(ready_group, locked_payment_list, user):
    PaymentPlanService(ready_group).close("all paid", user)

    ready_group.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert ready_group.status == PaymentPlan.Status.CLOSED
    assert ready_group.closure_comment == "all paid"
    assert ready_group.closed_by == user
    assert locked_payment_list.status == PaymentList.Status.CLOSED


def test_close_without_comment_allowed_when_every_plan_was_verified(ready_group, locked_payment_list, user):
    PaymentVerificationPlanFactory(payment_list=locked_payment_list, responded_count=1)

    PaymentPlanService(ready_group).close(None, user)

    ready_group.refresh_from_db()
    assert ready_group.status == PaymentPlan.Status.CLOSED


@pytest.fixture
def ready_group_sent_to_vision(ready_group):
    ready_group.internal_data = {"vision": {"sent": True, "vision_id": "V12345"}}
    ready_group.save(update_fields=["internal_data"])
    return ready_group


@patch("hope.contrib.vision.tasks.notify_payment_plan_closure_to_vision_async_task")
def test_close_queues_vision_closure_notification_when_group_was_sent_to_vision(
    mock_notify_vision_closure, ready_group_sent_to_vision, user, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(ready_group_sent_to_vision).close("all paid", user)

    ready_group_sent_to_vision.refresh_from_db()
    assert ready_group_sent_to_vision.status == PaymentPlan.Status.CLOSED
    mock_notify_vision_closure.assert_called_once_with(ready_group_sent_to_vision, str(user.pk))


@patch("hope.contrib.vision.tasks.notify_payment_plan_closure_to_vision_async_task")
def test_close_does_not_queue_vision_closure_notification_when_group_was_not_sent_to_vision(
    mock_notify_vision_closure, ready_group, user, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(ready_group).close("all paid", user)

    ready_group.refresh_from_db()
    assert ready_group.status == PaymentPlan.Status.CLOSED
    mock_notify_vision_closure.assert_not_called()


def test_abort_moves_group_and_plans(group_in_approval, locked_payment_list, user):
    version_before_abort = group_in_approval.version

    PaymentPlanService(group_in_approval).abort("wrong amounts", user)

    group_in_approval.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_in_approval.status == PaymentPlan.Status.ABORTED
    assert group_in_approval.version != version_before_abort
    assert group_in_approval.abort_comment == "wrong amounts"
    assert locked_payment_list.status == PaymentList.Status.ABORTED


@patch("hope.contrib.vision.tasks.notify_payment_plan_status_to_vision_async_task")
def test_abort_invalidates_vision_attempt_and_notifies_vision(
    mock_notify_vision, group_sent_to_vision, locked_payment_list, user, django_capture_on_commit_callbacks
):
    assert group_sent_to_vision.sent_to_vision is True

    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(group_sent_to_vision).abort("stop", user)
        mock_notify_vision.assert_not_called()

    group_sent_to_vision.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_sent_to_vision.status == PaymentPlan.Status.ABORTED
    assert locked_payment_list.status == PaymentList.Status.ABORTED
    assert group_sent_to_vision.vision_data == {"status": VisionStatus.NOT_SENT.value}
    mock_notify_vision.assert_called_once_with(group_sent_to_vision, str(user.pk), "ABORTED")


def test_abort_rejects_open_group(open_group, locked_payment_list, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(open_group).abort(None, user)
    assert error.value.detail[0] == "Abort Payment Plan is not possible within Status OPEN"


@patch("hope.apps.payment.services.payment_list_services.payment_list_refresh_payees_async_task")
def test_reactivate_abort_keeps_group_rebuilding_while_its_plans_refresh_payees(
    mock_refresh, group_in_approval, locked_payment_list, user, django_capture_on_commit_callbacks
):
    PaymentPlanService(group_in_approval).abort(None, user)

    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(group_in_approval).reactivate_abort(str(user.pk))

    group_in_approval.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert group_in_approval.status == PaymentPlan.Status.ABORTED
    assert group_in_approval.background_action_status == PaymentPlan.BackgroundActionStatus.REBUILDING
    assert locked_payment_list.status == PaymentList.Status.ABORTED
    assert locked_payment_list.background_action_status == PaymentList.BackgroundActionStatus.REBUILDING
    mock_refresh.assert_called_once_with(locked_payment_list, str(user.pk))


@pytest.fixture
def aborted_group_with_top_up_plan(cycle):
    group = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.ABORTED)
    PaymentListFactory(
        program_cycle=cycle,
        payment_plan=group,
        plan_type=PaymentList.PlanType.TOP_UP,
        status=PaymentList.Status.ABORTED,
    )
    return group


def test_reactivate_abort_opens_group_when_no_plan_refreshes_payees(aborted_group_with_top_up_plan, user):
    PaymentPlanService(aborted_group_with_top_up_plan).reactivate_abort(str(user.pk))

    aborted_group_with_top_up_plan.refresh_from_db()
    assert aborted_group_with_top_up_plan.status == PaymentPlan.Status.OPEN
    assert aborted_group_with_top_up_plan.background_action_status is None
    assert aborted_group_with_top_up_plan.payment_lists.get().status == PaymentList.Status.OPEN


@pytest.fixture
def rebuilding_group(cycle):
    return PaymentPlanFactory(
        cycle=cycle,
        status=PaymentPlan.Status.ABORTED,
        background_action_status=PaymentPlan.BackgroundActionStatus.REBUILDING,
    )


def test_reactivate_abort_rejects_group_still_rebuilding(rebuilding_group, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(rebuilding_group).reactivate_abort(str(user.pk))
    assert error.value.detail[0] == "Another background action is already in progress."


@pytest.fixture
def rebuild_error_group(cycle):
    return PaymentPlanFactory(
        cycle=cycle,
        status=PaymentPlan.Status.ABORTED,
        background_action_status=PaymentPlan.BackgroundActionStatus.REBUILD_ERROR,
    )


@pytest.fixture
def failed_rebuild_plan(cycle, rebuild_error_group):
    return PaymentListFactory(
        program_cycle=cycle,
        payment_plan=rebuild_error_group,
        status=PaymentList.Status.ABORTED,
        background_action_status=PaymentList.BackgroundActionStatus.REBUILD_ERROR,
    )


@pytest.fixture
def still_rebuilding_plan(cycle, rebuild_error_group):
    return PaymentListFactory(
        program_cycle=cycle,
        payment_plan=rebuild_error_group,
        status=PaymentList.Status.ABORTED,
        background_action_status=PaymentList.BackgroundActionStatus.REBUILDING,
    )


@patch("hope.apps.payment.services.payment_list_services.payment_list_refresh_payees_async_task")
def test_reactivate_abort_after_rebuild_error_retries_only_the_failed_plan(
    mock_refresh,
    rebuild_error_group,
    failed_rebuild_plan,
    still_rebuilding_plan,
    user,
    django_capture_on_commit_callbacks,
):
    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(rebuild_error_group).reactivate_abort(str(user.pk))

    rebuild_error_group.refresh_from_db()
    failed_rebuild_plan.refresh_from_db()
    assert rebuild_error_group.background_action_status == PaymentPlan.BackgroundActionStatus.REBUILDING
    assert failed_rebuild_plan.background_action_status == PaymentList.BackgroundActionStatus.REBUILDING
    mock_refresh.assert_called_once_with(failed_rebuild_plan, str(user.pk))


def test_mark_rebuild_error_marks_rebuilding_group(rebuilding_group, user):
    PaymentPlanService.mark_rebuild_error(rebuilding_group.pk, str(user.pk))

    rebuilding_group.refresh_from_db()
    assert rebuilding_group.status == PaymentPlan.Status.ABORTED
    assert rebuilding_group.background_action_status == PaymentPlan.BackgroundActionStatus.REBUILD_ERROR


def test_mark_rebuild_error_leaves_group_that_is_not_rebuilding(open_group, user):
    PaymentPlanService.mark_rebuild_error(open_group.pk, str(user.pk))

    open_group.refresh_from_db()
    assert open_group.background_action_status is None


def test_reactivate_abort_rejects_group_not_aborted(group_in_approval, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group_in_approval).reactivate_abort(str(user.pk))
    assert error.value.detail[0] == "Reactivate Aborted Payment Plan is possible only within Status ABORTED"


@pytest.fixture
def failed_payment(locked_payment_list):
    return PaymentFactory(parent=locked_payment_list, status=Payment.STATUS_ERROR)


@pytest.fixture
def in_approval_group_with_failed_payment(open_group, failed_payment):
    open_group.status = PaymentPlan.Status.IN_APPROVAL
    open_group.save(update_fields=["status"])
    return open_group


def test_create_follow_up_rejected_before_source_group_is_accepted(
    in_approval_group_with_failed_payment, user, django_assert_num_queries
):
    group = in_approval_group_with_failed_payment
    with django_assert_num_queries(0):
        eligible_payment_lists = group.payment_lists_qualifying_for_linked_payment_plan(PaymentList.PlanType.FOLLOW_UP)
    assert eligible_payment_lists == []

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(group).create_linked_payment_plan(
            PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
        )

    assert (
        error.value.detail[0]
        == "A Follow Up can only be created from an Accepted or Finished payment plan, got IN_APPROVAL"
    )
    assert not group.linked_payment_plans.exists()


@pytest.fixture
def follow_up_group(accepted_group, failed_payment, user):
    return PaymentPlanService(accepted_group).create_linked_payment_plan(
        PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
    )


def test_create_follow_up_creates_linked_group_from_source(
    accepted_group, follow_up_group, financial_service_provider, currency
):
    assert follow_up_group.plan_type == PaymentList.PlanType.FOLLOW_UP
    assert follow_up_group.source_payment_plan == accepted_group
    assert follow_up_group.status == PaymentPlan.Status.OPEN
    assert follow_up_group.cycle == accepted_group.cycle
    assert follow_up_group.financial_service_provider == financial_service_provider
    assert follow_up_group.currency == currency
    assert follow_up_group.exchange_rate is not None
    assert follow_up_group.exchange_rate_last_changed_on == date.today()
    assert follow_up_group.custom_exchange_rate is False
    assert follow_up_group.name == f"{accepted_group.name} Follow Up 1"


@pytest.fixture
def accepted_group_with_custom_rate(accepted_group, user):
    accepted_group.custom_exchange_rate = True
    accepted_group.custom_exchange_rate_set_by = user
    accepted_group.save(update_fields=["custom_exchange_rate", "custom_exchange_rate_set_by"])
    return accepted_group


def test_create_follow_up_defaults_to_un_when_source_uses_custom_rate(
    accepted_group_with_custom_rate, failed_payment, user
):
    follow_up_group = PaymentPlanService(accepted_group_with_custom_rate).create_linked_payment_plan(
        PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
    )

    assert follow_up_group.exchange_rate is not None
    assert follow_up_group.exchange_rate_last_changed_on == date.today()
    assert follow_up_group.custom_exchange_rate is False
    assert follow_up_group.custom_exchange_rate_set_by is None


def test_create_follow_up_puts_one_child_per_source_plan_in_linked_group(follow_up_group, locked_payment_list):
    child_plan = follow_up_group.payment_lists.get()

    assert child_plan.plan_type == PaymentList.PlanType.FOLLOW_UP
    assert child_plan.source_payment_list == locked_payment_list
    assert child_plan.status == PaymentList.Status.OPEN


def test_create_second_follow_up_numbers_the_name(accepted_group, follow_up_group, user):
    second_follow_up_group = PaymentPlanService(accepted_group).create_linked_payment_plan(
        PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
    )

    assert second_follow_up_group.name == f"{accepted_group.name} Follow Up 2"


@pytest.fixture
def group_named_like_next_follow_up(cycle, accepted_group):
    return PaymentPlanFactory(cycle=cycle, name=f"{accepted_group.name} Follow Up 1")


def test_create_follow_up_takes_the_next_number_when_its_name_is_taken_in_the_cycle(
    accepted_group, failed_payment, group_named_like_next_follow_up, user
):
    follow_up_group = PaymentPlanService(accepted_group).create_linked_payment_plan(
        PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
    )

    assert follow_up_group.name == f"{accepted_group.name} Follow Up 2"


@pytest.fixture(
    params=(
        PaymentList.PlanType.FOLLOW_UP,
        PaymentList.PlanType.TOP_UP,
        PaymentList.PlanType.TOP_UP_AMENDMENT,
    ),
    ids=("follow-up", "top-up", "top-up-amendment"),
)
def long_named_source_with_collision(request, cycle):
    source = PaymentPlanFactory(cycle=cycle, name="X" * 255)
    suffix = f" {request.param.label} 1"
    PaymentPlanFactory(cycle=cycle, name=f"{source.name[: 255 - len(suffix)]}{suffix}")
    return source, request.param


def test_linked_payment_plan_name_fits_the_column_and_skips_a_collision(
    long_named_source_with_collision, django_assert_num_queries
):
    source, plan_type = long_named_source_with_collision

    with django_assert_num_queries(3):
        name = PaymentPlanService._linked_payment_plan_name(source, plan_type)

    suffix = f" {plan_type.label} 2"
    assert name == f"{source.name[: 255 - len(suffix)]}{suffix}"
    assert len(name) == 255


@pytest.fixture
def second_follow_up_left_after_the_first_was_deleted(cycle, accepted_group):
    return PaymentPlanFactory(
        cycle=cycle,
        name=f"{accepted_group.name} Follow Up 2",
        plan_type=PaymentList.PlanType.FOLLOW_UP,
        source_payment_plan=accepted_group,
    )


def test_create_follow_up_after_an_earlier_one_was_deleted_takes_the_next_free_number(
    accepted_group, failed_payment, second_follow_up_left_after_the_first_was_deleted, user
):
    follow_up_group = PaymentPlanService(accepted_group).create_linked_payment_plan(
        PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
    )

    assert follow_up_group.name == f"{accepted_group.name} Follow Up 3"


def test_create_follow_up_rejected_without_unsuccessful_payments(accepted_group, delivered_payment, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(accepted_group).create_linked_payment_plan(
            PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
        )
    assert error.value.detail[0] == "No Payment List in this payment plan qualifies for a Follow Up."


def test_create_follow_up_rejected_from_follow_up_group(follow_up_group, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(follow_up_group).create_linked_payment_plan(
            PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
        )
    assert error.value.detail[0] == "A Follow Up cannot be created from a Follow Up payment plan."


def test_create_top_up_rejected_from_locked_group(locked_payment_plan, user):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(locked_payment_plan).create_linked_payment_plan(
            PaymentList.PlanType.TOP_UP, user, date(2099, 1, 1), date(2099, 12, 31), Decimal("10.00")
        )
    assert error.value.detail[0] == "A Top Up can only be created from an Accepted or Finished payment plan, got LOCKED"


@pytest.fixture
def second_accepted_payment_list(cycle, accepted_group, financial_service_provider, delivery_mechanism):
    return PaymentListFactory(
        name="Second Plan",
        program_cycle=cycle,
        payment_plan=accepted_group,
        status=PaymentList.Status.ACCEPTED,
        delivery_mechanism=delivery_mechanism,
    )


@pytest.fixture
def second_plan_payment(second_accepted_payment_list):
    return PaymentFactory(parent=second_accepted_payment_list, status=Payment.STATUS_DISTRIBUTION_SUCCESS)


def test_create_top_up_from_amount_file_only_creates_children_for_funded_plans(
    accepted_group, locked_payment_list, delivered_payment, second_plan_payment, user
):
    top_up_group = PaymentPlanService(accepted_group).create_linked_payment_plan(
        PaymentList.PlanType.TOP_UP,
        user,
        date(2099, 1, 1),
        date(2099, 12, 31),
        {delivered_payment.unicef_id: Decimal("40.00")},
    )

    child_plan = top_up_group.payment_lists.get()
    assert child_plan.source_payment_list == locked_payment_list


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=2.0)
def test_create_top_up_with_fixed_amount_creates_child_for_every_eligible_plan(
    mock_unore_rate, accepted_group, delivered_payment, second_plan_payment, user
):
    top_up_group = PaymentPlanService(accepted_group).create_linked_payment_plan(
        PaymentList.PlanType.TOP_UP, user, date(2099, 1, 1), date(2099, 12, 31), Decimal("10.00")
    )

    assert top_up_group.payment_lists.count() == 2
    assert top_up_group.exchange_rate == Decimal("2.00000000")
    assert top_up_group.exchange_rate_last_changed_on == date.today()
    child_rates = list(
        top_up_group.payment_lists.order_by().values_list("payment_plan__exchange_rate", flat=True).distinct()
    )
    assert child_rates == [Decimal(2)]
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=None)
def test_create_top_up_rejects_unavailable_rate(mock_unore_rate, accepted_group, delivered_payment, user):
    with pytest.raises(ValidationError, match="The UN exchange rate is unavailable"):
        PaymentPlanService(accepted_group).create_linked_payment_plan(
            PaymentList.PlanType.TOP_UP, user, date(2099, 1, 1), date(2099, 12, 31), Decimal("10.00")
        )

    assert not accepted_group.linked_payment_plans.filter(plan_type=PaymentList.PlanType.TOP_UP).exists()
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=0.0)
def test_create_top_up_rejects_nonpositive_rate(mock_unore_rate, accepted_group, delivered_payment, user):
    with pytest.raises(ValidationError, match="A positive UN exchange rate is required"):
        PaymentPlanService(accepted_group).create_linked_payment_plan(
            PaymentList.PlanType.TOP_UP, user, date(2099, 1, 1), date(2099, 12, 31), Decimal("10.00")
        )

    assert not accepted_group.linked_payment_plans.filter(plan_type=PaymentList.PlanType.TOP_UP).exists()
    mock_unore_rate.assert_called_once()


def test_linked_group_rejects_currency_change(follow_up_group):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(follow_up_group).assign_currency(CurrencyFactory(code="EUR", name="Euro"))
    assert (
        error.value.detail[0]
        == "Currency of a Follow-Up / Top-Up / Amendment payment plan is taken from its source payment plan."
    )


def test_linked_group_rejects_new_target_population(follow_up_group):
    with pytest.raises(ValidationError) as error:
        PaymentListService._validate_payment_plan_accepts_new_payment_lists(follow_up_group)
    assert error.value.detail[0] == (
        "Adding Target Population to a Follow-Up / Top-Up / Amendment Payment Plan is not possible"
    )


@pytest.fixture
def accepted_top_up_group(cycle, accepted_group, currency):
    return PaymentPlanFactory(
        cycle=cycle,
        plan_type=PaymentList.PlanType.TOP_UP,
        source_payment_plan=accepted_group,
        status=PaymentPlan.Status.ACCEPTED,
        currency=currency,
    )


@pytest.fixture
def accepted_top_up_plan(cycle, accepted_top_up_group, locked_payment_list, delivery_mechanism):
    return PaymentListFactory(
        program_cycle=cycle,
        payment_plan=accepted_top_up_group,
        plan_type=PaymentList.PlanType.TOP_UP,
        source_payment_list=locked_payment_list,
        status=PaymentList.Status.ACCEPTED,
        delivery_mechanism=delivery_mechanism,
    )


def test_sync_finished_moves_top_up_group_with_its_top_up_plans(accepted_top_up_group, accepted_top_up_plan):
    PaymentFactory(parent=accepted_top_up_plan, status=Payment.STATUS_DISTRIBUTION_SUCCESS)

    PaymentPlanService(accepted_top_up_group).sync_finished()

    accepted_top_up_group.refresh_from_db()
    accepted_top_up_plan.refresh_from_db()
    assert accepted_top_up_group.status == PaymentPlan.Status.FINISHED
    assert accepted_top_up_plan.status == PaymentList.Status.FINISHED


def test_split_splits_every_plan_in_the_group_the_same_way(
    accepted_group, locked_payment_list, delivered_payment, second_accepted_payment_list, second_plan_payment
):
    PaymentPlanService(accepted_group).split(PaymentListSplit.SplitType.BY_COLLECTOR)

    assert list(locked_payment_list.splits.values_list("split_type", flat=True)) == [
        PaymentListSplit.SplitType.BY_COLLECTOR
    ]
    assert list(second_accepted_payment_list.splits.values_list("split_type", flat=True)) == [
        PaymentListSplit.SplitType.BY_COLLECTOR
    ]


@pytest.fixture
def five_payments_on_first_plan(locked_payment_list):
    return PaymentFactory.create_batch(5, parent=locked_payment_list, status=Payment.STATUS_DISTRIBUTION_SUCCESS)


@pytest.fixture
def twelve_payments_on_second_plan(second_accepted_payment_list):
    return PaymentFactory.create_batch(
        12, parent=second_accepted_payment_list, status=Payment.STATUS_DISTRIBUTION_SUCCESS
    )


def test_split_by_records_makes_one_part_of_a_plan_smaller_than_the_chunk(
    accepted_group,
    locked_payment_list,
    five_payments_on_first_plan,
    second_accepted_payment_list,
    twelve_payments_on_second_plan,
):
    PaymentPlanService(accepted_group).split(PaymentListSplit.SplitType.BY_RECORDS, payments_no=10)

    first_plan_parts = locked_payment_list.splits.order_by("order")
    second_plan_parts = second_accepted_payment_list.splits.order_by("order")
    assert first_plan_parts.count() == 1
    assert first_plan_parts.get().split_payment_items.count() == 5
    assert second_plan_parts.count() == 2
    assert second_plan_parts[0].split_payment_items.count() == 10
    assert second_plan_parts[1].split_payment_items.count() == 2


def test_split_by_records_below_minimum_names_the_plan(accepted_group, locked_payment_list, delivered_payment):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(accepted_group).split(PaymentListSplit.SplitType.BY_RECORDS, payments_no=5)
    assert error.value.detail[0] == (f"{locked_payment_list.unicef_id}: Payment Parts number should be at least 10")


def test_split_removes_the_group_export_file(accepted_group, locked_payment_list, delivered_payment):
    accepted_group.export_file_delivery = FileTempFactory()
    accepted_group.save(update_fields=["export_file_delivery"])

    PaymentPlanService(accepted_group).split(PaymentListSplit.SplitType.NO_SPLIT)

    accepted_group.refresh_from_db()
    assert accepted_group.export_file_delivery is None


def test_split_rejects_group_not_accepted(locked_payment_plan):
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(locked_payment_plan).split(PaymentListSplit.SplitType.NO_SPLIT)
    assert error.value.detail[0] == "Split is possible only within Status ACCEPTED"


def test_split_rejects_group_already_sent_to_payment_gateway(accepted_group, locked_payment_list, delivered_payment):
    PaymentListSplitFactory(payment_list=locked_payment_list, sent_to_payment_gateway=True)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(accepted_group).split(PaymentListSplit.SplitType.NO_SPLIT)
    assert error.value.detail[0] == "Payment Plan is already sent to payment gateway"


def test_can_split_is_true_for_accepted_group_not_sent_to_payment_gateway(accepted_group):
    assert accepted_group.can_split is True


def test_can_split_is_false_once_a_split_was_sent_to_payment_gateway(accepted_group, locked_payment_list):
    PaymentListSplitFactory(payment_list=locked_payment_list, sent_to_payment_gateway=True)

    assert accepted_group.can_split is False


@pytest.fixture
def approver():
    return UserFactory(
        first_name="Jan", last_name="Kowalski", email="jan.kowalski@example.com", job_title="Stored Title"
    )


@pytest.fixture
def ad_user_lookup(settings: Any) -> Generator[Any, None, None]:
    settings.AZURE_CLIENT_ID = "client-id"
    settings.AZURE_CLIENT_SECRET = "client-secret"
    with requests_mock_lib.Mocker() as adapter:
        adapter.post(settings.AZURE_TOKEN_URL, json={"access_token": "token"})
        yield adapter.get(
            "https://graph.microsoft.com/v1.0/users/", json={"value": [{"jobTitle": "Programme Officer"}]}
        )


@pytest.fixture
def ad_token_failure(settings: Any) -> Generator[requests_mock_lib.Mocker, None, None]:
    settings.AZURE_CLIENT_ID = "client-id"
    settings.AZURE_CLIENT_SECRET = "client-secret"
    with requests_mock_lib.Mocker() as adapter:
        adapter.post(settings.AZURE_TOKEN_URL, status_code=500, text="fail")
        yield adapter


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_for_approval_stores_the_sender_name_and_ad_job_title(
    mock_notify, locked_payment_plan, approver, ad_user_lookup
):
    PaymentPlanService(locked_payment_plan).send_for_approval(approver)

    approval_process = locked_payment_plan.approval_process.get()
    assert approval_process.sent_for_approval_by == approver
    assert approval_process.sent_for_approval_by_name == "Jan Kowalski"
    assert approval_process.sent_for_approval_by_job_title == "Programme Officer"
    assert approval_process.sent_for_approval_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_ready_for_closure_stores_the_sender_name_ad_job_title_and_date_with_one_lookup(
    mock_notify, finished_group, locked_payment_list, approver, ad_user_lookup
):
    with freeze_time("2030-05-06 10:30:00"):
        PaymentPlanService(finished_group).ready_for_closure(approver)

    approval_process = finished_group.approval_process.get()
    assert approval_process.sent_for_closure_by == approver
    assert approval_process.sent_for_closure_by_name == "Jan Kowalski"
    assert approval_process.sent_for_closure_by_job_title == "Programme Officer"
    assert approval_process.sent_for_closure_by_job_title_source == "AD"
    assert approval_process.sent_for_closure_date == datetime(2030, 5, 6, 10, 30, tzinfo=UTC)
    assert ad_user_lookup.call_count == 1


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_ready_for_closure_with_ad_unavailable_stores_the_job_title_from_the_user_record(
    mock_notify, finished_group, locked_payment_list, approver, ad_token_failure
):
    PaymentPlanService(finished_group).ready_for_closure(approver)

    finished_group.refresh_from_db()
    approval_process = finished_group.approval_process.get()
    assert finished_group.status == PaymentPlan.Status.READY_FOR_CLOSURE
    assert approval_process.sent_for_closure_by_name == "Jan Kowalski"
    assert approval_process.sent_for_closure_by_job_title == "Stored Title"
    assert approval_process.sent_for_closure_by_job_title_source == "USER_RECORD"


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_ready_for_closure_stores_the_sender_only_on_the_newest_approval_process(
    mock_notify, finished_group, older_approval_process, locked_payment_list, approver
):
    PaymentPlanService(finished_group).ready_for_closure(approver)

    older_approval_process.refresh_from_db()
    assert finished_group.approval_process.first().sent_for_closure_by == approver
    assert older_approval_process.sent_for_closure_by is None
    assert older_approval_process.sent_for_closure_date is None


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_send_back_to_finished_clears_the_closure_sender(mock_notify, ready_group, locked_payment_list, user):
    PaymentPlanService(ready_group).send_back_to_finished(user)

    approval_process = ready_group.approval_process.get()
    assert approval_process.sent_for_closure_by is None
    assert approval_process.sent_for_closure_by_name == ""
    assert approval_process.sent_for_closure_by_job_title == ""
    assert approval_process.sent_for_closure_by_job_title_source == ""
    assert approval_process.sent_for_closure_date is None


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_ready_for_closure_after_send_back_stores_the_new_sender(
    mock_notify, ready_group, locked_payment_list, user, approver
):
    PaymentPlanService(ready_group).send_back_to_finished(user)
    PaymentPlanService(ready_group).ready_for_closure(approver)

    approval_process = ready_group.approval_process.get()
    assert approval_process.sent_for_closure_by == approver
    assert approval_process.sent_for_closure_by_name == "Jan Kowalski"


def test_close_by_another_user_keeps_the_closure_sender(ready_group, locked_payment_list, user, approver):
    PaymentPlanService(ready_group).close("all paid", approver)

    ready_group.refresh_from_db()
    assert ready_group.closed_by == approver
    assert ready_group.approval_process.get().sent_for_closure_by == user


def test_close_stores_the_closer_name_and_ad_job_title_on_the_plan_and_its_lists_with_one_lookup(
    ready_group, locked_payment_list, approver, ad_user_lookup
):
    PaymentPlanService(ready_group).close("all paid", approver)

    ready_group.refresh_from_db()
    locked_payment_list.refresh_from_db()
    assert ready_group.closed_by == approver
    assert ready_group.closed_by_name == "Jan Kowalski"
    assert ready_group.closed_by_job_title == "Programme Officer"
    assert ready_group.closed_by_job_title_source == "AD"
    assert locked_payment_list.closed_by_name == "Jan Kowalski"
    assert locked_payment_list.closed_by_job_title == "Programme Officer"
    assert locked_payment_list.closed_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


def test_close_with_ad_unavailable_closes_the_plan_with_the_stored_job_title(
    ready_group, locked_payment_list, approver, ad_token_failure
):
    PaymentPlanService(ready_group).close("all paid", approver)

    ready_group.refresh_from_db()
    assert ready_group.status == PaymentPlan.Status.CLOSED
    assert ready_group.closed_by_name == "Jan Kowalski"
    assert ready_group.closed_by_job_title == "Stored Title"
    assert ready_group.closed_by_job_title_source == "USER_RECORD"


@pytest.mark.parametrize(
    ("plan_fixture", "action", "approval_type"),
    [
        pytest.param("group_in_approval", PaymentList.Action.APPROVE.value, Approval.APPROVAL, id="approve"),
        pytest.param(
            "group_in_authorization", PaymentList.Action.AUTHORIZE.value, Approval.AUTHORIZATION, id="authorize"
        ),
        pytest.param("group_in_review", PaymentList.Action.REVIEW.value, Approval.FINANCE_RELEASE, id="release"),
        pytest.param("group_in_approval", PaymentList.Action.REJECT.value, Approval.REJECT, id="reject"),
    ],
)
@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_acceptance_process_stores_the_approver_name_and_ad_job_title(
    mock_notify, request, plan_fixture, action, approval_type, locked_payment_list, approver
):
    payment_plan = request.getfixturevalue(plan_fixture)
    request.getfixturevalue("ad_user_lookup")

    PaymentPlanService(payment_plan).acceptance_process(action, approver)

    approval = payment_plan.approval_process.get().approvals.get(type=approval_type, created_by=approver)
    assert approval.created_by_name == "Jan Kowalski"
    assert approval.created_by_job_title == "Programme Officer"
    assert approval.created_by_job_title_source == "AD"


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_approve_reaching_required_number_stores_the_authorization_sender_with_one_lookup(
    mock_notify, group_in_approval, locked_payment_list, approver, ad_user_lookup
):
    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, approver)

    approval_process = group_in_approval.approval_process.get()
    assert approval_process.sent_for_authorization_by == approver
    assert approval_process.sent_for_authorization_by_name == "Jan Kowalski"
    assert approval_process.sent_for_authorization_by_job_title == "Programme Officer"
    assert approval_process.sent_for_authorization_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_authorize_reaching_required_number_stores_the_release_sender_with_one_lookup(
    mock_notify, group_in_authorization, locked_payment_list, approver, ad_user_lookup
):
    PaymentPlanService(group_in_authorization).acceptance_process(PaymentList.Action.AUTHORIZE.value, approver)

    approval_process = group_in_authorization.approval_process.get()
    assert approval_process.sent_for_finance_release_by == approver
    assert approval_process.sent_for_finance_release_by_name == "Jan Kowalski"
    assert approval_process.sent_for_finance_release_by_job_title == "Programme Officer"
    assert approval_process.sent_for_finance_release_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_approve_with_ad_unavailable_succeeds_with_the_stored_job_title(
    mock_notify, group_in_approval, locked_payment_list, approver, ad_token_failure
):
    PaymentPlanService(group_in_approval).acceptance_process(PaymentList.Action.APPROVE.value, approver)

    group_in_approval.refresh_from_db()
    approval_process = group_in_approval.approval_process.get()
    approval = approval_process.approvals.get(type=Approval.APPROVAL)
    assert group_in_approval.status == PaymentPlan.Status.IN_AUTHORIZATION
    assert approval.created_by_name == "Jan Kowalski"
    assert approval.created_by_job_title == "Stored Title"
    assert approval.created_by_job_title_source == "USER_RECORD"
    assert approval_process.sent_for_authorization_by_job_title == "Stored Title"
    assert approval_process.sent_for_authorization_by_job_title_source == "USER_RECORD"


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_vision_release_stores_the_given_release_actor_snapshot(mock_notify, group_with_review_vision_plans):
    snapshot = ActorSnapshot(name="Vision Creator", job_title="Finance Officer", job_title_source="AD")

    PaymentPlanService(group_with_review_vision_plans).release_from_vision(snapshot)

    approval = group_with_review_vision_plans.approval_process.get().approvals.get(type=Approval.FINANCE_RELEASE)
    assert approval.created_by_name == "Vision Creator"
    assert approval.created_by_job_title == "Finance Officer"
    assert approval.created_by_job_title_source == "AD"


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
def test_vision_release_without_a_snapshot_looks_up_the_first_list_creator(
    mock_notify, group_with_review_vision_plans, locked_payment_list, ad_user_lookup
):
    PaymentPlanService(group_with_review_vision_plans).release_from_vision()

    approval = group_with_review_vision_plans.approval_process.get().approvals.get(type=Approval.FINANCE_RELEASE)
    assert approval.created_by == locked_payment_list.created_by
    assert approval.created_by_job_title == "Programme Officer"
    assert approval.created_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


@pytest.fixture
def vision_group_created_by_approver(group_with_review_vision_plans, approver):
    group_with_review_vision_plans.created_by = approver
    group_with_review_vision_plans.save(update_fields=["created_by"])
    return group_with_review_vision_plans


def test_vision_release_actor_is_the_plan_creator_when_set(vision_group_created_by_approver, approver):
    assert PaymentPlanService.vision_release_actor(vision_group_created_by_approver) == approver


def test_vision_release_actor_refuses_a_plan_without_payment_lists(open_group):
    with pytest.raises(ValidationError, match="Every Payment List must be in review"):
        PaymentPlanService.vision_release_actor(open_group)

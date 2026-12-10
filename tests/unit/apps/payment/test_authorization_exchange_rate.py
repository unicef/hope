from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
import pytest
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.reverse import reverse

from extras.test_utils.factories import (
    PaymentFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    ProgramCycleFactory,
    UserFactory,
)
from extras.test_utils.factories.core import CurrencyFactory
from hope.apps.account.permissions import Permissions
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.apps.payment.utils import get_or_set_entitlement_exchange_rate
from hope.models import Approval, ApprovalProcess, LogEntry, PaymentList, PaymentPlan

pytestmark = pytest.mark.django_db


@pytest.fixture
def authorization_plan():
    cycle = ProgramCycleFactory()
    currency = CurrencyFactory(code="AFN", vision_code="AFN")
    plan = PaymentPlanFactory(
        cycle=cycle,
        status=PaymentPlan.Status.IN_AUTHORIZATION,
        currency=currency,
        exchange_rate=Decimal(70),
        exchange_rate_last_changed_on=date.today() - timedelta(days=5),
    )
    payment_list = PaymentListFactory(
        program_cycle=cycle,
        payment_plan=plan,
        status=PaymentList.Status.IN_AUTHORIZATION,
        currency=currency,
    )
    payment = PaymentFactory(
        parent=payment_list,
        entitlement_quantity=Decimal("700000.00"),
        entitlement_quantity_usd=Decimal("10000.00"),
        entitlement_date=timezone.now() - timedelta(days=5),
    )
    payment_list.update_money_fields()
    ApprovalProcess.objects.create(payment_plan=plan, authorization_number_required=2)
    return plan, payment_list, payment


@pytest.fixture
def first_authorizer():
    return UserFactory()


@pytest.fixture
def second_authorizer():
    return UserFactory()


@pytest.fixture
def authorized_plan_client(authorization_plan, first_authorizer, api_client, create_user_role_with_permissions):
    plan, _, _ = authorization_plan
    create_user_role_with_permissions(
        first_authorizer,
        [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE, Permissions.PAYMENT_VIEW_LIST_MANAGERIAL],
        plan.business_area,
        plan.program,
    )
    return api_client(first_authorizer)


@pytest.fixture(params=["detail", "bulk"])
def authorization_request(request, authorization_plan):
    plan, _, _ = authorization_plan
    if request.param == "detail":
        return (
            reverse(
                "api:payments:payment-plans-authorize",
                kwargs={
                    "business_area_slug": plan.business_area.slug,
                    "program_code": plan.program.code,
                    "pk": plan.pk,
                },
            ),
            {"comment": "approved"},
            status.HTTP_200_OK,
        )
    return (
        reverse(
            "api:payments:payment-plans-managerial-bulk-action",
            kwargs={"business_area_slug": plan.business_area.slug},
        ),
        {"ids": [str(plan.pk)], "action": PaymentList.Action.AUTHORIZE.value, "comment": "approved"},
        status.HTTP_200_OK,
    )


@pytest.fixture
def second_bulk_authorization_plan(authorization_plan):
    plan, _, _ = authorization_plan
    second_plan = PaymentPlanFactory(
        cycle=plan.cycle,
        status=PaymentPlan.Status.IN_AUTHORIZATION,
        currency=plan.currency,
        exchange_rate=Decimal(65),
        exchange_rate_last_changed_on=plan.exchange_rate_last_changed_on,
    )
    PaymentListFactory(
        program_cycle=plan.cycle,
        payment_plan=second_plan,
        status=PaymentList.Status.IN_AUTHORIZATION,
        currency=plan.currency,
    )
    ApprovalProcess.objects.create(payment_plan=second_plan, authorization_number_required=2)
    return second_plan


@pytest.fixture
def custom_bulk_authorization_plan(authorization_plan):
    plan, _, _ = authorization_plan
    plan.custom_exchange_rate = True
    plan.save(update_fields=["custom_exchange_rate"])
    return plan


@pytest.fixture
def first_entitlement_plan():
    cycle = ProgramCycleFactory()
    currency = CurrencyFactory(code="AFN", vision_code="AFN")
    plan = PaymentPlanFactory(cycle=cycle, currency=currency)
    payment_list = PaymentListFactory(program_cycle=cycle, payment_plan=plan, currency=currency)
    return plan, payment_list


@pytest.fixture(
    params=[
        PaymentPlan.BackgroundActionStatus.RECALCULATING,
        PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR,
    ]
)
def rate_recalculation_in_progress(first_entitlement_plan, request):
    plan, payment_list = first_entitlement_plan
    plan.exchange_rate = Decimal(70)
    plan.background_action_status = request.param
    plan.save(update_fields=["exchange_rate", "background_action_status"])
    return plan, payment_list


@pytest.fixture
def custom_entitlement_plan(first_entitlement_plan):
    plan, payment_list = first_entitlement_plan
    plan.exchange_rate = Decimal(65)
    plan.exchange_rate_last_changed_on = date.today() - timedelta(days=5)
    plan.custom_exchange_rate = True
    plan.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on", "custom_exchange_rate"])
    return plan, payment_list


@pytest.fixture
def authorization_plan_with_excluded(authorization_plan):
    plan, payment_list, eligible_payment = authorization_plan
    excluded_payment = PaymentFactory(
        parent=payment_list,
        entitlement_quantity=Decimal("700000.00"),
        entitlement_quantity_usd=Decimal("10000.00"),
        excluded=True,
    )
    return plan, eligible_payment, excluded_payment


@pytest.fixture
def legacy_authorization_plan(authorization_plan):
    plan, payment_list, payment = authorization_plan
    plan.exchange_rate_last_changed_on = None
    plan.save(update_fields=["exchange_rate_last_changed_on"])
    return plan, payment_list, payment


@pytest.fixture
def authorization_plan_without_rate(authorization_plan):
    plan, payment_list, payment = authorization_plan
    plan.exchange_rate = None
    plan.exchange_rate_last_changed_on = None
    plan.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on"])
    return plan, payment_list, payment


@pytest.fixture
def authorization_plan_with_export_error(authorization_plan):
    plan, _, _ = authorization_plan
    plan.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORT_ERROR
    plan.save(update_fields=["background_action_status"])
    return plan


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate")
def test_authorization_error_names_actual_background_status(
    mock_unore_rate, authorization_plan_with_export_error, first_authorizer
) -> None:
    plan = authorization_plan_with_export_error

    with pytest.raises(ValidationError, match="Cannot authorize while the background status is Export XLSX file Error"):
        PaymentPlanService(plan).acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    assert not Approval.objects.filter(approval_process__payment_plan=plan).exists()
    mock_unore_rate.assert_not_called()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_first_authorizer_applies_changed_rate_to_eligible_payments(
    mock_unore_rate, authorization_plan, first_authorizer
) -> None:
    plan, payment_list, payment = authorization_plan
    original_last_changed_on = plan.exchange_rate_last_changed_on
    original_signature_hash = payment.signature_hash

    service = PaymentPlanService(plan)
    result = service.acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    plan.refresh_from_db()
    payment_list.refresh_from_db()
    payment.refresh_from_db()
    assert plan.status == PaymentPlan.Status.IN_AUTHORIZATION
    assert plan.exchange_rate == Decimal(72)
    assert payment.entitlement_quantity_usd == Decimal("9722.22")
    saved_signature_hash = payment.signature_hash
    payment.update_signature_hash()
    assert saved_signature_hash == payment.signature_hash
    assert saved_signature_hash != original_signature_hash
    assert payment_list.total_entitled_quantity_usd == Decimal("9722.22")
    assert service.authorization_rate_update["original_rate"] == "70.00000000"
    assert service.authorization_rate_update["latest_rate"] == "72.00000000"
    assert service.authorization_rate_update["last_changed_on"] == original_last_changed_on.isoformat()
    assert service.authorization_rate_update["difference_usd"] == "-277.78"
    assert not hasattr(result, "authorization_rate_update")
    mock_unore_rate.assert_called_once()


@pytest.mark.enable_activity_log
@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_authorization_logs_rate_change_once(
    mock_unore_rate,
    authorization_plan,
    authorized_plan_client,
    authorization_request,
    first_authorizer,
) -> None:
    plan, _, _ = authorization_plan
    url, payload, expected_status = authorization_request

    response = authorized_plan_client.post(url, payload, format="json")

    rate_logs = list(
        LogEntry.objects.filter(object_id=plan.pk).filter(
            Q(changes__has_key="exchange_rate") | Q(changes__has_key="Latest UN exchange rate applied")
        )
    )
    assert response.status_code == expected_status
    assert len(rate_logs) == 1
    assert Decimal(rate_logs[0].changes["exchange_rate"]["from"]) == Decimal(70)
    assert Decimal(rate_logs[0].changes["exchange_rate"]["to"]) == Decimal(72)
    assert rate_logs[0].user == first_authorizer
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate")
def test_bulk_authorization_returns_changed_rate_and_lookup_failure(
    mock_unore_rate,
    authorization_plan,
    second_bulk_authorization_plan,
    authorized_plan_client,
) -> None:
    plan, _, payment = authorization_plan
    second_plan = second_bulk_authorization_plan
    original_rate_date = plan.exchange_rate_last_changed_on
    mock_unore_rate.side_effect = lambda owner, _: {plan.pk: 72.0, second_plan.pk: None}[owner.pk]

    response = authorized_plan_client.post(
        reverse(
            "api:payments:payment-plans-managerial-bulk-action", kwargs={"business_area_slug": plan.business_area.slug}
        ),
        {"ids": [str(plan.pk), str(second_plan.pk)], "action": PaymentList.Action.AUTHORIZE.value},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    first_result, second_result = response.json()["results"]
    assert first_result["id"] == str(plan.pk)
    assert first_result["name"] == plan.name
    assert first_result["program_code"] == plan.program.code
    assert first_result["currency_vision_code"] == plan.currency.vision_code
    assert first_result["custom_exchange_rate"] is False
    assert first_result["authorization_rate_lookup_failed"] is False
    assert first_result["authorization_rate_update"] == {
        "original_rate": "70.00000000",
        "latest_rate": "72.00000000",
        "last_changed_on": original_rate_date.isoformat(),
        "original_total_usd": "10000.00",
        "latest_total_usd": "9722.22",
        "difference_usd": "-277.78",
    }
    assert second_result["id"] == str(second_plan.pk)
    assert second_result["authorization_rate_update"] is None
    assert second_result["authorization_rate_lookup_failed"] is True
    payment.refresh_from_db()
    second_plan.refresh_from_db()
    assert payment.entitlement_quantity_usd == Decimal("9722.22")
    assert second_plan.exchange_rate == Decimal(65)
    assert mock_unore_rate.call_count == 2


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate")
def test_bulk_authorization_reports_custom_rate_without_lookup(
    mock_unore_rate,
    custom_bulk_authorization_plan,
    authorized_plan_client,
) -> None:
    plan = custom_bulk_authorization_plan

    response = authorized_plan_client.post(
        reverse(
            "api:payments:payment-plans-managerial-bulk-action", kwargs={"business_area_slug": plan.business_area.slug}
        ),
        {"ids": [str(plan.pk)], "action": PaymentList.Action.AUTHORIZE.value},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    result = response.json()["results"][0]
    assert result["id"] == str(plan.pk)
    assert result["custom_exchange_rate"] is True
    assert result["authorization_rate_update"] is None
    assert result["authorization_rate_lookup_failed"] is False
    mock_unore_rate.assert_not_called()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_legacy_authorization_has_no_original_rate_date(
    mock_unore_rate, legacy_authorization_plan, first_authorizer
) -> None:
    plan, _, _ = legacy_authorization_plan

    service = PaymentPlanService(plan)
    service.acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    plan.refresh_from_db()
    assert service.authorization_rate_update["last_changed_on"] is None
    assert plan.exchange_rate_last_changed_on == timezone.now().date()
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_authorization_with_no_original_rate_returns_null(
    mock_unore_rate, authorization_plan_without_rate, first_authorizer
) -> None:
    plan, _, payment = authorization_plan_without_rate

    service = PaymentPlanService(plan)
    service.acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    plan.refresh_from_db()
    payment.refresh_from_db()
    assert service.authorization_rate_update["original_rate"] is None
    assert service.authorization_rate_update["last_changed_on"] is None
    assert service.authorization_rate_update["original_total_usd"] == "10000.00"
    assert service.authorization_rate_update["latest_total_usd"] == "9722.22"
    assert plan.exchange_rate == Decimal(72)
    assert payment.entitlement_quantity_usd == Decimal("9722.22")
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=70.0)
def test_authorizer_keeps_usd_amount_when_rate_is_unchanged(
    mock_unore_rate, authorization_plan, first_authorizer
) -> None:
    plan, payment_list, payment = authorization_plan
    original_last_changed_on = plan.exchange_rate_last_changed_on

    service = PaymentPlanService(plan)
    service.acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    payment.refresh_from_db()
    payment_list.refresh_from_db()
    plan.refresh_from_db()
    assert payment.entitlement_quantity_usd == Decimal("10000.00")
    assert payment_list.total_entitled_quantity_usd == Decimal("10000.00")
    assert plan.exchange_rate_last_changed_on == original_last_changed_on
    assert service.authorization_rate_update is None
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_rate_change_does_not_update_excluded_payments(
    mock_unore_rate, authorization_plan_with_excluded, first_authorizer
) -> None:
    plan, eligible_payment, excluded_payment = authorization_plan_with_excluded

    PaymentPlanService(plan).acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    eligible_payment.refresh_from_db()
    excluded_payment.refresh_from_db()
    assert eligible_payment.entitlement_quantity_usd == Decimal("9722.22")
    assert excluded_payment.entitlement_quantity_usd == Decimal("10000.00")
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", side_effect=[72.0, 74.0])
def test_each_authorizer_checks_for_a_new_rate(
    mock_unore_rate, mock_notification, authorization_plan, first_authorizer, second_authorizer
) -> None:
    plan, _, payment = authorization_plan

    PaymentPlanService(plan).acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)
    PaymentPlanService(plan).acceptance_process(PaymentList.Action.AUTHORIZE.value, second_authorizer)

    plan.refresh_from_db()
    payment.refresh_from_db()
    approvals = list(plan.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).order_by("created_at"))
    assert plan.status == PaymentPlan.Status.IN_REVIEW
    assert plan.exchange_rate == Decimal(74)
    assert payment.entitlement_quantity_usd == Decimal("9459.46")
    assert len(approvals) == 2
    assert mock_unore_rate.call_count == 2
    mock_notification.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=None)
def test_unavailable_rate_authorizes_with_existing_amounts(
    mock_unore_rate, authorization_plan, first_authorizer
) -> None:
    plan, _, payment = authorization_plan

    service = PaymentPlanService(plan)
    with patch("hope.apps.payment.utils.logger.warning") as mock_log:
        service.acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    plan.refresh_from_db()
    payment.refresh_from_db()
    assert plan.status == PaymentPlan.Status.IN_AUTHORIZATION
    assert plan.exchange_rate == Decimal(70)
    assert payment.entitlement_quantity_usd == Decimal("10000.00")
    assert plan.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).count() == 1
    assert service.authorization_rate_lookup_failed is True
    assert service.authorization_rate_update is None
    assert "UN exchange rate comparison returned no rate" in mock_log.call_args.args[0]
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=0.0)
def test_invalid_rate_authorizes_with_existing_amounts(mock_unore_rate, authorization_plan, first_authorizer) -> None:
    plan, _, payment = authorization_plan

    service = PaymentPlanService(plan)
    with patch("hope.apps.payment.utils.logger.warning") as mock_log:
        service.acceptance_process(PaymentList.Action.AUTHORIZE.value, first_authorizer)

    plan.refresh_from_db()
    payment.refresh_from_db()
    assert plan.exchange_rate == Decimal(70)
    assert payment.entitlement_quantity_usd == Decimal("10000.00")
    assert plan.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).count() == 1
    assert service.authorization_rate_lookup_failed is True
    assert service.authorization_rate_update is None
    assert "UN exchange rate comparison returned an invalid rate" in mock_log.call_args.args[0]
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=70.0)
def test_first_entitlement_sets_missing_rate(mock_unore_rate, first_entitlement_plan) -> None:
    plan, payment_list = first_entitlement_plan
    applied_on = date.today()

    rate = get_or_set_entitlement_exchange_rate(payment_list, applied_on)

    plan.refresh_from_db()
    assert rate == Decimal(70)
    assert plan.exchange_rate == Decimal(70)
    assert plan.exchange_rate_last_changed_on == applied_on
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=0.0)
def test_first_entitlement_rejects_nonpositive_rate(mock_unore_rate, first_entitlement_plan) -> None:
    plan, payment_list = first_entitlement_plan

    with pytest.raises(ValidationError, match="A positive UN exchange rate is required"):
        get_or_set_entitlement_exchange_rate(payment_list, date.today())

    plan.refresh_from_db()
    assert plan.exchange_rate is None
    mock_unore_rate.assert_called_once()


def test_entitlement_waits_for_payment_plan_rate_recalculation(rate_recalculation_in_progress) -> None:
    plan, payment_list = rate_recalculation_in_progress

    with pytest.raises(ValidationError, match="Wait for the Payment Plan exchange rate recalculation"):
        get_or_set_entitlement_exchange_rate(payment_list, date.today())

    plan.refresh_from_db()
    assert plan.exchange_rate == Decimal(70)


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate")
def test_first_entitlement_uses_existing_custom_rate(mock_unore_rate, custom_entitlement_plan) -> None:
    plan, payment_list = custom_entitlement_plan
    original_last_changed_on = plan.exchange_rate_last_changed_on

    with CaptureQueriesContext(connection) as queries:
        rate = get_or_set_entitlement_exchange_rate(payment_list, date.today())

    plan.refresh_from_db()
    assert rate == Decimal(65)
    assert len(queries) == 1
    assert "FOR UPDATE" not in queries[0]["sql"]
    assert plan.exchange_rate_last_changed_on == original_last_changed_on
    mock_unore_rate.assert_not_called()


@patch("hope.apps.payment.utils.ExchangeRates.get_exchange_rate_for_currency_code")
def test_concurrent_custom_rate_wins_over_fetched_rate(mock_unore_rate, first_entitlement_plan) -> None:
    plan, payment_list = first_entitlement_plan

    def set_custom_rate(*_args: object) -> float:
        PaymentPlan.objects.filter(pk=plan.pk).update(exchange_rate=Decimal(65), custom_exchange_rate=True)
        return 70.0

    mock_unore_rate.side_effect = set_custom_rate

    rate = get_or_set_entitlement_exchange_rate(payment_list, date.today())

    plan.refresh_from_db()
    assert rate == Decimal(65)
    assert plan.exchange_rate == Decimal(65)
    assert plan.exchange_rate_last_changed_on is None
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.ExchangeRates.get_exchange_rate_for_currency_code")
def test_recalculation_started_during_rate_lookup_blocks_entitlement(mock_unore_rate, first_entitlement_plan) -> None:
    plan, payment_list = first_entitlement_plan

    def start_recalculation(*_args: object) -> float:
        PaymentPlan.objects.filter(pk=plan.pk).update(
            background_action_status=PaymentPlan.BackgroundActionStatus.RECALCULATING
        )
        return 70.0

    mock_unore_rate.side_effect = start_recalculation

    with pytest.raises(ValidationError, match="Wait for the Payment Plan exchange rate recalculation"):
        get_or_set_entitlement_exchange_rate(payment_list, date.today())

    plan.refresh_from_db()
    assert plan.exchange_rate is None
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", side_effect=[None, 70.0])
def test_entitlement_can_retry_after_un_rate_is_unavailable(mock_unore_rate, first_entitlement_plan) -> None:
    plan, payment_list = first_entitlement_plan

    with pytest.raises(ValidationError, match="positive UN exchange rate"):
        get_or_set_entitlement_exchange_rate(payment_list, date.today())
    rate = get_or_set_entitlement_exchange_rate(payment_list, date.today())

    plan.refresh_from_db()
    assert rate == Decimal(70)
    assert plan.exchange_rate_last_changed_on == date.today()
    assert mock_unore_rate.call_count == 2


def test_legacy_entitlement_does_not_invent_original_rate_date(legacy_authorization_plan) -> None:
    plan, payment_list, _ = legacy_authorization_plan

    rate = get_or_set_entitlement_exchange_rate(payment_list, timezone.now().date())

    plan.refresh_from_db()
    assert rate == Decimal(70)
    assert plan.exchange_rate_last_changed_on is None

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db.models import Q
from django.utils import timezone
import pytest
from requests import RequestException
from rest_framework import status
from rest_framework.reverse import reverse

from extras.test_utils.factories import (
    FollowUpInstructionFactory,
    PaymentFactory,
    PaymentListFactory,
    ProgramCycleFactory,
    ProgramFactory,
    UserFactory,
)
from extras.test_utils.factories.core import CurrencyFactory
from hope.apps.account.permissions import Permissions
from hope.apps.payment.services.follow_up_instruction_service import FollowUpInstructionService
from hope.models import Approval, ApprovalProcess, LogEntry, PaymentList

pytestmark = pytest.mark.django_db


@pytest.fixture
def authorization_instruction():
    program = ProgramFactory()
    cycle = ProgramCycleFactory(program=program)
    currency = CurrencyFactory(code="AFN", vision_code="AFN")
    instruction = FollowUpInstructionFactory(
        program=program,
        business_area=program.business_area,
        currency=currency,
        exchange_rate=Decimal(70),
        exchange_rate_last_changed_on=date.today() - timedelta(days=5),
    )
    payment_list = PaymentListFactory(
        program_cycle=cycle,
        follow_up_instruction=instruction,
        status=PaymentList.Status.IN_AUTHORIZATION,
        currency=currency,
    )
    payment = PaymentFactory(
        parent=payment_list,
        entitlement_quantity=Decimal("700000.00"),
        entitlement_quantity_usd=Decimal("10000.00"),
    )
    payment_list.update_money_fields()
    ApprovalProcess.objects.create(
        follow_up_instruction=instruction,
        authorization_number_required=2,
        finance_release_number_required=1,
    )
    return instruction, payment_list, payment


@pytest.fixture
def authorization_instruction_without_rate(authorization_instruction):
    instruction, payment_list, payment = authorization_instruction
    instruction.exchange_rate = None
    instruction.exchange_rate_last_changed_on = None
    instruction.save(update_fields=["exchange_rate", "exchange_rate_last_changed_on"])
    return instruction, payment_list, payment


@pytest.fixture
def authorizer():
    return UserFactory()


@pytest.fixture
def second_authorizer():
    return UserFactory()


@pytest.fixture
def authorized_client(authorization_instruction, authorizer, api_client, create_user_role_with_permissions):
    instruction, _, _ = authorization_instruction
    create_user_role_with_permissions(
        authorizer, [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE], instruction.business_area, instruction.program
    )
    return api_client(authorizer)


@pytest.fixture
def authorize_instruction_url(authorization_instruction):
    instruction, _, _ = authorization_instruction
    return reverse(
        "api:payments:follow-up-instructions-authorize",
        kwargs={
            "business_area_slug": instruction.business_area.slug,
            "program_code": instruction.program.code,
            "pk": instruction.pk,
        },
    )


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_authorizer_applies_latest_rate(mock_unore_rate, authorization_instruction, authorizer):
    instruction, payment_list, payment = authorization_instruction
    original_date = instruction.exchange_rate_last_changed_on
    original_signature = payment.signature_hash

    service = FollowUpInstructionService(instruction=instruction)
    service.acceptance_process(PaymentList.Action.AUTHORIZE.value, authorizer)

    instruction.refresh_from_db()
    payment_list.refresh_from_db()
    payment.refresh_from_db()
    saved_signature = payment.signature_hash
    payment.update_signature_hash()
    assert instruction.exchange_rate == Decimal(72)
    assert instruction.exchange_rate_last_changed_on == timezone.now().date()
    assert payment.entitlement_quantity_usd == Decimal("9722.22")
    assert payment_list.total_entitled_quantity_usd == Decimal("9722.22")
    assert saved_signature == payment.signature_hash
    assert saved_signature != original_signature
    assert service.authorization_rate_update["last_changed_on"] == original_date.isoformat()
    assert service.authorization_rate_update["difference_usd"] == "-277.78"
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_authorize_response_includes_changed_rate_details(
    mock_unore_rate, authorization_instruction, authorized_client, authorize_instruction_url, django_assert_num_queries
):
    instruction, _, _ = authorization_instruction

    response = authorized_client.post(authorize_instruction_url, {"comment": "approved"}, format="json")

    with django_assert_num_queries(1):
        rate_logs = list(
            LogEntry.objects.filter(object_id=instruction.pk).filter(
                Q(changes__has_key="exchange_rate") | Q(changes__has_key="Latest UN exchange rate applied")
            )
        )
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["authorization_rate_update"] == {
        "original_rate": "70.00000000",
        "latest_rate": "72.00000000",
        "last_changed_on": (date.today() - timedelta(days=5)).isoformat(),
        "original_total_usd": "10000.00",
        "latest_total_usd": "9722.22",
        "difference_usd": "-277.78",
    }
    assert len(rate_logs) == 1
    assert Decimal(rate_logs[0].changes["exchange_rate"]["from"]) == Decimal(70)
    assert Decimal(rate_logs[0].changes["exchange_rate"]["to"]) == Decimal(72)
    assert mock_unore_rate.called


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=72.0)
def test_authorize_response_has_null_original_rate(
    mock_unore_rate, authorization_instruction_without_rate, authorized_client, authorize_instruction_url
) -> None:
    response = authorized_client.post(authorize_instruction_url, {"comment": "approved"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["authorization_rate_update"] == {
        "original_rate": None,
        "latest_rate": "72.00000000",
        "last_changed_on": None,
        "original_total_usd": "10000.00",
        "latest_total_usd": "9722.22",
        "difference_usd": "-277.78",
    }
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=70.0)
def test_authorize_view_skips_unchanged_rate_log(
    mock_unore_rate, authorization_instruction, authorized_client, authorize_instruction_url, django_assert_num_queries
) -> None:
    instruction, _, _ = authorization_instruction

    response = authorized_client.post(authorize_instruction_url, {"comment": "approved"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    with django_assert_num_queries(1):
        assert not LogEntry.objects.filter(object_id=instruction.pk, changes__has_key="exchange_rate").exists()
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=70.0)
def test_authorizer_keeps_rate_when_un_rate_is_unchanged(mock_unore_rate, authorization_instruction, authorizer):
    instruction, _, payment = authorization_instruction
    original_date = instruction.exchange_rate_last_changed_on

    service = FollowUpInstructionService(instruction=instruction)
    service.acceptance_process(PaymentList.Action.AUTHORIZE.value, authorizer)

    instruction.refresh_from_db()
    payment.refresh_from_db()
    assert instruction.exchange_rate == Decimal(70)
    assert instruction.exchange_rate_last_changed_on == original_date
    assert payment.entitlement_quantity_usd == Decimal("10000.00")
    assert service.authorization_rate_update is None
    mock_unore_rate.assert_called_once()


@patch(
    "hope.apps.payment.services.follow_up_instruction_service.send_follow_up_instruction_notification_emails_async_task"
)
@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", side_effect=[72.0, 74.0])
def test_each_authorizer_checks_rate(
    mock_unore_rate, mock_notify, authorization_instruction, authorizer, second_authorizer
):
    instruction, payment_list, payment = authorization_instruction

    FollowUpInstructionService(instruction=instruction).acceptance_process(
        PaymentList.Action.AUTHORIZE.value, authorizer
    )
    FollowUpInstructionService(instruction=instruction).acceptance_process(
        PaymentList.Action.AUTHORIZE.value, second_authorizer
    )

    instruction.refresh_from_db()
    payment_list.refresh_from_db()
    payment.refresh_from_db()
    assert instruction.exchange_rate == Decimal(74)
    assert payment.entitlement_quantity_usd == Decimal("9459.46")
    assert payment_list.status == PaymentList.Status.IN_REVIEW
    assert instruction.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).count() == 2
    assert mock_unore_rate.call_count == 2
    mock_notify.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=None)
def test_unavailable_rate_authorizes_with_existing_amounts(mock_unore_rate, authorization_instruction, authorizer):
    instruction, _, payment = authorization_instruction

    service = FollowUpInstructionService(instruction=instruction)
    with patch("hope.apps.payment.utils.logger.warning") as mock_log:
        service.acceptance_process(PaymentList.Action.AUTHORIZE.value, authorizer)

    instruction.refresh_from_db()
    payment.refresh_from_db()
    assert instruction.exchange_rate == Decimal(70)
    assert payment.entitlement_quantity_usd == Decimal("10000.00")
    assert instruction.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).count() == 1
    assert service.authorization_rate_lookup_failed is True
    assert service.authorization_rate_update is None
    assert "UN exchange rate comparison returned no rate" in mock_log.call_args.args[0]
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", side_effect=RequestException("feed unavailable"))
def test_lookup_exception_authorizes_and_logs_failure(mock_unore_rate, authorization_instruction, authorizer):
    instruction, _, payment = authorization_instruction

    service = FollowUpInstructionService(instruction=instruction)
    with patch("hope.apps.payment.utils.logger.exception") as mock_log:
        service.acceptance_process(PaymentList.Action.AUTHORIZE.value, authorizer)

    payment.refresh_from_db()
    assert instruction.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).count() == 1
    assert payment.entitlement_quantity_usd == Decimal("10000.00")
    assert service.authorization_rate_lookup_failed is True
    assert "UN exchange rate comparison failed" in mock_log.call_args.args[0]
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=None)
def test_authorize_response_reports_unavailable_rate(mock_unore_rate, authorization_instruction, authorized_client):
    instruction, _, _ = authorization_instruction
    url = reverse(
        "api:payments:follow-up-instructions-authorize",
        kwargs={
            "business_area_slug": instruction.business_area.slug,
            "program_code": instruction.program.code,
            "pk": instruction.pk,
        },
    )

    response = authorized_client.post(url, {"comment": "approved"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["authorization_rate_lookup_failed"] is True
    assert response.json()["authorization_rate_update"] is None
    assert response.json()["unore_exchange_rate_unavailable"] is True
    assert instruction.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).count() == 1
    mock_unore_rate.assert_called_once()


@pytest.fixture
def custom_rate_instruction(authorization_instruction):
    instruction, payment_list, payment = authorization_instruction
    instruction.custom_exchange_rate = True
    instruction.save(update_fields=["custom_exchange_rate"])
    return instruction, payment_list, payment


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate")
def test_custom_rate_skips_un_check(mock_unore_rate, custom_rate_instruction, authorizer):
    instruction, _, _ = custom_rate_instruction

    service = FollowUpInstructionService(instruction=instruction)
    service.acceptance_process(PaymentList.Action.AUTHORIZE.value, authorizer)

    assert service.authorization_rate_update is None
    assert instruction.approval_process.get().approvals.filter(type=Approval.AUTHORIZATION).count() == 1
    mock_unore_rate.assert_not_called()


@pytest.fixture
def review_instruction(authorization_instruction):
    instruction, payment_list, payment = authorization_instruction
    payment_list.status = PaymentList.Status.IN_REVIEW
    payment_list.save(update_fields=["status"])
    return instruction, payment_list, payment


@patch(
    "hope.apps.payment.services.follow_up_instruction_service.send_follow_up_instruction_notification_emails_async_task"
)
@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate")
def test_finance_release_keeps_rate_and_usd(mock_unore_rate, mock_notify, review_instruction, authorizer):
    instruction, payment_list, payment = review_instruction

    FollowUpInstructionService(instruction=instruction).acceptance_process(PaymentList.Action.REVIEW.value, authorizer)

    instruction.refresh_from_db()
    payment_list.refresh_from_db()
    payment.refresh_from_db()
    assert instruction.exchange_rate == Decimal(70)
    assert payment.entitlement_quantity_usd == Decimal("10000.00")
    assert payment_list.status == PaymentList.Status.ACCEPTED
    assert instruction.background_action_status is None
    mock_unore_rate.assert_not_called()
    mock_notify.assert_called_once()

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import Client, RequestFactory
from django.urls import reverse
from flags.models import FlagState
import pytest

from extras.test_utils.factories import (
    ApprovalProcessFactory,
    FundsCommitmentFactory,
    FundsCommitmentHeaderFactory,
    FundsCommitmentItemFactory,
)
from hope.admin.funds_commitment_header import FundsCommitmentHeaderAdmin, FundsCommitmentItemInline
from hope.admin.payment_plan import FundsCommitmentHeaderInline as PaymentPlanFundsCommitmentHeaderInline
from hope.apps.account.actor_snapshot import ActorSnapshot
from hope.contrib.vision.choices import VisionLogEntryType, VisionStatus
from hope.contrib.vision.models import FundsCommitmentHeader
from hope.models import PaymentList, PaymentPlan

pytestmark = pytest.mark.django_db


@pytest.fixture
def program_cycle(afghanistan):
    from extras.test_utils.factories.program import ProgramCycleFactory

    return ProgramCycleFactory(
        program__business_area=afghanistan,
        program__name="Vision Test Program",
    )


@pytest.fixture
def admin_user() -> Any:
    User = get_user_model()  # noqa: N806
    return User.objects.create_superuser(
        username="admin",
        email="admin@example.com",
        password="password",
    )


@pytest.fixture
def admin_client(admin_user: Any) -> Client:
    client = Client()
    client.login(username="admin", password="password")
    return client


@pytest.fixture
def vision_admin_context(afghanistan, admin_user, program_cycle, admin_client) -> dict[str, Any]:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    return {
        "business_area": afghanistan,
        "user": admin_user,
        "program_cycle": program_cycle,
        "client": admin_client,
    }


def _create_payment_list(afghanistan, admin_user, program_cycle, status=PaymentList.Status.IN_REVIEW):
    from extras.test_utils.factories.payment import PaymentListFactory

    afghanistan.vision_integration_active = True
    afghanistan.save(update_fields=["vision_integration_active"])
    payment_list = PaymentListFactory(
        status=status,
        program_cycle=program_cycle,
        business_area=afghanistan,
        created_by=admin_user,
    )
    if status == PaymentList.Status.IN_REVIEW:
        group = payment_list.payment_plan
        group.status = PaymentPlan.Status.IN_REVIEW
        group.save(update_fields=["status"])
    return payment_list


@pytest.fixture
def send_failed_payment_list(vision_admin_context) -> PaymentList:
    payment_list = _create_payment_list(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
    )
    payment_list.payment_plan.internal_data = {"vision": {"status": VisionStatus.SEND_FAILED.value}}
    payment_list.payment_plan.save(update_fields=["internal_data"])
    return payment_list


@pytest.fixture
def waiting_without_send_confirmation_payment_list(vision_admin_context) -> PaymentList:
    payment_list = _create_payment_list(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
    )
    payment_list.payment_plan.internal_data = {"vision": {"status": VisionStatus.WAITING_FOR_CALLBACK.value}}
    payment_list.payment_plan.save(update_fields=["internal_data"])
    return payment_list


@pytest.fixture
def payment_list_created_payment_list(vision_admin_context) -> PaymentList:
    payment_list = _create_payment_list(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
    )
    payment_list.payment_plan.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.PP_CREATED.value,
            "vision_id": "00000110",
        }
    }
    payment_list.payment_plan.save(update_fields=["internal_data"])
    return payment_list


@pytest.fixture
def fc_not_found_recovery_context(vision_admin_context) -> dict[str, Any]:
    creator = vision_admin_context["user"]
    creator.first_name = "Anna"
    creator.last_name = "Nowak"
    creator.save(update_fields=["first_name", "last_name"])
    payment_plan = _create_payment_list(
        vision_admin_context["business_area"],
        creator,
        vision_admin_context["program_cycle"],
    ).payment_plan
    payment_plan.created_by = creator
    payment_plan.internal_data = {"vision": {"sent": True, "status": VisionStatus.FC_NOT_FOUND.value}}
    payment_plan.save(update_fields=["created_by", "internal_data"])
    ApprovalProcessFactory(payment_plan=payment_plan)
    funds_commitment_header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    FundsCommitmentItemFactory(
        funds_commitment_header=funds_commitment_header,
        office=vision_admin_context["business_area"],
    )
    return {
        "client": vision_admin_context["client"],
        "payment_plan": payment_plan,
        "funds_commitment_header": funds_commitment_header,
    }


@pytest.fixture
def released_recovery_context(fc_not_found_recovery_context) -> dict[str, Any]:
    payment_plan = fc_not_found_recovery_context["payment_plan"]
    payment_plan.internal_data = {"vision": {"sent": True, "status": VisionStatus.RELEASED.value}}
    payment_plan.save(update_fields=["internal_data"])
    return fc_not_found_recovery_context


def test_send_to_vision_button_visible_when_in_review(afghanistan, admin_user, program_cycle, admin_client) -> None:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    pp = _create_payment_list(afghanistan, admin_user, program_cycle)
    change_url = reverse("admin:payment_paymentplan_change", args=[pp.payment_plan_id])
    response = admin_client.get(change_url)
    assert response.status_code == 200
    assert 'id="btn-send_to_vision"' in response.content.decode()


def test_send_to_vision_button_hidden_when_open(afghanistan, admin_user, program_cycle, admin_client) -> None:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    pp = _create_payment_list(afghanistan, admin_user, program_cycle, PaymentList.Status.OPEN)
    change_url = reverse("admin:payment_paymentplan_change", args=[pp.payment_plan_id])
    response = admin_client.get(change_url)
    assert response.status_code == 200
    assert 'id="btn-send_to_vision"' not in response.content.decode()


def test_send_to_vision_button_hidden_when_already_sent(afghanistan, admin_user, program_cycle, admin_client) -> None:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    pp = _create_payment_list(afghanistan, admin_user, program_cycle)
    pp.payment_plan.internal_data = {"vision": {"sent": True}}
    pp.payment_plan.save(update_fields=["internal_data"])
    change_url = reverse("admin:payment_paymentplan_change", args=[pp.payment_plan_id])
    response = admin_client.get(change_url)
    assert response.status_code == 200
    assert 'id="btn-send_to_vision"' not in response.content.decode()


def test_send_to_vision_get_returns_confirmation(afghanistan, admin_user, program_cycle, admin_client) -> None:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    pp = _create_payment_list(afghanistan, admin_user, program_cycle)
    url = reverse("admin:payment_paymentplan_send_to_vision", args=[pp.payment_plan_id])
    response = admin_client.get(url)
    assert response.status_code == 200
    assert "confirm" in response.content.decode().lower()


@patch("hope.admin.payment_plan.send_payment_plan_to_vision_async_task")
def test_send_to_vision_queues_task(mock_send, afghanistan, admin_user, program_cycle, admin_client) -> None:
    pp = _create_payment_list(afghanistan, admin_user, program_cycle)
    url = reverse("admin:payment_paymentplan_send_to_vision", args=[pp.payment_plan_id])
    response = admin_client.post(url)
    assert response.status_code == 302, response.content[:500]
    mock_send.assert_called_once_with(pp.payment_plan, str(admin_user.pk))


def _create_closed_payment_plan(afghanistan, admin_user, program_cycle, log=None):
    """Create a closed, Vision-sent Payment Plan with the given Vision log entries."""
    pp = _create_payment_list(afghanistan, admin_user, program_cycle, PaymentList.Status.CLOSED).payment_plan
    pp.status = PaymentPlan.Status.CLOSED
    pp.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.RELEASED.value,
            "vision_id": "00000110",
            "log": log or [],
        }
    }
    pp.save(update_fields=["status", "internal_data"])
    # The admin page looks up the payment plan content type, which Django caches per process.
    ContentType.objects.clear_cache()
    return pp


@pytest.fixture
def closed_vision_payment_plan(vision_admin_context) -> PaymentPlan:
    return _create_closed_payment_plan(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
    )


@pytest.fixture
def failed_closure_payment_plan(vision_admin_context) -> PaymentPlan:
    return _create_closed_payment_plan(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
        log=[
            {
                "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                "payload": {},
                "response": {"error": "Vision request failed"},
            }
        ],
    )


@pytest.fixture
def closure_notified_payment_plan(vision_admin_context) -> PaymentPlan:
    return _create_closed_payment_plan(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
        log=[
            {
                "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                "payload": {},
                "response": {"status": "ok"},
            }
        ],
    )


def test_send_closure_to_vision_button_visible_when_closure_never_sent(
    closed_vision_payment_plan: PaymentPlan, admin_client, django_assert_num_queries
) -> None:
    with django_assert_num_queries(9):
        response = admin_client.get(reverse("admin:payment_paymentplan_change", args=[closed_vision_payment_plan.pk]))
    assert response.status_code == 200
    assert 'id="btn-send_closure_to_vision"' in response.content.decode()


def test_send_closure_to_vision_button_visible_when_closure_failed(
    failed_closure_payment_plan: PaymentPlan, admin_client, django_assert_num_queries
) -> None:
    with django_assert_num_queries(9):
        response = admin_client.get(reverse("admin:payment_paymentplan_change", args=[failed_closure_payment_plan.pk]))
    assert response.status_code == 200
    assert 'id="btn-send_closure_to_vision"' in response.content.decode()


def test_send_closure_to_vision_button_hidden_when_closure_succeeded(
    closure_notified_payment_plan: PaymentPlan, admin_client, django_assert_num_queries
) -> None:
    with django_assert_num_queries(9):
        response = admin_client.get(
            reverse("admin:payment_paymentplan_change", args=[closure_notified_payment_plan.pk])
        )
    assert response.status_code == 200
    assert 'id="btn-send_closure_to_vision"' not in response.content.decode()


def test_send_closure_to_vision_get_returns_confirmation(
    closed_vision_payment_plan: PaymentPlan, admin_client, django_assert_num_queries
) -> None:
    url = reverse("admin:payment_paymentplan_send_closure_to_vision", args=[closed_vision_payment_plan.pk])
    with django_assert_num_queries(4):
        response = admin_client.get(url)
    assert response.status_code == 200
    assert "Do you confirm to send this payment plan closure to Vision?" in response.content.decode()


@patch("hope.admin.payment_plan.notify_payment_plan_closure_to_vision_async_task")
def test_send_closure_to_vision_queues_task(
    mock_notify_closure,
    failed_closure_payment_plan: PaymentPlan,
    admin_user,
    admin_client,
    django_assert_num_queries,
) -> None:
    url = reverse("admin:payment_paymentplan_send_closure_to_vision", args=[failed_closure_payment_plan.pk])
    with django_assert_num_queries(3):
        response = admin_client.post(url)
    assert response.status_code == 302, response.content[:500]
    mock_notify_closure.assert_called_once_with(failed_closure_payment_plan, str(admin_user.pk))


@patch("hope.admin.payment_plan.notify_payment_plan_closure_to_vision_async_task")
def test_send_closure_to_vision_post_skips_successful_notification(
    mock_notify_closure, closure_notified_payment_plan: PaymentPlan, admin_client, django_assert_num_queries
) -> None:
    with django_assert_num_queries(3):
        response = admin_client.post(
            reverse("admin:payment_paymentplan_send_closure_to_vision", args=[closure_notified_payment_plan.pk])
        )

    assert response.status_code == 302
    mock_notify_closure.assert_not_called()
    closure_notified_payment_plan.refresh_from_db(fields=["status"])
    assert closure_notified_payment_plan.status == PaymentPlan.Status.CLOSED


def test_manual_fc_header_recovery_shows_warning_and_available_header(
    afghanistan,
    admin_user,
    program_cycle,
    admin_client,
) -> None:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    payment_list = _create_payment_list(afghanistan, admin_user, program_cycle)
    payment_list.payment_plan.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.FC_NOT_FOUND.value,
        }
    }
    payment_list.payment_plan.save(update_fields=["internal_data"])
    funds_commitment_header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    FundsCommitmentItemFactory(
        funds_commitment_header=funds_commitment_header,
        office=afghanistan,
    )

    change_response = admin_client.get(reverse("admin:payment_paymentplan_change", args=[payment_list.payment_plan_id]))
    action_response = admin_client.get(
        reverse(
            "admin:payment_paymentplan_assign_vision_funds_commitment_headers",
            args=[payment_list.payment_plan_id],
        )
    )

    assert change_response.status_code == 200
    assert 'id="btn-assign_vision_funds_commitment_headers"' in change_response.content.decode()
    assert action_response.status_code == 200
    content = " ".join(action_response.content.decode().split())
    assert "Assigning these FC headers will release this Payment Plan and its Payment Lists" in content
    assert "send eligible payment lists to Payment Gateway" in content
    assert 'id="id_payment_list"' not in content
    assert 'id="id_funds_commitment_headers"' in content
    assert "FC123" in content


def test_manual_fc_header_recovery_is_available_after_vision_send_failed(
    send_failed_payment_list,
    admin_client,
) -> None:
    response = admin_client.get(
        reverse("admin:payment_paymentplan_change", args=[send_failed_payment_list.payment_plan_id])
    )
    action_response = admin_client.get(
        reverse(
            "admin:payment_paymentplan_assign_vision_funds_commitment_headers",
            args=[send_failed_payment_list.payment_plan_id],
        )
    )

    assert response.status_code == 200
    assert 'id="btn-assign_vision_funds_commitment_headers"' in response.content.decode()
    assert action_response.status_code == 200
    content = action_response.content.decode()
    assert "this Payment Plan" in content
    assert "The request may have" in content
    assert "processing may have stopped before confirmation was recorded" in content


def test_manual_fc_header_recovery_is_available_while_waiting_without_send_confirmation(
    waiting_without_send_confirmation_payment_list,
    admin_client,
) -> None:
    response = admin_client.get(
        reverse(
            "admin:payment_paymentplan_change",
            args=[waiting_without_send_confirmation_payment_list.payment_plan_id],
        )
    )
    action_response = admin_client.get(
        reverse(
            "admin:payment_paymentplan_assign_vision_funds_commitment_headers",
            args=[waiting_without_send_confirmation_payment_list.payment_plan_id],
        )
    )

    assert response.status_code == 200
    assert 'id="btn-assign_vision_funds_commitment_headers"' in response.content.decode()
    assert action_response.status_code == 200
    content = action_response.content.decode()
    assert "this Payment Plan" in content
    assert "The request may have" in content
    assert "processing may have stopped before confirmation was recorded" in content


def test_manual_fc_header_recovery_does_not_warn_after_payment_list_created_acknowledgement(
    payment_list_created_payment_list,
    admin_client,
) -> None:
    action_response = admin_client.get(
        reverse(
            "admin:payment_paymentplan_assign_vision_funds_commitment_headers",
            args=[payment_list_created_payment_list.payment_plan_id],
        )
    )

    assert action_response.status_code == 200
    content = action_response.content.decode()
    assert "HOPE could not confirm that this Payment Plan" not in content


@pytest.fixture
def recoverable_group_with_two_headers(vision_admin_context):
    payment_list = _create_payment_list(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
    )
    payment_list.payment_plan.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.FC_NOT_FOUND.value,
        }
    }
    payment_list.payment_plan.save(update_fields=["internal_data"])
    from extras.test_utils.factories.payment import PaymentListFactory

    sibling_plan = PaymentListFactory(
        status=PaymentList.Status.IN_REVIEW,
        program_cycle=vision_admin_context["program_cycle"],
        payment_plan=payment_list.payment_plan,
        business_area=vision_admin_context["business_area"],
        created_by=vision_admin_context["user"],
    )
    ApprovalProcessFactory(payment_plan=payment_list.payment_plan)
    funds_commitment_header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    second_header = FundsCommitmentHeaderFactory(funds_commitment_number="FC456")
    FundsCommitmentItemFactory(
        funds_commitment_header=funds_commitment_header,
        office=vision_admin_context["business_area"],
    )
    FundsCommitmentItemFactory(funds_commitment_header=second_header, office=vision_admin_context["business_area"])
    return payment_list, sibling_plan, funds_commitment_header, second_header


@pytest.fixture
def group_with_unrecoverable_pending_plan(recoverable_group_with_two_headers):
    payment_list, sibling_plan, funds_commitment_header, second_header = recoverable_group_with_two_headers
    sibling_plan.status = PaymentList.Status.ACCEPTED
    sibling_plan.save(update_fields=["status"])
    return payment_list, sibling_plan, funds_commitment_header, second_header


def test_manual_fc_header_recovery_rejects_group_with_plan_outside_review(
    vision_admin_context, group_with_unrecoverable_pending_plan, django_assert_num_queries
) -> None:
    payment_list, sibling_plan, funds_commitment_header, second_header = group_with_unrecoverable_pending_plan
    group = payment_list.payment_plan
    action_url = reverse("admin:payment_paymentplan_assign_vision_funds_commitment_headers", args=[group.pk])

    change_response = vision_admin_context["client"].get(reverse("admin:payment_paymentplan_change", args=[group.pk]))
    action_response = vision_admin_context["client"].post(
        action_url,
        {"funds_commitment_headers": [funds_commitment_header.pk, second_header.pk]},
    )

    assert 'id="btn-assign_vision_funds_commitment_headers"' not in change_response.content.decode()
    assert action_response.status_code == 200
    assert "Vision recovery is no longer available" in action_response.content.decode()
    payment_list.refresh_from_db()
    sibling_plan.refresh_from_db()
    assert payment_list.status == PaymentList.Status.IN_REVIEW
    assert sibling_plan.status == PaymentList.Status.ACCEPTED
    with django_assert_num_queries(1):
        assert not group.funds_commitment_headers.exists()


@patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task")
@patch("hope.apps.payment.services.payment_plan_services.recalculate_owner_exchange_rate_async_task")
def test_manual_fc_header_recovery_assigns_multiple_headers_and_releases_group(
    mock_exchange_rate_task,
    mock_group_notification_task,
    vision_admin_context,
    recoverable_group_with_two_headers,
    django_capture_on_commit_callbacks,
) -> None:
    payment_list, sibling_plan, funds_commitment_header, second_header = recoverable_group_with_two_headers
    action_url = reverse(
        "admin:payment_paymentplan_assign_vision_funds_commitment_headers",
        args=[payment_list.payment_plan_id],
    )

    with django_capture_on_commit_callbacks(execute=True):
        response = vision_admin_context["client"].post(
            action_url,
            {
                "funds_commitment_headers": [funds_commitment_header.pk, second_header.pk],
            },
        )

    assert response.status_code == 302
    payment_list.refresh_from_db()
    sibling_plan.refresh_from_db()
    payment_list.payment_plan.refresh_from_db()
    assert payment_list.status == PaymentList.Status.ACCEPTED
    assert sibling_plan.status == PaymentList.Status.ACCEPTED
    assert payment_list.payment_plan.status == PaymentPlan.Status.ACCEPTED
    assert payment_list.payment_plan.vision_status == VisionStatus.RELEASED.value
    assert set(payment_list.payment_plan.funds_commitment_headers.all()) == {
        funds_commitment_header,
        second_header,
    }
    mock_exchange_rate_task.assert_called_once()
    assert mock_exchange_rate_task.call_args.args[0].pk == payment_list.payment_plan_id
    mock_group_notification_task.assert_called_once()


@pytest.fixture
def funds_commitment_header_for_admin(afghanistan) -> FundsCommitmentHeader:
    FundsCommitmentFactory(
        rec_serial_number=100,
        funds_commitment_number="FC123",
        vendor_id="VENDOR-1",
        posting_date=date(2026, 9, 1),
        document_reference="REFERENCE-1",
        fc_status="O",
        currency_code="USD",
        commitment_amount_local=Decimal("100.25"),
        commitment_amount_usd=Decimal("100.50"),
    )
    return FundsCommitmentHeader.objects.get(funds_commitment_number="FC123")


@pytest.fixture
def payment_list_with_funds_commitment_header(
    vision_admin_context,
    funds_commitment_header_for_admin: FundsCommitmentHeader,
) -> tuple[PaymentList, FundsCommitmentHeader]:
    payment_list = _create_payment_list(
        vision_admin_context["business_area"],
        vision_admin_context["user"],
        vision_admin_context["program_cycle"],
    )
    funds_commitment_header_for_admin.payment_plans.add(payment_list.payment_plan)
    return payment_list, funds_commitment_header_for_admin


def test_funds_commitment_header_admin_displays_derived_fields(
    admin_user,
    funds_commitment_header_for_admin: FundsCommitmentHeader,
    django_assert_num_queries,
) -> None:
    request = RequestFactory().get("/")
    request.user = admin_user
    model_admin = FundsCommitmentHeaderAdmin(FundsCommitmentHeader, admin.site)

    with django_assert_num_queries(1):
        header = model_admin.get_queryset(request).get(pk=funds_commitment_header_for_admin.pk)

    assert model_admin.list_display == (
        "funds_commitment_number",
        "vendor_id",
        "posting_date",
        "document_reference",
        "fc_status",
        "total_amount_usd",
        "total_amount_local",
        "currency",
    )
    assert model_admin.readonly_fields == model_admin.list_display[1:]
    assert header.vendor_id == "VENDOR-1"
    assert header.posting_date == date(2026, 9, 1)
    assert header.document_reference == "REFERENCE-1"
    assert header.fc_status == "O"
    assert model_admin.total_amount_usd(header) == Decimal("100.50")
    assert model_admin.total_amount_local(header) == Decimal("100.25")
    assert header.currency == "USD"


def test_payment_plan_funds_commitment_header_inline_displays_details_and_link(
    admin_user,
    payment_list_with_funds_commitment_header: tuple[PaymentList, FundsCommitmentHeader],
    django_assert_num_queries,
) -> None:
    payment_list, header = payment_list_with_funds_commitment_header
    request = RequestFactory().get("/")
    request.user = admin_user
    inline = PaymentPlanFundsCommitmentHeaderInline(type(payment_list.payment_plan), admin.site)

    with django_assert_num_queries(2):
        assignment = inline.get_queryset(request).get(
            paymentplan=payment_list.payment_plan,
            fundscommitmentheader=header,
        )

    with django_assert_num_queries(0):
        header_link = inline.funds_commitment_number(assignment)
        assert reverse("admin:vision_fundscommitmentheader_change", args=[header.pk]) in header_link
        assert header.funds_commitment_number in header_link
        assert inline.vendor_id(assignment) == "VENDOR-1"
        assert inline.posting_date(assignment) == date(2026, 9, 1)
        assert inline.document_reference(assignment) == "REFERENCE-1"
        assert inline.fc_status(assignment) == "O"
        assert inline.total_amount_usd(assignment) == Decimal("100.50")
        assert inline.total_amount_local(assignment) == Decimal("100.25")
        assert inline.currency(assignment) == "USD"


def test_funds_commitment_item_inline_remains_unchanged() -> None:
    assert FundsCommitmentItemInline.fields == (
        "rec_serial_number",
        "funds_commitment_item",
        "office",
        "fc_status",
        "commitment_amount_local",
        "commitment_amount_usd",
        "total_open_amount_local",
        "total_open_amount_usd",
    )


@patch("hope.admin.payment_plan.VisionService.recover_payment_plan_with_funds_commitment_headers")
@patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI")
def test_manual_fc_header_recovery_passes_the_release_actor_snapshot_to_the_recovery(
    mock_graph,
    mock_recover,
    fc_not_found_recovery_context,
) -> None:
    mock_graph.return_value.get_user_data.return_value = {"jobTitle": "Finance Officer"}
    payment_plan = fc_not_found_recovery_context["payment_plan"]

    response = fc_not_found_recovery_context["client"].post(
        reverse("admin:payment_paymentplan_assign_vision_funds_commitment_headers", args=[payment_plan.pk]),
        {"funds_commitment_headers": [fc_not_found_recovery_context["funds_commitment_header"].pk]},
    )

    assert response.status_code == 302
    recovered_plan, funds_commitment_headers, actor_snapshot = mock_recover.call_args.args
    assert recovered_plan.pk == payment_plan.pk
    assert list(funds_commitment_headers) == [fc_not_found_recovery_context["funds_commitment_header"]]
    assert actor_snapshot == ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")


@patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI")
def test_manual_fc_header_recovery_of_a_released_plan_refuses_without_ad_lookup(
    mock_graph,
    released_recovery_context,
) -> None:
    payment_plan = released_recovery_context["payment_plan"]

    response = released_recovery_context["client"].post(
        reverse("admin:payment_paymentplan_assign_vision_funds_commitment_headers", args=[payment_plan.pk]),
        {"funds_commitment_headers": [released_recovery_context["funds_commitment_header"].pk]},
    )

    assert response.status_code == 200
    assert "Vision recovery is no longer available" in response.content.decode()
    mock_graph.assert_not_called()

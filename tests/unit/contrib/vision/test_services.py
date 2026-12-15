from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from flags.models import FlagState
import pytest

from extras.test_utils.factories import (
    ApprovalProcessFactory,
    BusinessAreaFactory,
    FundsCommitmentFactory,
    FundsCommitmentHeaderFactory,
    FundsCommitmentItemFactory,
    PaymentListFactory,
    PaymentPlanFactory,
)
from hope.apps.account.actor_snapshot import ActorSnapshot
from hope.contrib.vision.api import VisionAPIError, VisionAPIMissingCredentialsError
from hope.contrib.vision.choices import VisionErrorCode, VisionLogEntryType, VisionStatus
from hope.contrib.vision.models import FundsCommitmentHeader
from hope.contrib.vision.services import FundsCommitmentAssignmentError, VisionService
from hope.contrib.vision.tasks import (
    notify_payment_plan_closure_to_vision_async_task,
    notify_payment_plan_closure_to_vision_async_task_action,
    notify_payment_plan_status_to_vision_async_task,
    notify_payment_plan_status_to_vision_async_task_action,
    send_payment_plan_to_vision_async_task,
    send_payment_plan_to_vision_async_task_action,
)
from hope.models import Approval, AsyncJob, PaymentList, PaymentPlan

pytestmark = pytest.mark.django_db


@pytest.fixture
def vision_group() -> PaymentPlan:
    business_area = BusinessAreaFactory(vision_integration_active=True)
    FlagState.objects.update_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        defaults={"value": "True"},
    )
    plan = PaymentListFactory(
        business_area=business_area,
        program_cycle__program__business_area=business_area,
        status=PaymentList.Status.IN_REVIEW,
    )
    group = plan.payment_plan
    group.status = PaymentPlan.Status.IN_REVIEW
    group.save(update_fields=["status"])
    ApprovalProcessFactory(payment_plan=group)
    return group


@pytest.fixture
def matching_headers(vision_group: PaymentPlan) -> list:
    headers = [
        FundsCommitmentHeaderFactory(funds_commitment_number="FC123"),
        FundsCommitmentHeaderFactory(funds_commitment_number="FC456"),
    ]
    for header in headers:
        FundsCommitmentItemFactory(funds_commitment_header=header, office=vision_group.business_area)
    return headers


@pytest.fixture
def vision_group_with_stale_header(vision_group: PaymentPlan, matching_headers: list) -> PaymentPlan:
    vision_group.funds_commitment_headers.add(matching_headers[1])
    return vision_group


@pytest.fixture
def group_waiting_for_vision(vision_group: PaymentPlan) -> PaymentPlan:
    VisionService.set_status(vision_group, VisionStatus.WAITING_FOR_CALLBACK)
    vision_group.save(update_fields=["internal_data"])
    return vision_group


@pytest.fixture
def group_with_failed_fc(group_waiting_for_vision: PaymentPlan) -> PaymentPlan:
    VisionService.set_status(group_waiting_for_vision, VisionStatus.FC_NOT_FOUND)
    group_waiting_for_vision.save(update_fields=["internal_data"])
    return group_waiting_for_vision


@pytest.fixture
def group_with_stored_callback_payload(group_waiting_for_vision: PaymentPlan) -> PaymentPlan:
    VisionService.vision_data(group_waiting_for_vision).update(vision_id="VISION-OLD", fc_numbers=["FC-OLD"])
    group_waiting_for_vision.save(update_fields=["internal_data"])
    return group_waiting_for_vision


@pytest.fixture
def released_group_with_synced_placeholder(group_waiting_for_vision: PaymentPlan, monkeypatch) -> PaymentPlan:
    """Release the group on a callback for an FC HOPE does not know yet, then let Vision sync that FC."""
    monkeypatch.setattr(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task",
        lambda *args: None,
    )
    VisionService.process_callback(
        group_waiting_for_vision,
        vision_payment_plan_id="VISION-1",
        vision_result="SUCCESS",
        fc_numbers=["FC789"],
    )
    business_area = group_waiting_for_vision.business_area
    business_area.code = "V001"
    business_area.save(update_fields=["code"])
    FundsCommitmentFactory(
        funds_commitment_number="FC789",
        funds_commitment_item="001",
        business_area=business_area.code,
        vendor_id="VENDOR-1",
        posting_date=date(2026, 9, 1),
        document_reference="REFERENCE-1",
        fc_status="O",
        currency_code="USD",
        commitment_amount_usd=Decimal("100.50"),
        commitment_amount_local=Decimal("100.25"),
    )
    return group_waiting_for_vision


@pytest.fixture
def closed_sent_group(vision_group: PaymentPlan) -> PaymentPlan:
    vision_group.status = PaymentPlan.Status.CLOSED
    vision_group.internal_data = {
        "vision": {"sent": True, "vision_id": "V12345", "status": VisionStatus.RELEASED.value}
    }
    vision_group.save(update_fields=["status", "internal_data"])
    vision_group.payment_lists.update(total_delivered_quantity=Decimal("8500.50"))
    return vision_group


@pytest.fixture
def closure_notified_group(closed_sent_group: PaymentPlan) -> PaymentPlan:
    VisionService.vision_data(closed_sent_group)["log"] = [
        {
            "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
            "payload": {},
            "response": {"status": "ok"},
        }
    ]
    closed_sent_group.save(update_fields=["internal_data"])
    return closed_sent_group


@pytest.fixture
def sent_group_in_review(group_waiting_for_vision: PaymentPlan) -> PaymentPlan:
    VisionService.vision_data(group_waiting_for_vision)["sent"] = True
    group_waiting_for_vision.save(update_fields=["internal_data"])
    return group_waiting_for_vision


@pytest.fixture(params=(PaymentPlan.Status.ACCEPTED, PaymentPlan.Status.ABORTED))
def group_that_left_review(request, group_waiting_for_vision: PaymentPlan) -> PaymentPlan:
    group_waiting_for_vision.status = request.param
    VisionService.vision_data(group_waiting_for_vision)["sent"] = True
    group_waiting_for_vision.save(update_fields=["status", "internal_data"])
    return group_waiting_for_vision


@pytest.fixture
def released_group_with_header(vision_group_with_stale_header: PaymentPlan) -> PaymentPlan:
    vision_group_with_stale_header.status = PaymentPlan.Status.ACCEPTED
    VisionService.set_status(vision_group_with_stale_header, VisionStatus.RELEASED)
    VisionService.vision_data(vision_group_with_stale_header).update(
        sent=True, vision_id="VISION-ORIGINAL", fc_numbers=["FC456"]
    )
    vision_group_with_stale_header.save(update_fields=["status", "internal_data"])
    return vision_group_with_stale_header


@pytest.fixture
def group_with_failed_fc_and_payload(group_with_failed_fc: PaymentPlan) -> PaymentPlan:
    VisionService.vision_data(group_with_failed_fc).update(
        sent=True, vision_id="VISION-ORIGINAL", fc_numbers=["UNKNOWN"]
    )
    group_with_failed_fc.save(update_fields=["internal_data"])
    return group_with_failed_fc


@pytest.fixture
def disabled_vision_group(group_waiting_for_vision: PaymentPlan) -> PaymentPlan:
    FlagState.objects.filter(name="VISION_INTEGRATION_ACTIVE", condition="boolean").update(value="False")
    return group_waiting_for_vision


@pytest.fixture
def shared_header_group(vision_group: PaymentPlan, matching_headers: list) -> PaymentPlan:
    other = PaymentListFactory()
    matching_headers[0].payment_plans.add(other.payment_plan)
    return other.payment_plan


@pytest.fixture
def wrong_office_header() -> FundsCommitmentHeader:
    header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    FundsCommitmentItemFactory(funds_commitment_header=header, office=None)
    return header


@pytest.fixture
def follow_up_group(vision_group: PaymentPlan) -> PaymentPlan:
    return PaymentPlanFactory(
        cycle=vision_group.cycle,
        source_payment_plan=vision_group,
        plan_type=PaymentList.PlanType.FOLLOW_UP,
        status=PaymentPlan.Status.IN_REVIEW,
    )


def test_malformed_group_vision_data_is_replaced(vision_group: PaymentPlan, django_assert_num_queries) -> None:
    vision_group.internal_data = {"vision": "invalid"}

    with django_assert_num_queries(0):
        data = VisionService.vision_data(vision_group)

    assert data == {}
    assert vision_group.vision_status == VisionStatus.NOT_SENT.value


def test_group_vision_attempt_reset_preserves_log(group_waiting_for_vision: PaymentPlan) -> None:
    VisionService.vision_data(group_waiting_for_vision).update(
        sent=True, vision_id="VISION-1", fc_numbers=["FC123"], log=[{"type": "api-call"}]
    )

    VisionService.invalidate_attempt(group_waiting_for_vision)

    assert group_waiting_for_vision.vision_data == {
        "status": VisionStatus.NOT_SENT.value,
        "log": [{"type": "api-call"}],
    }


def test_callback_assigns_multiple_headers(
    vision_group: PaymentPlan, matching_headers: list, django_assert_num_queries
) -> None:
    VisionService.assign_funds_commitment_headers_from_callback(vision_group, ["FC123", "FC456"])

    with django_assert_num_queries(1):
        assigned = set(vision_group.funds_commitment_headers.all())
    assert assigned == set(matching_headers)


def test_callback_replaces_existing_header(
    vision_group_with_stale_header: PaymentPlan, matching_headers: list, django_assert_num_queries
) -> None:
    VisionService.assign_funds_commitment_headers_from_callback(vision_group_with_stale_header, ["FC123"])

    with django_assert_num_queries(1):
        assigned = list(vision_group_with_stale_header.funds_commitment_headers.all())
    assert assigned == [matching_headers[0]]


def test_callback_rejects_empty_fc_numbers(vision_group: PaymentPlan, django_assert_num_queries) -> None:
    with django_assert_num_queries(0), pytest.raises(FundsCommitmentAssignmentError) as error:
        VisionService.assign_funds_commitment_headers_from_callback(vision_group, [])

    assert error.value.status == VisionStatus.FC_NOT_FOUND
    assert not vision_group.funds_commitment_headers.exists()


def test_callback_creates_placeholder_for_missing_header(vision_group: PaymentPlan, matching_headers: list) -> None:
    VisionService.assign_funds_commitment_headers_from_callback(vision_group, ["FC123", "UNKNOWN"])

    placeholder = FundsCommitmentHeader.objects.get(funds_commitment_number="UNKNOWN")
    assert not placeholder.funds_commitment_items.exists()
    assert set(vision_group.funds_commitment_headers.all()) == {matching_headers[0], placeholder}


def test_callback_reuses_header_from_another_business_area(
    vision_group: PaymentPlan, wrong_office_header: FundsCommitmentHeader
) -> None:
    VisionService.assign_funds_commitment_headers_from_callback(vision_group, ["FC123"])

    assert list(vision_group.funds_commitment_headers.all()) == [wrong_office_header]


def test_callback_can_reuse_header_assigned_to_another_group(
    vision_group: PaymentPlan, matching_headers: list, shared_header_group: PaymentPlan
) -> None:
    VisionService.assign_funds_commitment_headers_from_callback(vision_group, ["FC123"])

    assert set(matching_headers[0].payment_plans.all()) == {vision_group, shared_header_group}


@pytest.mark.parametrize("current_status", [VisionStatus.WAITING_FOR_CALLBACK, VisionStatus.PP_CREATED])
def test_creation_callback_records_group_acknowledgement(
    vision_group: PaymentPlan, current_status: VisionStatus
) -> None:
    VisionService.set_status(vision_group, current_status)

    VisionService.process_callback(
        vision_group, vision_payment_plan_id="VISION-1", vision_result="SUCCESS", fc_numbers=[]
    )

    assert vision_group.status == PaymentPlan.Status.IN_REVIEW
    assert vision_group.vision_data == {
        "sent": True,
        "vision_id": "VISION-1",
        "status": VisionStatus.PP_CREATED.value,
    }


@pytest.mark.parametrize("vision_result", ["ERROR", ""])
@pytest.mark.parametrize("fc_numbers", [[], ["FC123"]])
def test_failed_callback_keeps_stored_vision_id_and_fc_numbers(
    group_with_stored_callback_payload: PaymentPlan, vision_result: str, fc_numbers: list[str]
) -> None:
    VisionService.process_callback(
        group_with_stored_callback_payload,
        vision_payment_plan_id="VISION-1",
        vision_result=vision_result,
        fc_numbers=fc_numbers,
    )

    assert group_with_stored_callback_payload.status == PaymentPlan.Status.IN_REVIEW
    assert group_with_stored_callback_payload.vision_data == {
        "sent": True,
        "vision_id": "VISION-OLD",
        "fc_numbers": ["FC-OLD"],
        "status": VisionStatus.CALLBACK_FAILED.value,
        "error_code": VisionErrorCode.VISION_STATUS_FAILED.value,
    }


def test_fc_create_callback_without_fc_numbers_records_failure(group_waiting_for_vision: PaymentPlan) -> None:
    VisionService.process_callback(
        group_waiting_for_vision,
        vision_payment_plan_id="VISION-1",
        vision_result="FC CREATE",
        fc_numbers=[],
    )

    assert group_waiting_for_vision.status == PaymentPlan.Status.IN_REVIEW
    assert group_waiting_for_vision.vision_data == {
        "sent": True,
        "status": VisionStatus.CALLBACK_FAILED.value,
        "error_code": VisionErrorCode.VISION_STATUS_FAILED.value,
    }


@pytest.mark.parametrize("vision_result", ["SUCCESS", "FC CREATE"])
def test_callback_with_unknown_fc_creates_placeholder_and_releases_group(
    group_waiting_for_vision: PaymentPlan, vision_result: str, monkeypatch
) -> None:
    monkeypatch.setattr(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task",
        lambda *args: None,
    )

    VisionService.process_callback(
        group_waiting_for_vision,
        vision_payment_plan_id="VISION-1",
        vision_result=vision_result,
        fc_numbers=["UNKNOWN"],
    )

    group_waiting_for_vision.refresh_from_db()
    placeholder = FundsCommitmentHeader.objects.get(funds_commitment_number="UNKNOWN")
    assert not placeholder.funds_commitment_items.exists()
    assert list(group_waiting_for_vision.funds_commitment_headers.all()) == [placeholder]
    assert group_waiting_for_vision.status == PaymentPlan.Status.ACCEPTED
    assert group_waiting_for_vision.vision_data == {
        "sent": True,
        "vision_id": "VISION-1",
        "fc_numbers": ["UNKNOWN"],
        "status": VisionStatus.RELEASED.value,
    }


def test_callback_placeholder_keeps_header_and_group_link_after_vision_sync(
    released_group_with_synced_placeholder: PaymentPlan, django_assert_num_queries
) -> None:
    with django_assert_num_queries(3):
        synced_header = FundsCommitmentHeader.objects.get(funds_commitment_number="FC789")
        linked_headers = list(released_group_with_synced_placeholder.funds_commitment_headers.all())
        item = synced_header.funds_commitment_items.get()

    assert linked_headers == [synced_header]
    assert synced_header.vendor_id == "VENDOR-1"
    assert synced_header.posting_date == date(2026, 9, 1)
    assert synced_header.document_reference == "REFERENCE-1"
    assert synced_header.fc_status == "O"
    assert synced_header.currency == "USD"
    assert item.funds_commitment_header_id == synced_header.pk


def test_corrected_callback_releases_group(
    group_with_failed_fc: PaymentPlan, matching_headers: list, monkeypatch
) -> None:
    monkeypatch.setattr(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task",
        lambda *args: None,
    )

    VisionService.process_callback(
        group_with_failed_fc,
        vision_payment_plan_id="VISION-1",
        vision_result="SUCCESS",
        fc_numbers=["FC123"],
    )

    group_with_failed_fc.refresh_from_db()
    assert group_with_failed_fc.status == PaymentPlan.Status.ACCEPTED
    assert group_with_failed_fc.vision_status == VisionStatus.RELEASED.value
    assert list(group_with_failed_fc.funds_commitment_headers.all()) == [matching_headers[0]]


def test_late_callback_does_not_change_group_that_left_review(
    group_that_left_review: PaymentPlan, matching_headers: list
) -> None:
    original_status = group_that_left_review.status
    assert group_that_left_review.vision_managed is True

    VisionService.process_callback(
        group_that_left_review,
        vision_payment_plan_id="VISION-LATE",
        vision_result="SUCCESS",
        fc_numbers=["FC123"],
    )

    assert group_that_left_review.status == original_status
    assert group_that_left_review.vision_data == {"status": VisionStatus.WAITING_FOR_CALLBACK.value, "sent": True}
    assert not group_that_left_review.funds_commitment_headers.exists()


def test_late_callback_does_not_replace_released_group_fc(
    released_group_with_header: PaymentPlan, matching_headers: list
) -> None:
    assert released_group_with_header.vision_managed is True

    VisionService.process_callback(
        released_group_with_header,
        vision_payment_plan_id="VISION-LATE",
        vision_result="SUCCESS",
        fc_numbers=["FC123"],
    )

    assert released_group_with_header.status == PaymentPlan.Status.ACCEPTED
    assert released_group_with_header.vision_data == {
        "status": VisionStatus.RELEASED.value,
        "sent": True,
        "vision_id": "VISION-ORIGINAL",
        "fc_numbers": ["FC456"],
    }
    assert list(released_group_with_header.funds_commitment_headers.all()) == [matching_headers[1]]


def test_creation_ack_after_fc_failure_keeps_the_failure(
    group_with_failed_fc_and_payload: PaymentPlan,
) -> None:
    VisionService.process_callback(
        group_with_failed_fc_and_payload,
        vision_payment_plan_id="VISION-LATE",
        vision_result="SUCCESS",
        fc_numbers=[],
    )

    assert group_with_failed_fc_and_payload.status == PaymentPlan.Status.IN_REVIEW
    assert group_with_failed_fc_and_payload.vision_data == {
        "status": VisionStatus.FC_NOT_FOUND.value,
        "sent": True,
        "vision_id": "VISION-ORIGINAL",
        "fc_numbers": ["UNKNOWN"],
    }
    assert not group_with_failed_fc_and_payload.funds_commitment_headers.exists()


def test_unsolicited_callback_does_not_start_group_workflow(vision_group: PaymentPlan) -> None:
    VisionService.process_callback(
        vision_group, vision_payment_plan_id="VISION-1", vision_result="SUCCESS", fc_numbers=["FC123"]
    )

    assert vision_group.vision_data == {}


def test_disabled_vision_callback_does_not_change_group(disabled_vision_group: PaymentPlan) -> None:
    VisionService.process_callback(
        disabled_vision_group, vision_payment_plan_id="VISION-1", vision_result="SUCCESS", fc_numbers=["FC123"]
    )

    assert disabled_vision_group.vision_status == VisionStatus.WAITING_FOR_CALLBACK.value


def test_follow_up_group_does_not_request_new_fc(follow_up_group: PaymentPlan) -> None:
    assert follow_up_group.vision_managed is False
    assert follow_up_group.can_send_to_vision is False


def test_manual_recovery_available_after_fc_failure(group_with_failed_fc: PaymentPlan) -> None:
    assert VisionService.can_recover_payment_plan_with_funds_commitment_headers(group_with_failed_fc) is True


def test_manual_recovery_rejects_group_without_active_attempt(vision_group: PaymentPlan) -> None:
    with pytest.raises(FundsCommitmentAssignmentError) as error:
        VisionService.recover_payment_plan_with_funds_commitment_headers(vision_group, [])

    assert error.value.status == VisionStatus.CALLBACK_FAILED
    assert error.value.error_code == VisionErrorCode.FC_CONFLICT


def test_manual_recovery_releases_group(group_with_failed_fc: PaymentPlan, matching_headers: list, monkeypatch) -> None:
    monkeypatch.setattr(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task",
        lambda *args: None,
    )

    VisionService.recover_payment_plan_with_funds_commitment_headers(group_with_failed_fc, [matching_headers[0]])

    group_with_failed_fc.refresh_from_db()
    assert group_with_failed_fc.status == PaymentPlan.Status.ACCEPTED
    assert group_with_failed_fc.vision_status == VisionStatus.RELEASED.value


def test_manual_recovery_stores_the_given_release_actor_snapshot(
    group_with_failed_fc: PaymentPlan, matching_headers: list, monkeypatch
) -> None:
    monkeypatch.setattr(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task",
        lambda *args: None,
    )
    snapshot = ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")

    VisionService.recover_payment_plan_with_funds_commitment_headers(
        group_with_failed_fc, [matching_headers[0]], snapshot
    )

    release = group_with_failed_fc.approval_process.get().approvals.get(type=Approval.FINANCE_RELEASE)
    assert release.created_by_name == "Anna Nowak"
    assert release.created_by_job_title == "Finance Officer"
    assert release.created_by_job_title_source == "AD"


def test_callback_release_stores_the_given_release_actor_snapshot(
    group_with_failed_fc: PaymentPlan, matching_headers: list, monkeypatch
) -> None:
    monkeypatch.setattr(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task",
        lambda *args: None,
    )
    snapshot = ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")

    VisionService.process_callback(
        group_with_failed_fc,
        vision_payment_plan_id="VISION-1",
        vision_result="SUCCESS",
        fc_numbers=["FC123"],
        actor_snapshot=snapshot,
    )

    release = group_with_failed_fc.approval_process.get().approvals.get(type=Approval.FINANCE_RELEASE)
    assert release.created_by_name == "Anna Nowak"
    assert release.created_by_job_title_source == "AD"


@pytest.fixture
def group_with_failed_fc_and_stale_header(group_with_failed_fc: PaymentPlan, matching_headers: list) -> PaymentPlan:
    group_with_failed_fc.funds_commitment_headers.add(matching_headers[1])
    return group_with_failed_fc


def test_manual_recovery_replaces_header_of_rejected_attempt(
    group_with_failed_fc_and_stale_header: PaymentPlan, matching_headers: list, monkeypatch
) -> None:
    monkeypatch.setattr(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task",
        lambda *args: None,
    )

    VisionService.recover_payment_plan_with_funds_commitment_headers(
        group_with_failed_fc_and_stale_header, [matching_headers[0]]
    )

    assert list(group_with_failed_fc_and_stale_header.funds_commitment_headers.all()) == [matching_headers[0]]


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_send_task_calls_api(mock_vision_api, vision_group: PaymentPlan) -> None:
    job = MagicMock(config={"payment_plan_id": str(vision_group.pk)})

    send_payment_plan_to_vision_async_task_action(job)

    sent_group = mock_vision_api.return_value.send_payment_plan.call_args.args[0]
    assert sent_group.pk == vision_group.pk


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_send_task_skips_ineligible_group(mock_vision_api, disabled_vision_group: PaymentPlan) -> None:
    job = MagicMock(config={"payment_plan_id": str(disabled_vision_group.pk)})

    send_payment_plan_to_vision_async_task_action(job)

    mock_vision_api.assert_not_called()


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_send_task_records_failure(mock_vision_api, vision_group: PaymentPlan) -> None:
    mock_vision_api.side_effect = VisionAPIMissingCredentialsError("Missing credentials")
    job = MagicMock(config={"payment_plan_id": str(vision_group.pk)})

    with pytest.raises(VisionAPIMissingCredentialsError):
        send_payment_plan_to_vision_async_task_action(job)

    vision_group.refresh_from_db()
    assert vision_group.vision_status == VisionStatus.SEND_FAILED.value


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_send_task_preserves_completed_callback(mock_vision_api, vision_group: PaymentPlan) -> None:
    def complete_then_fail(group: PaymentPlan) -> None:
        PaymentPlan.objects.filter(pk=group.pk).update(
            status=PaymentPlan.Status.ACCEPTED,
            internal_data={"vision": {"status": VisionStatus.RELEASED.value, "vision_id": "VISION-1"}},
        )
        raise VisionAPIError("Request timed out after callback")

    mock_vision_api.return_value.send_payment_plan.side_effect = complete_then_fail
    job = MagicMock(config={"payment_plan_id": str(vision_group.pk)})

    with pytest.raises(VisionAPIError):
        send_payment_plan_to_vision_async_task_action(job)

    vision_group.refresh_from_db()
    assert vision_group.vision_status == VisionStatus.RELEASED.value


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_notification_task_calls_api(mock_vision_api, vision_group: PaymentPlan) -> None:
    job = MagicMock(config={"payment_plan_id": str(vision_group.pk), "vision_status": "ABORTED"})

    notify_payment_plan_status_to_vision_async_task_action(job)

    notified_group, status = mock_vision_api.return_value.notify_payment_plan_status.call_args.args
    assert notified_group.pk == vision_group.pk
    assert status == "ABORTED"


@patch("hope.models.AsyncJob.requeue")
def test_group_notification_queues_job(mock_requeue, vision_group: PaymentPlan) -> None:
    notify_payment_plan_status_to_vision_async_task(vision_group, "user-id", "REJECTED")

    mock_requeue.assert_called_once_with(
        instance=vision_group,
        owner_id="user-id",
        job_name="notify_payment_plan_rejected_to_vision",
        action="hope.contrib.vision.tasks.notify_payment_plan_status_to_vision_async_task_action",
        config={"payment_plan_id": str(vision_group.pk), "vision_status": "REJECTED"},
        group_key="payment",
        description=f"Notify Vision that Payment Plan {vision_group.pk} is REJECTED",
    )


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_closure_task_calls_api(
    mock_vision_api, closed_sent_group: PaymentPlan, django_assert_num_queries
) -> None:
    job = MagicMock(config={"payment_plan_id": str(closed_sent_group.pk)})

    with django_assert_num_queries(2):
        notify_payment_plan_closure_to_vision_async_task_action(job)

    notified_group = mock_vision_api.return_value.notify_payment_plan_closure.call_args.args[0]
    kwargs = mock_vision_api.return_value.notify_payment_plan_closure.call_args.kwargs
    assert notified_group.pk == closed_sent_group.pk
    assert kwargs["total_amount_reconciled"] == Decimal("8500.50")
    assert kwargs["closure_date"] == closed_sent_group.status_date


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_closure_task_skips_group_that_is_not_closed(
    mock_vision_api, sent_group_in_review: PaymentPlan, django_assert_num_queries
) -> None:
    job = MagicMock(config={"payment_plan_id": str(sent_group_in_review.pk)})

    with django_assert_num_queries(1):
        notify_payment_plan_closure_to_vision_async_task_action(job)

    mock_vision_api.assert_not_called()


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_group_closure_task_skips_successful_notification(
    mock_vision_api, closure_notified_group: PaymentPlan, django_assert_num_queries
) -> None:
    job = MagicMock(config={"payment_plan_id": str(closure_notified_group.pk)})

    with django_assert_num_queries(1):
        notify_payment_plan_closure_to_vision_async_task_action(job)

    mock_vision_api.assert_not_called()


@patch("hope.models.AsyncJob.requeue")
def test_group_closure_notification_queues_job(mock_requeue, vision_group: PaymentPlan) -> None:
    notify_payment_plan_closure_to_vision_async_task(vision_group, "user-id")

    mock_requeue.assert_called_once_with(
        instance=vision_group,
        owner_id="user-id",
        job_name="notify_payment_plan_closure_to_vision",
        action="hope.contrib.vision.tasks.notify_payment_plan_closure_to_vision_async_task_action",
        config={"payment_plan_id": str(vision_group.pk)},
        group_key="payment",
        description=f"Notify Vision that payment plan {vision_group.pk} was closed",
    )


@pytest.mark.parametrize(
    ("status", "sent", "log", "expected"),
    [
        (PaymentPlan.Status.CLOSED, True, [], True),
        (
            PaymentPlan.Status.CLOSED,
            True,
            [
                {
                    "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                    "payload": {},
                    "response": {"error": "Vision request failed"},
                }
            ],
            True,
        ),
        (
            PaymentPlan.Status.CLOSED,
            True,
            [
                {
                    "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                    "payload": {},
                    "response": {"status": "ok"},
                }
            ],
            False,
        ),
        (
            PaymentPlan.Status.CLOSED,
            True,
            [
                {
                    "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                    "payload": {},
                    "response": {"status": "ok"},
                },
                {
                    "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                    "payload": {},
                    "response": {"error": "later duplicate failed"},
                },
            ],
            False,
        ),
        (
            PaymentPlan.Status.CLOSED,
            True,
            [{"type": VisionLogEntryType.CLOSURE_NOTIFICATION.value, "payload": {}}],
            True,
        ),
        (
            PaymentPlan.Status.CLOSED,
            True,
            [
                {
                    "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                    "payload": {},
                    "response": {"error": "first attempt failed"},
                },
                {
                    "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
                    "payload": {},
                    "response": {"status": "ok"},
                },
            ],
            False,
        ),
        (
            PaymentPlan.Status.CLOSED,
            True,
            [
                {
                    "type": VisionLogEntryType.STATUS_NOTIFICATION.value,
                    "payload": {"status": "ABORTED"},
                    "response": {"error": "abort notification failed"},
                }
            ],
            True,
        ),
        (
            PaymentPlan.Status.CLOSED,
            True,
            [
                {
                    "type": VisionLogEntryType.API_CALL.value,
                    "payload": {},
                    "response": {"error": "api call failed"},
                }
            ],
            True,
        ),
        (PaymentPlan.Status.FINISHED, True, [], False),
        (PaymentPlan.Status.CLOSED, False, [], False),
    ],
)
def test_can_notify_vision_of_group_closure(
    vision_group: PaymentPlan, status: PaymentPlan.Status, sent: bool, log: list, expected: bool
) -> None:
    vision_group.status = status
    vision_group.internal_data = {"vision": {"sent": sent, "log": log}}

    assert VisionService.can_notify_vision_of_closure(vision_group) is expected


def test_closure_notification_entries_of_malformed_vision_data_are_empty(vision_group: PaymentPlan) -> None:
    vision_group.internal_data = {"vision": "not-a-dict"}

    assert VisionService.closure_notification_entries(vision_group) == []


def test_closure_notification_entries_skip_malformed_log_entries(vision_group: PaymentPlan) -> None:
    entry = {
        "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
        "payload": {},
        "response": {"status": "ok"},
    }
    vision_group.internal_data = {"vision": {"sent": True, "log": ["oops", entry]}}

    assert VisionService.closure_notification_entries(vision_group) == [entry]


@patch("hope.models.AsyncJob.requeue")
def test_group_send_task_queues_job(mock_requeue, vision_group: PaymentPlan) -> None:
    expected_job = MagicMock(spec=AsyncJob)
    mock_requeue.return_value = expected_job

    job = send_payment_plan_to_vision_async_task(vision_group, "user-id")

    assert job == expected_job
    mock_requeue.assert_called_once_with(
        instance=vision_group,
        owner_id="user-id",
        job_name="send_payment_plan_to_vision_async_task",
        action="hope.contrib.vision.tasks.send_payment_plan_to_vision_async_task_action",
        config={"payment_plan_id": str(vision_group.pk)},
        group_key="payment",
        description=f"Send Payment Plan {vision_group.pk} to Vision",
    )

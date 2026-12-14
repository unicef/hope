from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, PropertyMock, patch

from flags.models import FlagState
import pytest
from rest_framework.exceptions import ValidationError

from extras.test_utils.factories import (
    ApprovalProcessFactory,
    BusinessAreaFactory,
    FollowUpInstructionFactory,
    FundsCommitmentFactory,
    FundsCommitmentHeaderFactory,
    FundsCommitmentItemFactory,
    PaymentPlanFactory,
)
from hope.apps.account.actor_snapshot import ActorSnapshot
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.contrib.vision.api import VisionAPI, VisionAPIError, VisionAPIMissingCredentialsError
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
from hope.models import Approval, AsyncJob, PaymentPlan

pytestmark = pytest.mark.django_db


@pytest.fixture
def vision_payment_plan() -> PaymentPlan:
    business_area = BusinessAreaFactory(vision_integration_active=True)
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    payment_plan = PaymentPlanFactory(
        business_area=business_area,
        program_cycle__program__business_area=business_area,
        status=PaymentPlan.Status.IN_REVIEW,
    )
    ApprovalProcessFactory(payment_plan=payment_plan)
    return payment_plan


@pytest.fixture
def vision_enabled_payment_plan(vision_payment_plan: PaymentPlan) -> PaymentPlan:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    return vision_payment_plan


@pytest.fixture
def closed_sent_vision_payment_plan(vision_enabled_payment_plan: PaymentPlan) -> PaymentPlan:
    vision_enabled_payment_plan.status = PaymentPlan.Status.CLOSED
    vision_enabled_payment_plan.total_delivered_quantity = Decimal("8500.50")
    vision_enabled_payment_plan.internal_data = {
        "vision": {"sent": True, "vision_id": "V12345", "status": VisionStatus.RELEASED.value}
    }
    vision_enabled_payment_plan.save(update_fields=["status", "total_delivered_quantity", "internal_data"])
    return vision_enabled_payment_plan


@pytest.fixture
def non_closed_sent_vision_payment_plan(vision_enabled_payment_plan: PaymentPlan) -> PaymentPlan:
    VisionService.vision_data(vision_enabled_payment_plan)["sent"] = True
    vision_enabled_payment_plan.save(update_fields=["internal_data"])
    return vision_enabled_payment_plan


@pytest.fixture
def closure_notified_payment_plan(closed_sent_vision_payment_plan: PaymentPlan) -> PaymentPlan:
    VisionService.vision_data(closed_sent_vision_payment_plan)["log"] = [
        {
            "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
            "payload": {},
            "response": {"status": "ok"},
        }
    ]
    closed_sent_vision_payment_plan.save(update_fields=["internal_data"])
    return closed_sent_vision_payment_plan


@pytest.fixture(params=["global", "business-area"])
def vision_disabled_payment_plan(request, vision_payment_plan: PaymentPlan) -> PaymentPlan:
    if request.param == "global":
        FlagState.objects.filter(name="VISION_INTEGRATION_ACTIVE", condition="boolean").update(value="False")
    else:
        vision_payment_plan.business_area.vision_integration_active = False
        vision_payment_plan.business_area.save(update_fields=["vision_integration_active"])
    return vision_payment_plan


@pytest.fixture
def instruction_managed_payment_plan(vision_enabled_payment_plan: PaymentPlan) -> PaymentPlan:
    instruction = FollowUpInstructionFactory(
        business_area=vision_enabled_payment_plan.business_area,
        program=vision_enabled_payment_plan.program,
        created_by=vision_enabled_payment_plan.created_by,
    )
    vision_enabled_payment_plan.plan_type = PaymentPlan.PlanType.FOLLOW_UP
    vision_enabled_payment_plan.follow_up_instruction = instruction
    vision_enabled_payment_plan.save(update_fields=["plan_type", "follow_up_instruction"])
    return vision_enabled_payment_plan


@pytest.fixture
def follow_up_vision_payment_plan(vision_enabled_payment_plan: PaymentPlan) -> PaymentPlan:
    vision_enabled_payment_plan.plan_type = PaymentPlan.PlanType.FOLLOW_UP
    return vision_enabled_payment_plan


@pytest.fixture
def matching_fc_items(vision_payment_plan: PaymentPlan) -> list:
    header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    return [
        FundsCommitmentItemFactory(funds_commitment_header=header, office=vision_payment_plan.business_area),
        FundsCommitmentItemFactory(funds_commitment_header=header, office=None),
    ]


@pytest.fixture
def malformed_vision_payment_plan(vision_payment_plan: PaymentPlan) -> PaymentPlan:
    vision_payment_plan.internal_data = {"vision": "invalid"}
    return vision_payment_plan


@pytest.fixture
def accepted_vision_payment_plan(vision_payment_plan: PaymentPlan) -> PaymentPlan:
    vision_payment_plan.status = PaymentPlan.Status.ACCEPTED
    return vision_payment_plan


@pytest.fixture
def vision_payment_plan_without_approval(vision_payment_plan: PaymentPlan) -> PaymentPlan:
    vision_payment_plan.approval_process.all().delete()
    return vision_payment_plan


@pytest.fixture(
    params=[
        (VisionStatus.FC_NOT_FOUND, None),
        (VisionStatus.CALLBACK_FAILED, VisionErrorCode.FC_AMBIGUOUS),
        (VisionStatus.CALLBACK_FAILED, VisionErrorCode.FC_CONFLICT),
    ]
)
def payment_plan_with_fc_assignment_failure(request, vision_payment_plan: PaymentPlan) -> PaymentPlan:
    vision_status, error_code = request.param
    VisionService.set_status(vision_payment_plan, vision_status, error_code=error_code)
    return vision_payment_plan


@pytest.fixture
def vision_disabled_payment_plan_with_fc_failure(
    vision_disabled_payment_plan: PaymentPlan,
) -> PaymentPlan:
    VisionService.set_status(vision_disabled_payment_plan, VisionStatus.FC_NOT_FOUND)
    VisionService.vision_data(vision_disabled_payment_plan)["sent"] = True
    return vision_disabled_payment_plan


@pytest.fixture
def vision_send_failed_payment_plan(vision_payment_plan: PaymentPlan) -> PaymentPlan:
    VisionService.set_status(vision_payment_plan, VisionStatus.SEND_FAILED)
    return vision_payment_plan


@pytest.fixture
def vision_payment_plan_with_named_creator(vision_payment_plan: PaymentPlan) -> PaymentPlan:
    creator = vision_payment_plan.created_by
    creator.first_name = "Anna"
    creator.last_name = "Nowak"
    creator.job_title = "Stored Title"
    creator.save(update_fields=["first_name", "last_name", "job_title"])
    return vision_payment_plan


def test_vision_data_replaces_malformed_state(
    malformed_vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0):
        vision_data = VisionService.vision_data(malformed_vision_payment_plan)

    assert vision_data == {}
    assert malformed_vision_payment_plan.internal_data == {"vision": {}}


def test_vision_status_treats_malformed_state_as_not_sent(
    malformed_vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0):
        vision_status = malformed_vision_payment_plan.vision_status

    assert vision_status == VisionStatus.NOT_SENT.value


def test_assign_funds_commitment_headers_from_callback_assigns_multiple_headers_atomically(
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    django_assert_num_queries,
) -> None:
    second_header = FundsCommitmentHeaderFactory(funds_commitment_number="FC456")
    FundsCommitmentItemFactory(
        funds_commitment_header=second_header,
        office=vision_payment_plan.business_area,
    )

    with django_assert_num_queries(4):
        VisionService.assign_funds_commitment_headers_from_callback(
            vision_payment_plan,
            ["FC123", "FC456"],
        )

    first_header = matching_fc_items[0].funds_commitment_header
    assert set(vision_payment_plan.funds_commitment_headers.all()) == {first_header, second_header}


def test_assign_funds_commitment_headers_from_callback_rejects_empty_numbers(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0), pytest.raises(FundsCommitmentAssignmentError) as error:
        VisionService.assign_funds_commitment_headers_from_callback(vision_payment_plan, [])

    assert error.value.status == VisionStatus.FC_NOT_FOUND
    assert not vision_payment_plan.funds_commitment_headers.exists()


def test_assign_funds_commitment_headers_from_callback_creates_missing_placeholder(
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(8):
        VisionService.assign_funds_commitment_headers_from_callback(
            vision_payment_plan,
            ["FC123", "UNKNOWN"],
        )

    placeholder = FundsCommitmentHeader.objects.get(funds_commitment_number="UNKNOWN")
    assert not placeholder.funds_commitment_items.exists()
    assert set(vision_payment_plan.funds_commitment_headers.all()) == {
        matching_fc_items[0].funds_commitment_header,
        placeholder,
    }


def test_assign_funds_commitment_headers_from_callback_reuses_header_without_matching_business_area(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    FundsCommitmentItemFactory(funds_commitment_header=header, office=None)

    with django_assert_num_queries(4):
        VisionService.assign_funds_commitment_headers_from_callback(vision_payment_plan, ["FC123"])

    assert list(vision_payment_plan.funds_commitment_headers.all()) == [header]


def test_assign_funds_commitment_headers_from_callback_allows_header_assigned_to_another_plan(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    other_payment_plan = PaymentPlanFactory()
    header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    FundsCommitmentItemFactory(funds_commitment_header=header, office=vision_payment_plan.business_area)
    header.payment_plans.add(other_payment_plan)

    with django_assert_num_queries(4):
        VisionService.assign_funds_commitment_headers_from_callback(vision_payment_plan, ["FC123"])

    assert set(header.payment_plans.all()) == {other_payment_plan, vision_payment_plan}


@pytest.mark.parametrize("current_status", [VisionStatus.WAITING_FOR_CALLBACK, VisionStatus.PP_CREATED])
def test_process_callback_success_without_fc_records_creation_acknowledgement(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
    current_status: VisionStatus,
) -> None:
    VisionService.set_status(vision_payment_plan, current_status)
    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="SUCCESS",
            fc_numbers=[],
        )

    assert vision_payment_plan.status == PaymentPlan.Status.IN_REVIEW
    assert vision_payment_plan.vision_data == {
        "sent": True,
        "vision_id": "VISION-1",
        "status": VisionStatus.PP_CREATED.value,
    }


def test_process_callback_empty_status_does_not_confirm_plan_creation(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)

    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="00000110",
            vision_result="",
            fc_numbers=[],
        )

    assert vision_payment_plan.status == PaymentPlan.Status.IN_REVIEW
    assert vision_payment_plan.vision_data == {
        "sent": True,
        "status": VisionStatus.CALLBACK_FAILED.value,
        "error_code": VisionErrorCode.VISION_STATUS_FAILED.value,
    }


def test_process_callback_creation_acknowledgement_preserves_later_fc_failure(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    vision_payment_plan.internal_data = {
        "vision": {
            "vision_id": "VISION-1",
            "fc_numbers": ["UNKNOWN"],
            "status": VisionStatus.FC_NOT_FOUND.value,
        }
    }

    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="SUCCESS",
            fc_numbers=[],
        )

    assert vision_payment_plan.vision_data == {
        "sent": True,
        "vision_id": "VISION-1",
        "fc_numbers": ["UNKNOWN"],
        "status": VisionStatus.FC_NOT_FOUND.value,
    }


@pytest.mark.parametrize("vision_result", ["SUCCESS", "FC CREATE"])
def test_process_callback_creates_placeholder_and_releases_plan(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
    vision_result: str,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)

    with (
        patch(
            "hope.apps.payment.services.payment_plan_services.PaymentPlanService.release_from_vision"
        ) as mock_release,
        patch.object(PaymentPlan, "can_send_to_payment_gateway", new_callable=PropertyMock, return_value=False),
        django_assert_num_queries(10),
    ):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result=vision_result,
            fc_numbers=["UNKNOWN"],
        )

    assert vision_payment_plan.vision_data == {
        "sent": True,
        "vision_id": "VISION-1",
        "fc_numbers": ["UNKNOWN"],
        "status": VisionStatus.RELEASED.value,
    }
    placeholder = FundsCommitmentHeader.objects.get(funds_commitment_number="UNKNOWN")
    assert list(vision_payment_plan.funds_commitment_headers.all()) == [placeholder]
    assert not placeholder.funds_commitment_items.exists()
    mock_release.assert_called_once_with(None)
    assert vision_payment_plan.sent_to_vision is True


@pytest.fixture
def callback_placeholder_with_synced_fc(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> tuple[PaymentPlan, FundsCommitmentHeader, int, int]:
    vision_payment_plan.business_area.code = "V001"
    vision_payment_plan.business_area.save(update_fields=["code"])
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task"):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )

    placeholder = FundsCommitmentHeader.objects.get(funds_commitment_number="FC123")
    linked_header_id_before_sync = vision_payment_plan.funds_commitment_headers.values_list("pk", flat=True).get()

    with django_assert_num_queries(1):
        fc = FundsCommitmentFactory(
            funds_commitment_number="FC123",
            funds_commitment_item="001",
            business_area=vision_payment_plan.business_area.code,
            vendor_id="VENDOR-1",
            posting_date=date(2026, 9, 1),
            document_reference="REFERENCE-1",
            fc_status="O",
            currency_code="USD",
            commitment_amount_usd=Decimal("100.50"),
            commitment_amount_local=Decimal("100.25"),
        )

    return vision_payment_plan, placeholder, linked_header_id_before_sync, fc.pk


def test_callback_placeholder_keeps_header_and_payment_plan_link_after_vision_sync(
    callback_placeholder_with_synced_fc: tuple[PaymentPlan, FundsCommitmentHeader, int, int],
    django_assert_num_queries,
) -> None:
    payment_plan, placeholder, linked_header_id_before_sync, rec_serial_number = callback_placeholder_with_synced_fc
    assert placeholder.vendor_id is None
    assert payment_plan.vision_status == VisionStatus.RELEASED.value

    with django_assert_num_queries(3):
        synced_header = FundsCommitmentHeader.objects.get(funds_commitment_number="FC123")
        linked_headers = list(payment_plan.funds_commitment_headers.all())
        item = synced_header.funds_commitment_items.get()

    assert linked_header_id_before_sync == placeholder.pk == synced_header.pk
    assert linked_headers == [synced_header]
    assert synced_header.vendor_id == "VENDOR-1"
    assert synced_header.posting_date == date(2026, 9, 1)
    assert synced_header.document_reference == "REFERENCE-1"
    assert synced_header.fc_status == "O"
    assert synced_header.currency == "USD"
    assert item.rec_serial_number == rec_serial_number
    assert item.funds_commitment_header_id == synced_header.pk


@pytest.mark.parametrize("fc_numbers", [[], ["FC123"]])
def test_process_callback_failure_preserves_existing_fc_metadata(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
    fc_numbers: list[str],
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)
    vision_data = VisionService.vision_data(vision_payment_plan)
    vision_data["vision_id"] = "VISION-OLD"
    vision_data["fc_numbers"] = ["FC-OLD"]
    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="ERROR",
            fc_numbers=fc_numbers,
        )

    assert vision_payment_plan.status == PaymentPlan.Status.IN_REVIEW
    assert vision_payment_plan.vision_data == {
        "sent": True,
        "vision_id": "VISION-OLD",
        "fc_numbers": ["FC-OLD"],
        "status": VisionStatus.CALLBACK_FAILED.value,
        "error_code": VisionErrorCode.VISION_STATUS_FAILED.value,
    }


def test_process_callback_fc_create_without_numbers_records_failure(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.PP_CREATED)

    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="FC CREATE",
            fc_numbers=[],
        )

    assert vision_payment_plan.status == PaymentPlan.Status.IN_REVIEW
    assert vision_payment_plan.vision_data == {
        "sent": True,
        "status": VisionStatus.CALLBACK_FAILED.value,
        "error_code": VisionErrorCode.VISION_STATUS_FAILED.value,
    }


def test_process_callback_records_failure_when_fc_callback_has_no_success_status(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.PP_CREATED)

    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="",
            fc_numbers=["FC123"],
        )

    assert vision_payment_plan.vision_data == {
        "sent": True,
        "status": VisionStatus.CALLBACK_FAILED.value,
        "error_code": VisionErrorCode.VISION_STATUS_FAILED.value,
    }


def test_process_callback_reprocesses_existing_fc_assignment_failure(
    payment_plan_with_fc_assignment_failure: PaymentPlan,
    django_assert_num_queries,
) -> None:
    payment_plan = payment_plan_with_fc_assignment_failure

    with (
        patch(
            "hope.apps.payment.services.payment_plan_services.PaymentPlanService.release_from_vision"
        ) as mock_release,
        patch.object(PaymentPlan, "can_send_to_payment_gateway", new_callable=PropertyMock, return_value=False),
        django_assert_num_queries(10),
    ):
        VisionService.process_callback(
            payment_plan,
            vision_payment_plan_id="VISION-RETRY",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )

    assert payment_plan.vision_data == {
        "sent": True,
        "vision_id": "VISION-RETRY",
        "fc_numbers": ["FC123"],
        "status": VisionStatus.RELEASED.value,
    }
    assert list(payment_plan.funds_commitment_headers.values_list("funds_commitment_number", flat=True)) == ["FC123"]
    mock_release.assert_called_once_with(None)


@pytest.mark.parametrize(
    ("vision_status", "error_code"),
    [
        (VisionStatus.SEND_FAILED, None),
        (VisionStatus.PP_CREATED, None),
        (VisionStatus.CALLBACK_FAILED, VisionErrorCode.VISION_STATUS_FAILED),
        (VisionStatus.FC_NOT_FOUND, None),
    ],
)
def test_process_callback_recovers_failed_state_with_valid_fc(
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    vision_status: VisionStatus,
    error_code: VisionErrorCode | None,
    django_assert_num_queries,
) -> None:
    VisionService.set_status(vision_payment_plan, vision_status, error_code=error_code)

    with (
        patch(
            "hope.apps.payment.services.payment_plan_services.PaymentPlanService.release_from_vision"
        ) as mock_release,
        patch(
            "hope.apps.payment.services.payment_plan_services.PaymentPlanService.execute_update_status_action"
        ) as mock_send_to_pg,
        patch.object(PaymentPlan, "can_send_to_payment_gateway", new_callable=PropertyMock, return_value=False),
        django_assert_num_queries(6),
    ):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-RETRY",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )

    assert vision_payment_plan.vision_status == VisionStatus.RELEASED.value
    assert vision_payment_plan.sent_to_vision is True
    assert list(vision_payment_plan.funds_commitment_headers.all()) == [matching_fc_items[0].funds_commitment_header]
    mock_release.assert_called_once_with(None)
    mock_send_to_pg.assert_not_called()


def test_process_callback_ignores_plan_that_is_not_waiting_for_vision(
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-UNEXPECTED",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )

    assert vision_payment_plan.status == PaymentPlan.Status.IN_REVIEW
    assert vision_payment_plan.vision_data == {}
    assert not vision_payment_plan.funds_commitment_headers.exists()


@pytest.mark.parametrize("payment_plan_status", [PaymentPlan.Status.LOCKED_FSP, PaymentPlan.Status.ABORTED])
def test_process_callback_ignores_plan_that_has_left_review(
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    payment_plan_status: str,
    django_assert_num_queries,
) -> None:
    vision_payment_plan.status = payment_plan_status
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)

    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-LATE",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )

    assert vision_payment_plan.vision_status == VisionStatus.WAITING_FOR_CALLBACK.value
    assert not vision_payment_plan.funds_commitment_headers.exists()


def test_process_callback_does_not_change_released_plan(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    vision_payment_plan.status = PaymentPlan.Status.FINISHED
    vision_payment_plan.internal_data = {
        "vision": {
            "vision_id": "VISION-1",
            "fc_numbers": ["FC123"],
            "status": VisionStatus.RELEASED.value,
        }
    }

    with django_assert_num_queries(0):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-2",
            vision_result="ERROR",
            fc_numbers=["FC999"],
        )

    assert vision_payment_plan.vision_data == {
        "vision_id": "VISION-1",
        "fc_numbers": ["FC123"],
        "status": VisionStatus.RELEASED.value,
    }


def test_existing_accepted_plan_without_vision_state_remains_on_manual_delivery_path(
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    vision_enabled_payment_plan.status = PaymentPlan.Status.ACCEPTED
    vision_enabled_payment_plan.internal_data = {}

    assert vision_enabled_payment_plan.vision_integration_enabled is True
    assert vision_enabled_payment_plan.vision_managed is False


def test_callback_log_without_workflow_state_does_not_make_plan_vision_managed(
    vision_payment_plan: PaymentPlan,
) -> None:
    vision_payment_plan.status = PaymentPlan.Status.ACCEPTED
    vision_payment_plan.internal_data = {"vision": {"log": [{"type": VisionLogEntryType.PUSH_NOTIFICATION.value}]}}

    assert vision_payment_plan.vision_managed is False


def test_disabled_vision_flag_makes_existing_workflow_not_managed(
    vision_disabled_payment_plan: PaymentPlan,
) -> None:
    payment_plan = vision_disabled_payment_plan
    payment_plan.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.WAITING_FOR_CALLBACK.value,
            "vision_id": "VISION-1",
        }
    }

    assert payment_plan.vision_integration_enabled is False
    assert payment_plan.vision_managed is False


def test_callback_does_not_process_when_vision_flag_is_disabled(
    vision_disabled_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    payment_plan = vision_disabled_payment_plan
    payment_plan.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.WAITING_FOR_CALLBACK.value,
        }
    }

    with django_assert_num_queries(1):
        VisionService.process_callback(
            payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )

    assert payment_plan.vision_data == {
        "sent": True,
        "status": VisionStatus.WAITING_FOR_CALLBACK.value,
    }


def test_disabled_vision_flag_keeps_stored_fc_failure_log_only(
    vision_disabled_payment_plan_with_fc_failure: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(1):
        VisionService.process_callback(
            vision_disabled_payment_plan_with_fc_failure,
            vision_payment_plan_id="VISION-1",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )


def test_instruction_managed_plan_is_excluded_from_vision(
    instruction_managed_payment_plan: PaymentPlan,
) -> None:
    assert instruction_managed_payment_plan.vision_integration_enabled is False
    assert instruction_managed_payment_plan.can_send_to_vision is False
    assert instruction_managed_payment_plan.vision_managed is False


def test_follow_up_plan_is_excluded_from_vision(follow_up_vision_payment_plan: PaymentPlan) -> None:
    assert follow_up_vision_payment_plan.vision_integration_enabled is False
    assert follow_up_vision_payment_plan.can_send_to_vision is False
    assert follow_up_vision_payment_plan.vision_managed is False


@pytest.mark.parametrize(
    "plan_type",
    [PaymentPlan.PlanType.TOP_UP, PaymentPlan.PlanType.TOP_UP_AMENDMENT],
)
def test_top_up_plan_uses_vision_when_enabled(
    vision_enabled_payment_plan: PaymentPlan,
    plan_type: str,
) -> None:
    vision_enabled_payment_plan.plan_type = plan_type

    assert vision_enabled_payment_plan.vision_integration_enabled is True
    assert vision_enabled_payment_plan.can_send_to_vision is True
    assert vision_enabled_payment_plan.vision_managed is True


def test_send_result_merges_callback_state_instead_of_overwriting_it(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    vision_payment_plan.internal_data = {
        "vision": {
            "status": VisionStatus.WAITING_FOR_CALLBACK.value,
        }
    }
    vision_payment_plan.save(update_fields=["internal_data"])
    stale_payment_plan = PaymentPlan.objects.get(pk=vision_payment_plan.pk)

    vision_payment_plan.status = PaymentPlan.Status.ACCEPTED
    vision_payment_plan.internal_data = {
        "vision": {
            "status": VisionStatus.RELEASED.value,
            "vision_id": "VISION-1",
            "fc_numbers": ["FC123"],
            "log": [{"type": VisionLogEntryType.PUSH_NOTIFICATION.value}],
        }
    }
    vision_payment_plan.save(update_fields=["status", "internal_data"])
    send_log = {
        "type": VisionLogEntryType.API_CALL.value,
        "response": {"status": "ok"},
    }

    with django_assert_num_queries(4):
        VisionAPI._persist_result(
            stale_payment_plan,
            send_log,
            VisionStatus.WAITING_FOR_CALLBACK,
            initial_request_succeeded=True,
        )

    stale_payment_plan.refresh_from_db()
    assert stale_payment_plan.vision_data["status"] == VisionStatus.RELEASED.value
    assert stale_payment_plan.vision_data["vision_id"] == "VISION-1"
    assert stale_payment_plan.vision_data["fc_numbers"] == ["FC123"]
    assert "sent" not in stale_payment_plan.vision_data
    assert [entry["type"] for entry in stale_payment_plan.vision_data["log"]] == [
        VisionLogEntryType.PUSH_NOTIFICATION.value,
        VisionLogEntryType.API_CALL.value,
    ]


def test_send_result_preserves_callback_failure_and_records_successful_send(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    vision_payment_plan.internal_data = {
        "vision": {
            "status": VisionStatus.FC_NOT_FOUND.value,
            "vision_id": "VISION-1",
            "fc_numbers": ["UNKNOWN"],
            "log": [{"type": VisionLogEntryType.PUSH_NOTIFICATION.value}],
        }
    }
    vision_payment_plan.save(update_fields=["internal_data"])
    send_log = {
        "type": VisionLogEntryType.API_CALL.value,
        "response": {"status": "ok"},
    }

    with django_assert_num_queries(4):
        VisionAPI._persist_result(
            vision_payment_plan,
            send_log,
            VisionStatus.WAITING_FOR_CALLBACK,
            initial_request_succeeded=True,
        )

    vision_payment_plan.refresh_from_db()
    assert vision_payment_plan.vision_data["status"] == VisionStatus.FC_NOT_FOUND.value
    assert vision_payment_plan.vision_data["sent"] is True
    assert vision_payment_plan.vision_data["vision_id"] == "VISION-1"
    assert vision_payment_plan.vision_data["fc_numbers"] == ["UNKNOWN"]
    assert [entry["type"] for entry in vision_payment_plan.vision_data["log"]] == [
        VisionLogEntryType.PUSH_NOTIFICATION.value,
        VisionLogEntryType.API_CALL.value,
    ]


def test_manual_fc_recovery_is_disabled_when_vision_flag_is_disabled(
    vision_disabled_payment_plan_with_fc_failure: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(1):
        can_recover = VisionService.can_recover_with_funds_commitment_headers(
            vision_disabled_payment_plan_with_fc_failure
        )

    assert can_recover is False


def test_manual_fc_recovery_is_available_when_vision_send_failed(
    vision_send_failed_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(1):
        can_recover = VisionService.can_recover_with_funds_commitment_headers(vision_send_failed_payment_plan)

    assert can_recover is True


def test_manual_fc_recovery_is_available_when_waiting_without_send_confirmation(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)

    with django_assert_num_queries(1):
        can_recover = VisionService.can_recover_with_funds_commitment_headers(vision_payment_plan)

    assert vision_payment_plan.sent_to_vision is False
    assert can_recover is True


def test_manual_fc_recovery_is_available_after_payment_plan_created_acknowledgement(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.PP_CREATED)

    with django_assert_num_queries(1):
        can_recover = VisionService.can_recover_with_funds_commitment_headers(vision_payment_plan)

    assert can_recover is True


@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
@patch("hope.apps.payment.services.payment_plan_services.update_exchange_rate_on_release_payments_async_task")
@patch("hope.apps.payment.services.payment_plan_services.log_create")
@patch("hope.apps.payment.services.payment_plan_services.log_payment_plan_approval")
def test_release_from_vision_uses_payment_plan_creator(
    mock_approval_log,
    mock_activity_log,
    mock_exchange_rate,
    mock_notification,
    vision_payment_plan: PaymentPlan,
) -> None:
    PaymentPlanService(vision_payment_plan).release_from_vision()

    vision_payment_plan.refresh_from_db()
    release = vision_payment_plan.approval_process.first().approvals.get(type=Approval.FINANCE_RELEASE)
    assert vision_payment_plan.status == PaymentPlan.Status.ACCEPTED
    assert release.created_by == vision_payment_plan.created_by
    assert release.comment is None
    assert mock_notification.call_count == 1
    assert mock_notification.call_args.args[:3] == (
        vision_payment_plan,
        PaymentPlan.Action.REVIEW.value,
        str(vision_payment_plan.created_by_id),
    )
    assert datetime.fromisoformat(mock_notification.call_args.args[3]).tzinfo is not None


@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
@patch("hope.apps.payment.services.payment_plan_services.update_exchange_rate_on_release_payments_async_task")
@patch("hope.apps.payment.services.payment_plan_services.log_create")
@patch("hope.apps.payment.services.payment_plan_services.log_payment_plan_approval")
@patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI")
def test_release_from_vision_arrange_ad_title_act_release_assert_creator_name_and_ad_title_stored(
    mock_graph,
    mock_approval_log,
    mock_activity_log,
    mock_exchange_rate,
    mock_notification,
    vision_payment_plan_with_named_creator: PaymentPlan,
) -> None:
    mock_graph.return_value.get_user_data.return_value = {"jobTitle": "Finance Officer"}

    PaymentPlanService(vision_payment_plan_with_named_creator).release_from_vision()

    release = vision_payment_plan_with_named_creator.approval_process.first().approvals.get(
        type=Approval.FINANCE_RELEASE
    )
    assert release.created_by == vision_payment_plan_with_named_creator.created_by
    assert release.created_by_name == "Anna Nowak"
    assert release.created_by_job_title == "Finance Officer"
    assert release.created_by_job_title_source == "AD"
    mock_graph.return_value.get_user_data.assert_called_once_with(
        email=vision_payment_plan_with_named_creator.created_by.email
    )


@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
@patch("hope.apps.payment.services.payment_plan_services.update_exchange_rate_on_release_payments_async_task")
@patch("hope.apps.payment.services.payment_plan_services.log_create")
@patch("hope.apps.payment.services.payment_plan_services.log_payment_plan_approval")
@patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI")
def test_release_from_vision_arrange_prebuilt_snapshot_act_release_assert_snapshot_stored_without_ad_lookup(
    mock_graph,
    mock_approval_log,
    mock_activity_log,
    mock_exchange_rate,
    mock_notification,
    vision_payment_plan_with_named_creator: PaymentPlan,
) -> None:
    snapshot = ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")

    PaymentPlanService(vision_payment_plan_with_named_creator).release_from_vision(snapshot)

    release = vision_payment_plan_with_named_creator.approval_process.first().approvals.get(
        type=Approval.FINANCE_RELEASE
    )
    assert release.created_by_name == "Anna Nowak"
    assert release.created_by_job_title == "Finance Officer"
    assert release.created_by_job_title_source == "AD"
    mock_graph.assert_not_called()


def test_release_from_vision_rejects_non_review_plan(
    accepted_vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0), pytest.raises(ValidationError, match="Only an in-review"):
        PaymentPlanService(accepted_vision_payment_plan).release_from_vision()


def test_release_from_vision_requires_approval_process(
    vision_payment_plan_without_approval: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(1), pytest.raises(ValidationError, match="Approval Process object not found"):
        PaymentPlanService(vision_payment_plan_without_approval).release_from_vision()


def test_manual_review_is_rejected_for_vision_managed_plan(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(1), pytest.raises(ValidationError, match="released automatically"):
        PaymentPlanService(vision_payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.REVIEW},
            user=vision_payment_plan.created_by,
        )


@patch("hope.apps.payment.services.payment_plan_services.PaymentPlanService.execute_update_status_action")
@patch("hope.apps.payment.services.payment_plan_services.PaymentPlanService.release_from_vision")
def test_process_callback_assigns_fc_releases_and_sends_to_pg(
    mock_release,
    mock_send_to_pg,
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    django_assert_num_queries,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)
    with (
        patch("hope.contrib.vision.services.log_create") as mock_activity_log,
        patch.object(PaymentPlan, "can_send_to_payment_gateway", new_callable=PropertyMock, return_value=True),
        django_assert_num_queries(6),
    ):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result="SUCCESS",
            fc_numbers=["FC123"],
        )

    mock_release.assert_called_once_with(None)
    mock_send_to_pg.assert_called_once_with(
        input_data={"action": PaymentPlan.Action.SEND_TO_PAYMENT_GATEWAY},
        user=vision_payment_plan.created_by,
    )
    assert mock_activity_log.call_args.kwargs["user"] == vision_payment_plan.created_by
    assert mock_activity_log.call_args.kwargs["programs"] == vision_payment_plan.program.pk
    assert vision_payment_plan.vision_status == VisionStatus.RELEASED.value


@pytest.mark.parametrize("vision_result", ["SUCCESS", "FC CREATE"])
@patch("hope.apps.payment.services.payment_plan_services.PaymentPlanService.execute_update_status_action")
@patch("hope.apps.payment.services.payment_plan_services.PaymentPlanService.release_from_vision")
def test_process_callback_assigns_fc_releases_without_pg_send(
    mock_release,
    mock_send_to_pg,
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    django_assert_num_queries,
    vision_result: str,
) -> None:
    VisionService.set_status(vision_payment_plan, VisionStatus.WAITING_FOR_CALLBACK)
    snapshot = ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")
    with (
        patch.object(PaymentPlan, "can_send_to_payment_gateway", new_callable=PropertyMock, return_value=False),
        django_assert_num_queries(6),
    ):
        VisionService.process_callback(
            vision_payment_plan,
            vision_payment_plan_id="VISION-1",
            vision_result=vision_result,
            fc_numbers=["FC123"],
            actor_snapshot=snapshot,
        )

    mock_release.assert_called_once_with(snapshot)
    mock_send_to_pg.assert_not_called()
    assert vision_payment_plan.vision_status == VisionStatus.RELEASED.value


@patch("hope.apps.payment.services.payment_plan_services.PaymentPlanService.execute_update_status_action")
@patch("hope.apps.payment.services.payment_plan_services.PaymentPlanService.release_from_vision")
def test_manual_fc_header_recovery_assigns_selected_headers_and_continues_automatic_flow(
    mock_release,
    mock_send_to_pg,
    vision_payment_plan: PaymentPlan,
    matching_fc_items: list,
    django_assert_num_queries,
) -> None:
    selected_header = matching_fc_items[0].funds_commitment_header
    vision_payment_plan.internal_data = {
        "vision": {
            "sent": True,
            "status": VisionStatus.FC_NOT_FOUND.value,
        }
    }

    snapshot = ActorSnapshot(name="Anna Nowak", job_title="Finance Officer", job_title_source="AD")

    with (
        patch("hope.contrib.vision.services.log_create") as mock_activity_log,
        patch.object(PaymentPlan, "can_send_to_payment_gateway", new_callable=PropertyMock, return_value=True),
        django_assert_num_queries(6),
    ):
        VisionService.recover_with_funds_commitment_headers(vision_payment_plan, [selected_header], snapshot)

    assert list(vision_payment_plan.funds_commitment_headers.all()) == [selected_header]
    assert vision_payment_plan.vision_status == VisionStatus.RELEASED.value
    mock_release.assert_called_once_with(snapshot)
    mock_send_to_pg.assert_called_once_with(
        input_data={"action": PaymentPlan.Action.SEND_TO_PAYMENT_GATEWAY},
        user=vision_payment_plan.created_by,
    )
    mock_activity_log.assert_called_once()


def test_manual_fc_header_recovery_rejects_ineligible_plan(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0), pytest.raises(FundsCommitmentAssignmentError) as error:
        VisionService.recover_with_funds_commitment_headers(vision_payment_plan, [])

    assert error.value.status == VisionStatus.CALLBACK_FAILED
    assert error.value.error_code == VisionErrorCode.FC_CONFLICT


def test_assign_selected_funds_commitment_headers_rejects_empty_selection(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    with django_assert_num_queries(0), pytest.raises(FundsCommitmentAssignmentError) as error:
        VisionService.assign_selected_funds_commitment_headers(vision_payment_plan, [])

    assert error.value.status == VisionStatus.FC_NOT_FOUND


def test_assign_selected_funds_commitment_headers_rejects_header_without_matching_business_area(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    FundsCommitmentItemFactory(funds_commitment_header=header, office=None)

    with django_assert_num_queries(1), pytest.raises(FundsCommitmentAssignmentError) as error:
        VisionService.assign_selected_funds_commitment_headers(vision_payment_plan, [header])

    assert error.value.status == VisionStatus.FC_NOT_FOUND


def test_assign_selected_funds_commitment_headers_accepts_multiple_headers(
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    first_header = FundsCommitmentHeaderFactory(funds_commitment_number="FC123")
    second_header = FundsCommitmentHeaderFactory(funds_commitment_number="FC456")
    FundsCommitmentItemFactory(funds_commitment_header=first_header, office=vision_payment_plan.business_area)
    FundsCommitmentItemFactory(funds_commitment_header=second_header, office=vision_payment_plan.business_area)

    with django_assert_num_queries(4):
        VisionService.assign_selected_funds_commitment_headers(
            vision_payment_plan,
            [first_header, second_header],
        )

    assert set(vision_payment_plan.funds_commitment_headers.all()) == {first_header, second_header}


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_send_payment_plan_to_vision_task_calls_api(
    mock_vision_api,
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    job = MagicMock(config={"payment_plan_id": str(vision_enabled_payment_plan.pk)})

    send_payment_plan_to_vision_async_task_action(job)

    sent_payment_plan = mock_vision_api.return_value.send_payment_plan.call_args.args[0]
    assert sent_payment_plan.pk == vision_enabled_payment_plan.pk


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_notify_payment_plan_status_to_vision_task_calls_api(
    mock_vision_api,
    vision_enabled_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    job = MagicMock(
        config={
            "payment_plan_id": str(vision_enabled_payment_plan.pk),
            "vision_status": "ABORTED",
        }
    )

    with django_assert_num_queries(1):
        notify_payment_plan_status_to_vision_async_task_action(job)

    notified_payment_plan, notified_status = mock_vision_api.return_value.notify_payment_plan_status.call_args.args
    assert notified_payment_plan.pk == vision_enabled_payment_plan.pk
    assert notified_status == "ABORTED"


@patch("hope.models.AsyncJob.requeue")
def test_notify_payment_plan_status_to_vision_queues_non_blocking_job(
    mock_requeue,
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    notify_payment_plan_status_to_vision_async_task(
        vision_enabled_payment_plan,
        str(vision_enabled_payment_plan.created_by_id),
        "REJECTED",
    )

    mock_requeue.assert_called_once_with(
        instance=vision_enabled_payment_plan,
        owner_id=str(vision_enabled_payment_plan.created_by_id),
        job_name="notify_payment_plan_rejected_to_vision",
        action="hope.contrib.vision.tasks.notify_payment_plan_status_to_vision_async_task_action",
        config={
            "payment_plan_id": str(vision_enabled_payment_plan.pk),
            "vision_status": "REJECTED",
        },
        group_key="payment",
        description=f"Notify Vision that payment plan {vision_enabled_payment_plan.pk} is REJECTED",
    )


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_notify_payment_plan_closure_to_vision_task_calls_api(
    mock_vision_api,
    closed_sent_vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    job = MagicMock(config={"payment_plan_id": str(closed_sent_vision_payment_plan.pk)})

    with django_assert_num_queries(1):
        notify_payment_plan_closure_to_vision_async_task_action(job)

    notified_payment_plan = mock_vision_api.return_value.notify_payment_plan_closure.call_args.args[0]
    kwargs = mock_vision_api.return_value.notify_payment_plan_closure.call_args.kwargs
    assert notified_payment_plan.pk == closed_sent_vision_payment_plan.pk
    assert kwargs["total_amount_reconciled"] == closed_sent_vision_payment_plan.total_delivered_quantity
    assert kwargs["closure_date"] == closed_sent_vision_payment_plan.status_date


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_notify_payment_plan_closure_to_vision_task_skips_non_closed_plan(
    mock_vision_api,
    non_closed_sent_vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    job = MagicMock(config={"payment_plan_id": str(non_closed_sent_vision_payment_plan.pk)})

    with django_assert_num_queries(1):
        notify_payment_plan_closure_to_vision_async_task_action(job)

    mock_vision_api.assert_not_called()


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_notify_payment_plan_closure_to_vision_task_skips_successful_notification(
    mock_vision_api,
    closure_notified_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    job = MagicMock(config={"payment_plan_id": str(closure_notified_payment_plan.pk)})

    with django_assert_num_queries(1):
        notify_payment_plan_closure_to_vision_async_task_action(job)

    mock_vision_api.assert_not_called()


@patch("hope.models.AsyncJob.requeue")
def test_notify_payment_plan_closure_to_vision_queues_non_blocking_job(
    mock_requeue,
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    notify_payment_plan_closure_to_vision_async_task(
        vision_enabled_payment_plan,
        str(vision_enabled_payment_plan.created_by_id),
    )

    mock_requeue.assert_called_once_with(
        instance=vision_enabled_payment_plan,
        owner_id=str(vision_enabled_payment_plan.created_by_id),
        job_name="notify_payment_plan_closure_to_vision",
        action="hope.contrib.vision.tasks.notify_payment_plan_closure_to_vision_async_task_action",
        config={"payment_plan_id": str(vision_enabled_payment_plan.pk)},
        group_key="payment",
        description=f"Notify Vision that payment plan {vision_enabled_payment_plan.pk} was closed",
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
        (PaymentPlan.Status.FINISHED, True, [], False),
        (PaymentPlan.Status.CLOSED, False, [], False),
    ],
)
def test_can_notify_vision_of_closure(
    vision_enabled_payment_plan: PaymentPlan,
    status: PaymentPlan.Status,
    sent: bool,
    log: list,
    expected: bool,
) -> None:
    vision_enabled_payment_plan.status = status
    vision_enabled_payment_plan.internal_data = {"vision": {"sent": sent, "log": log}}
    vision_enabled_payment_plan.save(update_fields=["status", "internal_data"])

    assert VisionService.can_notify_vision_of_closure(vision_enabled_payment_plan) is expected


def test_closure_notification_entries_non_dict_vision_data_returns_empty(
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    vision_enabled_payment_plan.internal_data = {"vision": "not-a-dict"}
    assert VisionService.closure_notification_entries(vision_enabled_payment_plan) == []


def test_closure_notification_entries_skips_non_dict_log_entries(
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    entry = {
        "type": VisionLogEntryType.CLOSURE_NOTIFICATION.value,
        "payload": {},
        "response": {"status": "ok"},
    }
    vision_enabled_payment_plan.internal_data = {"vision": {"sent": True, "log": ["oops", entry]}}
    assert VisionService.closure_notification_entries(vision_enabled_payment_plan) == [entry]


def test_can_notify_vision_of_closure_ignores_non_closure_log_entries(
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    vision_enabled_payment_plan.status = PaymentPlan.Status.CLOSED
    vision_enabled_payment_plan.internal_data = {
        "vision": {
            "sent": True,
            "log": [
                {
                    "type": VisionLogEntryType.API_CALL.value,
                    "payload": {},
                    "response": {"error": "api call failed"},
                }
            ],
        }
    }
    vision_enabled_payment_plan.save(update_fields=["status", "internal_data"])
    assert VisionService.can_notify_vision_of_closure(vision_enabled_payment_plan) is True


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_send_payment_plan_to_vision_task_skips_ineligible_plan(
    mock_vision_api,
    vision_disabled_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    job = MagicMock(config={"payment_plan_id": str(vision_disabled_payment_plan.pk)})

    with django_assert_num_queries(4):
        send_payment_plan_to_vision_async_task_action(job)

    mock_vision_api.assert_not_called()


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_send_payment_plan_to_vision_task_rechecks_status_under_lock(
    mock_vision_api,
    vision_enabled_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    vision_enabled_payment_plan.status = PaymentPlan.Status.ABORTED
    vision_enabled_payment_plan.save(update_fields=["status"])
    job = MagicMock(config={"payment_plan_id": str(vision_enabled_payment_plan.pk)})

    with django_assert_num_queries(3):
        send_payment_plan_to_vision_async_task_action(job)

    mock_vision_api.assert_not_called()
    vision_enabled_payment_plan.refresh_from_db()
    assert vision_enabled_payment_plan.vision_status == VisionStatus.NOT_SENT.value


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_send_payment_plan_to_vision_task_records_failure(
    mock_vision_api,
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    mock_vision_api.side_effect = VisionAPIMissingCredentialsError("Missing credentials")
    job = MagicMock(config={"payment_plan_id": str(vision_enabled_payment_plan.pk)})

    with pytest.raises(VisionAPIMissingCredentialsError):
        send_payment_plan_to_vision_async_task_action(job)

    vision_enabled_payment_plan.refresh_from_db()
    assert vision_enabled_payment_plan.vision_status == VisionStatus.SEND_FAILED.value


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_send_payment_plan_to_vision_task_does_not_duplicate_persisted_failure_log(
    mock_vision_api,
    vision_enabled_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    def persist_failure_then_raise(payment_plan: PaymentPlan) -> None:
        persisted_payment_plan = PaymentPlan.objects.get(pk=payment_plan.pk)
        persisted_payment_plan.internal_data = {
            "vision": {
                "status": VisionStatus.SEND_FAILED.value,
                "log": [{"type": VisionLogEntryType.API_CALL.value}],
            }
        }
        PaymentPlan.objects.filter(pk=persisted_payment_plan.pk).update(
            internal_data=persisted_payment_plan.internal_data
        )
        raise VisionAPIError("Vision request failed")

    mock_vision_api.return_value.send_payment_plan.side_effect = persist_failure_then_raise
    job = MagicMock(config={"payment_plan_id": str(vision_enabled_payment_plan.pk)})

    with django_assert_num_queries(23), pytest.raises(VisionAPIError):
        send_payment_plan_to_vision_async_task_action(job)

    vision_enabled_payment_plan.refresh_from_db()
    assert vision_enabled_payment_plan.vision_data["log"] == [{"type": VisionLogEntryType.API_CALL.value}]


@patch("hope.contrib.vision.tasks.VisionAPI")
def test_send_payment_plan_to_vision_task_preserves_completed_callback_state(
    mock_vision_api,
    vision_enabled_payment_plan: PaymentPlan,
) -> None:
    def complete_callback_then_fail(payment_plan: PaymentPlan) -> None:
        persisted_payment_plan = PaymentPlan.objects.get(pk=payment_plan.pk)
        persisted_payment_plan.status = PaymentPlan.Status.ACCEPTED
        persisted_payment_plan.internal_data = {
            "vision": {
                "status": VisionStatus.RELEASED.value,
                "vision_id": "VISION-1",
                "fc_numbers": ["FC123"],
            }
        }
        persisted_payment_plan.save(update_fields=["status", "internal_data"])
        raise VisionAPIError("Request timed out after callback")

    mock_vision_api.return_value.send_payment_plan.side_effect = complete_callback_then_fail
    job = MagicMock(config={"payment_plan_id": str(vision_enabled_payment_plan.pk)})

    with pytest.raises(VisionAPIError):
        send_payment_plan_to_vision_async_task_action(job)

    vision_enabled_payment_plan.refresh_from_db()
    assert vision_enabled_payment_plan.vision_status == VisionStatus.RELEASED.value


@patch("hope.contrib.vision.tasks.AsyncJob.requeue")
def test_send_payment_plan_to_vision_task_requeues_async_job(
    mock_requeue,
    vision_payment_plan: PaymentPlan,
    django_assert_num_queries,
) -> None:
    expected_job = MagicMock(spec=AsyncJob)
    mock_requeue.return_value = expected_job

    with django_assert_num_queries(0):
        job = send_payment_plan_to_vision_async_task(vision_payment_plan, str(vision_payment_plan.created_by_id))

    assert job == expected_job
    mock_requeue.assert_called_once_with(
        instance=vision_payment_plan,
        owner_id=str(vision_payment_plan.created_by_id),
        job_name="send_payment_plan_to_vision_async_task",
        action="hope.contrib.vision.tasks.send_payment_plan_to_vision_async_task_action",
        config={"payment_plan_id": str(vision_payment_plan.pk)},
        group_key="payment",
        description=f"Send payment plan {vision_payment_plan.pk} to Vision",
    )

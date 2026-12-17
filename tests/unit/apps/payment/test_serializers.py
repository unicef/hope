from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import Mock

import pytest

from extras.test_utils.factories import (
    ApprovalFactory,
    ApprovalProcessFactory,
    AreaFactory,
    BusinessAreaFactory,
    CurrencyFactory,
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    FollowUpInstructionFactory,
    FundsCommitmentFactory,
    HouseholdFactory,
    IndividualFactory,
    PaymentFactory,
    PaymentHouseholdSnapshotFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    PaymentPlanPurposeFactory,
    ProgramCycleFactory,
    ProgramFactory,
    RoleAssignmentFactory,
    RoleFactory,
    UserFactory,
)
from hope.apps.account.permissions import Permissions
from hope.apps.household.const import ROLE_ALTERNATE, ROLE_PRIMARY
from hope.apps.payment.api.serializers import (
    ApprovalProcessSerializer,
    FollowUpInstructionDetailSerializer,
    PaymentListDetailSerializer,
    PaymentListListSerializer,
    PaymentPlanDetailSerializer,
    PaymentRowSerializer,
    PaymentVerificationPlanDetailsSerializer,
    PaymentVerificationPlanListSerializer,
    PendingPaymentSerializer,
    VolumeByDeliveryMechanismSerializer,
)
from hope.contrib.vision.models import FundsCommitmentItem
from hope.models import (
    Approval,
    FinancialServiceProvider,
    FollowUpInstruction,
    Payment,
    PaymentList,
    PaymentPlan,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area() -> Any:
    return BusinessAreaFactory(code="BA01")


@pytest.fixture
def user() -> Any:
    return UserFactory(first_name="Test", last_name="User")


@pytest.fixture
def pending_payment_context(business_area: Any, user: Any) -> dict[str, Any]:
    program = ProgramFactory(business_area=business_area)
    payment_list = PaymentListFactory(created_by=user, program_cycle=ProgramCycleFactory(program=program))
    program = payment_list.program_cycle.program
    admin2 = AreaFactory(name="New admin22")
    hoh = IndividualFactory(household=None, business_area=business_area, program=program)
    household = HouseholdFactory(
        admin2=admin2,
        head_of_household=hoh,
        size=2,
        program=program,
        business_area=business_area,
    )
    payment = PaymentFactory(
        parent=payment_list,
        household=household,
        head_of_household=hoh,
        collector=hoh,
        vulnerability_score=123.012,
    )
    return {
        "payment": payment,
        "household": household,
    }


@pytest.fixture
def payment_row_context(business_area: Any, user: Any) -> dict[str, Any]:
    program = ProgramFactory(business_area=business_area)
    payment_list = PaymentListFactory(created_by=user, program_cycle=ProgramCycleFactory(program=program))
    program = payment_list.program_cycle.program
    school_supplies = PaymentPlanPurposeFactory(name="School Supplies")
    emergency_cash = PaymentPlanPurposeFactory(name="Emergency Cash")
    program.payment_plan_purposes.add(school_supplies, emergency_cash)
    payment_list.payment_plan_purposes.set([school_supplies, emergency_cash])
    admin2 = AreaFactory(name="New admin22")
    hoh = IndividualFactory(household=None, business_area=business_area, program=program)
    household = HouseholdFactory(
        admin2=admin2,
        head_of_household=hoh,
        size=2,
        program=program,
        business_area=business_area,
    )
    payment = PaymentFactory(
        parent=payment_list,
        household=household,
        head_of_household=hoh,
        collector=hoh,
        vulnerability_score=123.012,
        entitlement_quantity=99,
        delivered_quantity=88,
        delivery_date=datetime(2024, 1, 2, 13, 30, tzinfo=UTC),
        financial_service_provider=FinancialServiceProviderFactory(name="FSP 1"),
        fsp_auth_code="AUTH_123",
    )
    return {
        "payment": payment,
        "household": household,
        "user": user,
        "business_area": business_area,
    }


@pytest.fixture
def payment_list_list_context(business_area: Any, user: Any) -> dict[str, Any]:
    program = ProgramFactory(business_area=business_area)
    payment_list = PaymentListFactory(
        created_by=user,
        program_cycle=ProgramCycleFactory(program=program),
        dispersion_start_date=None,
        dispersion_end_date=None,
    )
    return {"payment_list": payment_list, "user": user}


@pytest.fixture
def payment_list_detail_context(business_area: Any, user: Any) -> dict[str, Any]:
    program = ProgramFactory(business_area=business_area)
    payment_list = PaymentListFactory(
        created_by=user,
        program_cycle=ProgramCycleFactory(program=program, end_date=date(2030, 1, 2)),
        dispersion_start_date=None,
        dispersion_end_date=None,
        start_date=datetime(2024, 1, 2, 13, 30, tzinfo=UTC),
        end_date=datetime(2024, 2, 3, 18, 45, tzinfo=UTC),
    )
    program = payment_list.program_cycle.program
    admin2 = AreaFactory(name="New for PP details")
    hoh = IndividualFactory(household=None, business_area=business_area, program=program)
    household = HouseholdFactory(
        admin2=admin2,
        head_of_household=hoh,
        size=2,
        program=program,
        business_area=business_area,
    )
    payment = PaymentFactory(
        parent=payment_list,
        household=household,
        head_of_household=hoh,
        collector=hoh,
        vulnerability_score=999.012,
        entitlement_quantity=100,
        delivered_quantity=155,
        financial_service_provider=FinancialServiceProviderFactory(
            name="FSP ABC",
            communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_XLSX,
        ),
    )
    fsp_xlsx = payment.financial_service_provider
    fsp_api = FinancialServiceProviderFactory(
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
        payment_gateway_id="123id",
    )
    payment_list.payment_plan.financial_service_provider = fsp_xlsx
    payment_list.payment_plan.save(update_fields=["financial_service_provider"])
    payment_list.delivery_mechanism = DeliveryMechanismFactory()
    payment_list.save()
    return {
        "payment_list": payment_list,
        "fsp_xlsx": fsp_xlsx,
        "fsp_api": fsp_api,
        "user": user,
        "business_area": business_area,
    }


@pytest.fixture
def payment_list_pending_breakdown_context(
    payment_list_detail_context: dict[str, Any],
) -> dict[str, Any]:
    payment_list = payment_list_detail_context["payment_list"]
    PaymentFactory(parent=payment_list, status=Payment.STATUS_SENT_TO_PG)
    PaymentFactory(parent=payment_list, status=Payment.STATUS_SENT_TO_FSP)
    return payment_list_detail_context


@pytest.fixture
def vision_payment_list_detail_context(payment_list_detail_context: dict[str, Any]) -> dict[str, Any]:
    from flags.models import FlagState

    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
        required=False,
    )
    payment_list = payment_list_detail_context["payment_list"]
    payment_list.business_area.vision_integration_active = True
    payment_list.business_area.save(update_fields=["vision_integration_active"])
    payment_list.status = PaymentList.Status.IN_REVIEW
    payment_list.save(update_fields=["status"])
    group = payment_list.payment_plan
    group.status = group.Status.IN_REVIEW
    group.save(update_fields=["status"])
    return payment_list_detail_context


@pytest.fixture
def approval_process_context(business_area: Any, user: Any) -> dict[str, Any]:
    program = ProgramFactory(business_area=business_area)
    payment_list = PaymentListFactory(
        created_by=user,
        program_cycle=ProgramCycleFactory(program=program),
        dispersion_start_date=None,
        dispersion_end_date=None,
    )
    approval_process = ApprovalProcessFactory(payment_list=payment_list)
    ApprovalFactory(
        approval_process=approval_process,
        type=Approval.APPROVAL,
        created_by=None,
    )
    ApprovalFactory(
        approval_process=approval_process,
        type=Approval.REJECT,
        created_by=user,
    )
    return {"approval_process": approval_process, "user": user, "payment_list": payment_list}


@pytest.fixture
def snapshot_approval_process_context(business_area: Any, user: Any) -> dict[str, Any]:
    program = ProgramFactory(business_area=business_area)
    payment_plan = PaymentPlanFactory(created_by=user, cycle=ProgramCycleFactory(program=program))
    approval_process = ApprovalProcessFactory(
        payment_plan=payment_plan,
        sent_for_approval_by=user,
        sent_for_approval_by_name="Old Name",
        sent_for_approval_by_job_title="Old Title",
        sent_for_approval_by_job_title_source="AD",
        sent_for_authorization_by=user,
        sent_for_authorization_by_name="Old Name",
        sent_for_authorization_by_job_title="",
        sent_for_authorization_by_job_title_source="USER_RECORD",
        sent_for_finance_release_by=user,
        sent_for_closure_by=user,
        sent_for_closure_by_name="Old Name",
        sent_for_closure_by_job_title="Closure Title",
        sent_for_closure_by_job_title_source="AD",
        sent_for_closure_date=datetime(2030, 5, 6, 10, 30, tzinfo=UTC),
    )
    ApprovalFactory(
        approval_process=approval_process,
        type=Approval.APPROVAL,
        created_by=user,
        created_by_name="Old Name",
        created_by_job_title="Old Title",
        created_by_job_title_source="AD",
    )
    ApprovalFactory(
        approval_process=approval_process,
        type=Approval.AUTHORIZATION,
        created_by=user,
        created_by_name="Old Name",
        created_by_job_title="",
        created_by_job_title_source="USER_RECORD",
    )
    return {"approval_process": approval_process, "user": user, "payment_plan": payment_plan}


@pytest.fixture
def closed_payment_list_with_snapshot(business_area: Any, user: Any) -> PaymentList:
    return PaymentListFactory(
        created_by=user,
        program_cycle=ProgramCycleFactory(program=ProgramFactory(business_area=business_area)),
        status=PaymentList.Status.CLOSED,
        closed_by=user,
        closed_by_name="Old Name",
        closed_by_job_title="Old Title",
        closed_by_job_title_source="AD",
    )


@pytest.fixture
def closed_payment_plan_with_snapshot(user: Any) -> PaymentPlan:
    return PaymentPlanFactory(
        status=PaymentPlan.Status.CLOSED,
        closed_by=user,
        closed_by_name="Old Name",
        closed_by_job_title="Old Title",
        closed_by_job_title_source="AD",
    )


@pytest.fixture
def closed_instruction_with_snapshot(user: Any) -> FollowUpInstruction:
    return FollowUpInstructionFactory(
        closed_by=user,
        closed_by_name="Old Name",
        closed_by_job_title="Old Title",
        closed_by_job_title_source="AD",
    )


@pytest.fixture
def volume_by_delivery_context(business_area: Any, user: Any) -> dict[str, Any]:
    program = ProgramFactory(business_area=business_area)
    payment_list = PaymentListFactory(
        created_by=user,
        program_cycle=ProgramCycleFactory(program=program),
        dispersion_start_date=None,
        dispersion_end_date=None,
        financial_service_provider=None,
        delivery_mechanism=DeliveryMechanismFactory(),
    )
    program = payment_list.program_cycle.program
    hoh = IndividualFactory(household=None, business_area=business_area, program=program)
    household = HouseholdFactory(
        head_of_household=hoh,
        size=2,
        program=program,
        business_area=business_area,
    )
    payment = PaymentFactory(
        parent=payment_list,
        household=household,
        head_of_household=hoh,
        collector=hoh,
        status=Payment.STATUS_SUCCESS,
        entitlement_quantity=222,
        entitlement_quantity_usd=111,
        financial_service_provider=FinancialServiceProviderFactory(name="FSP_TEST_1"),
    )
    return {"payment_list": payment_list, "fsp": payment.financial_service_provider}


def test_pending_payment_serializer_all_data(pending_payment_context: dict[str, Any]) -> None:
    payment = pending_payment_context["payment"]
    household = pending_payment_context["household"]
    serializer = PendingPaymentSerializer(instance=payment)
    data = serializer.data

    assert data["id"] == str(payment.id)
    assert data["household_unicef_id"] == household.unicef_id
    assert data["head_of_household"] == {
        "id": str(payment.head_of_household.id),
        "full_name": f"{payment.head_of_household.full_name}",
        "full_name_latin": None,
        "unicef_id": payment.head_of_household.unicef_id,
    }
    assert data["household_size"] == 2
    assert data["household_admin2"] == "New admin22"
    assert data["vulnerability_score"] == "123.012"


def test_pending_payment_serializer_hoh_full_name_if_no_hoh(pending_payment_context: dict[str, Any]) -> None:
    payment = pending_payment_context["payment"]
    payment.head_of_household = None
    payment.save(update_fields=["head_of_household"])
    serializer = PendingPaymentSerializer(instance=payment)
    data = serializer.data

    assert data["head_of_household"] is None


def test_payment_row_serializer_all_data(payment_row_context: dict[str, Any]) -> None:
    payment = payment_row_context["payment"]
    household = payment_row_context["household"]
    user = payment_row_context["user"]

    serializer = PaymentRowSerializer(instance=payment, context={"request": Mock(user=user)})
    data = serializer.data

    assert data["id"] == str(payment.id)
    assert data["unicef_id"] == payment.unicef_id
    assert data["household_unicef_id"] == household.unicef_id
    assert data["household_size"] == 2
    assert data["household_admin2"] == "New admin22"
    assert data["entitlement_quantity"] == "99.00"
    assert data["delivered_quantity"] == "88.00"
    assert data["delivery_date"] == "2024-01-02"
    assert data["status"] == payment.get_status_display()
    assert data["fsp_name"] == "FSP 1"
    assert data["fsp_auth_code"] == ""
    assert data["payment_list_cycle"] == payment.parent.program_cycle.title
    assert data["payment_plan"] == payment.parent.payment_plan.name
    assert data["payment_plan_purposes"] == ["Emergency Cash", "School Supplies"]


def test_payment_row_serializer_get_auth_code(payment_row_context: dict[str, Any]) -> None:
    payment = payment_row_context["payment"]
    user = payment_row_context["user"]
    business_area = payment_row_context["business_area"]

    role = RoleFactory(
        name="Role with Permissions",
        permissions=[Permissions.PM_VIEW_FSP_AUTH_CODE.value],
    )
    RoleAssignmentFactory(user=user, role=role, business_area=business_area)

    serializer = PaymentRowSerializer(instance=payment, context={"request": Mock(user=user)})
    data = serializer.data

    assert data["fsp_auth_code"] == "AUTH_123"


def test_payment_row_serializer_get_auth_code_without_request_context(payment_row_context: dict[str, Any]) -> None:
    payment = payment_row_context["payment"]

    serializer = PaymentRowSerializer(instance=payment)
    data = serializer.data

    assert data["fsp_auth_code"] == ""


def test_payment_row_serializer_reuses_fsp_auth_code_permission_check(payment_row_context: dict[str, Any]) -> None:
    payment = payment_row_context["payment"]
    other_payment = PaymentFactory(parent=payment.parent, fsp_auth_code="AUTH_456")
    request = Mock(user=Mock(has_perm=Mock(return_value=True)))

    serializer = PaymentRowSerializer(
        Payment.objects.filter(id__in=[payment.id, other_payment.id]),
        many=True,
        context={"request": request},
    )
    data = serializer.data

    assert len(data) == 2
    assert {item["fsp_auth_code"] for item in data} == {"AUTH_123", "AUTH_456"}
    assert request.user.has_perm.call_count == 1


def test_payment_row_serializer_snapshot_collector_full_name(payment_row_context: dict[str, Any]) -> None:
    payment = payment_row_context["payment"]
    household_data = {
        "primary_collector": {
            "full_name": "Name_from_Snapshot",
        },
        "alternate_collector": {},
    }
    PaymentHouseholdSnapshotFactory(
        payment=payment,
        snapshot_data=household_data,
        household_id=payment.household.id,
    )
    payment_qs = Payment.objects.filter(id=payment.id)
    serializer = PaymentRowSerializer(
        payment_qs,
        many=True,
        context={"request": Mock(user=payment_row_context["user"])},
    )
    data = serializer.data[0]

    assert data["snapshot_collector_full_name"] == "Name_from_Snapshot"


def test_payment_row_serializer_snapshot_collector_data_none(payment_row_context: dict[str, Any]) -> None:
    payment = payment_row_context["payment"]
    household_data = {
        "primary_collector": None,
        "alternate_collector": None,
    }
    PaymentHouseholdSnapshotFactory(
        payment=payment,
        snapshot_data=household_data,
        household_id=payment.household.id,
    )
    payment = Payment.objects.get(id=payment.id)
    account_data = PaymentRowSerializer.get_collector_field(payment, "account_data")
    assert account_data is None


def test_payment_row_serializer_snapshot_alt_collector_full_name_and_id(
    payment_row_context: dict[str, Any],
) -> None:
    payment = payment_row_context["payment"]
    household_data = {
        "primary_collector": {
            "full_name": "Name_Pr_Collector",
        },
        "alternate_collector": {"full_name": "Full_Name_Alt_Collector", "id": "uuid_1234"},
    }
    PaymentHouseholdSnapshotFactory(
        payment=payment,
        snapshot_data=household_data,
        household_id=payment.household.id,
    )
    payment_qs = Payment.objects.filter(id=payment.id)
    serializer = PaymentRowSerializer(
        payment_qs,
        many=True,
        context={"request": Mock(user=payment_row_context["user"])},
    )
    data = serializer.data[0]

    assert data["snapshot_alternate_collector_full_name"] == "Full_Name_Alt_Collector"
    assert data["snapshot_alternate_collector_id"] == "uuid_1234"


def test_payment_list_list_serializer_created_by(payment_list_list_context: dict[str, Any]) -> None:
    payment_list = payment_list_list_context["payment_list"]
    user = payment_list_list_context["user"]

    serializer = PaymentListListSerializer(instance=payment_list)
    data = serializer.data
    assert data["created_by"] == f"{user.first_name} {user.last_name}"


def test_payment_list_detail_serializer_all_data(payment_list_detail_context: dict[str, Any]) -> None:
    payment_list = payment_list_detail_context["payment_list"]
    user = payment_list_detail_context["user"]
    payment_list.status = PaymentList.Status.ACCEPTED
    payment_list.save(update_fields=["status"])

    serializer = PaymentListDetailSerializer(instance=payment_list, context={"request": Mock(user=user)})
    data = serializer.data

    assert data["id"] == str(payment_list.id)
    assert data["reconciliation_summary"]["pending"] == 1
    assert data["reconciliation_summary"]["pending_breakdown"] == {
        "pending": 1,
        "sent_to_payment_gateway": 0,
        "sent_to_fsp": 0,
    }
    assert data["reconciliation_summary"]["number_of_payments"] == 1
    assert data["excluded_households"] == []
    assert data["excluded_individuals"] == []
    assert data.get("volume_by_delivery_mechanism") is not None
    assert data["status_date"] is not None
    assert data["start_date"] == "2024-01-02"
    assert data["end_date"] == "2024-02-03"


def test_payment_list_detail_serializer_returns_pending_status_breakdown(
    payment_list_pending_breakdown_context: dict[str, Any],
) -> None:
    serializer = PaymentListDetailSerializer(
        instance=payment_list_pending_breakdown_context["payment_list"],
        context={"request": Mock(user=payment_list_pending_breakdown_context["user"])},
    )

    summary = serializer.data["reconciliation_summary"]

    assert summary["pending"] == 3
    assert summary["pending_breakdown"] == {
        "pending": 1,
        "sent_to_payment_gateway": 1,
        "sent_to_fsp": 1,
    }


@pytest.fixture
def payment_list_with_funds_commitment_header(payment_list_detail_context: dict[str, Any]) -> dict[str, Any]:
    payment_list = payment_list_detail_context["payment_list"]
    payment_list.status = PaymentList.Status.IN_REVIEW
    payment_list.save(update_fields=["status"])
    payment_list.payment_plan.status = payment_list.payment_plan.Status.IN_REVIEW
    payment_list.payment_plan.save(update_fields=["status"])
    funds_commitment = FundsCommitmentFactory(
        rec_serial_number=100,
        funds_commitment_number="FC123",
        vendor_id="VENDOR-1",
        business_area=payment_list.business_area.code,
        posting_date=date(2026, 9, 1),
        document_reference="REFERENCE-1",
        fc_status="O",
        funds_commitment_item="001",
        currency_code="USD",
        commitment_amount_local=Decimal("100.25"),
        commitment_amount_usd=Decimal("100.50"),
    )
    item = FundsCommitmentItem.objects.get(pk=funds_commitment.pk)
    item.funds_commitment_header.payment_plans.add(payment_list.payment_plan)
    return payment_list_detail_context


@pytest.fixture
def removed_payment_list_without_owner() -> PaymentList:
    return PaymentListFactory(is_removed=True, payment_plan=None)


def test_payment_list_detail_serializer_approval_process_is_empty_for_plan_without_owner(
    removed_payment_list_without_owner: PaymentList,
) -> None:
    assert PaymentListDetailSerializer().get_approval_process(removed_payment_list_without_owner) == []


def test_payment_plan_detail_serializer_funds_commitments_exposes_header_fields(
    payment_list_with_funds_commitment_header: dict[str, Any],
    django_assert_num_queries,
) -> None:
    payment_list = payment_list_with_funds_commitment_header["payment_list"]

    with django_assert_num_queries(2):
        data = PaymentPlanDetailSerializer().get_funds_commitments(payment_list.payment_plan)

    assert data == [
        {
            "id": data[0]["id"],
            "funds_commitment_number": "FC123",
            "vendor_id": "VENDOR-1",
            "posting_date": "2026-09-01",
            "document_reference": "REFERENCE-1",
            "fc_status": "O",
            "total_amount_usd": "100.50",
            "total_amount_local": "100.25",
            "currency": "USD",
            "funds_commitment_items": data[0]["funds_commitment_items"],
        }
    ]
    assert data[0]["funds_commitment_items"][0]["business_area"] == payment_list.business_area.slug
    assert data[0]["funds_commitment_items"][0]["rec_serial_number"] == 100


def test_payment_plan_detail_serializer_available_funds_commitments_exposes_header_fields(
    payment_list_with_funds_commitment_header: dict[str, Any],
    django_assert_num_queries,
) -> None:
    payment_list = payment_list_with_funds_commitment_header["payment_list"]
    group = payment_list.payment_plan
    business_area_id = group.cycle.program.business_area_id

    with django_assert_num_queries(4):
        data = PaymentPlanDetailSerializer().get_available_funds_commitments(group)

    assert len(data) == 1
    assert business_area_id == payment_list.business_area_id
    assert data[0]["funds_commitment_number"] == "FC123"
    assert data[0]["vendor_id"] == "VENDOR-1"
    assert data[0]["posting_date"] == "2026-09-01"
    assert data[0]["document_reference"] == "REFERENCE-1"
    assert data[0]["fc_status"] == "O"
    assert data[0]["total_amount_usd"] == "100.50"
    assert data[0]["total_amount_local"] == "100.25"
    assert data[0]["currency"] == "USD"
    assert data[0]["funds_commitment_items"][0]["business_area"] == payment_list.business_area.slug
    assert data[0]["funds_commitment_items"][0]["rec_serial_number"] == 100


@pytest.mark.parametrize(
    "serializer_class",
    [PaymentVerificationPlanDetailsSerializer, PaymentVerificationPlanListSerializer],
)
def test_payment_verification_serializer_uses_program_cycle_end_date(
    payment_list_detail_context: dict[str, Any],
    serializer_class: type[PaymentVerificationPlanDetailsSerializer | PaymentVerificationPlanListSerializer],
) -> None:
    payment_list = payment_list_detail_context["payment_list"]
    field = serializer_class().fields["program_cycle_end_date"]

    value = field.get_attribute(payment_list)

    assert field.to_representation(value) == "2030-01-02"


def test_payment_list_detail_serializer_excludes_group_vision_state(
    vision_payment_list_detail_context: dict[str, Any],
) -> None:
    payment_list = vision_payment_list_detail_context["payment_list"]
    user = vision_payment_list_detail_context["user"]

    data = PaymentListDetailSerializer(instance=payment_list, context={"request": Mock(user=user)}).data

    assert data["payment_plan"]["id"] == str(payment_list.payment_plan_id)
    assert "vision_integration_enabled" not in data
    assert "vision" not in data


def test_payment_list_detail_serializer_returns_unore_exchange_rate_separately(
    payment_list_detail_context: dict[str, Any],
) -> None:
    payment_list = payment_list_detail_context["payment_list"]
    user = payment_list_detail_context["user"]
    payment_list.status = PaymentList.Status.ACCEPTED
    payment_list.payment_plan.currency = CurrencyFactory(code="PLN", name="Polish Zloty")
    payment_list.payment_plan.save(update_fields=["currency"])
    payment_list.payment_plan.exchange_rate = 1.25
    payment_list.payment_plan.custom_exchange_rate = True
    payment_list.payment_plan.save(update_fields=["exchange_rate", "custom_exchange_rate"])
    payment_list.save(update_fields=["status"])
    payment_list.get_unore_exchange_rate = Mock(return_value=2.0)

    data = PaymentListDetailSerializer(instance=payment_list, context={"request": Mock(user=user)}).data

    assert data["exchange_rate"] == "1.25000000"
    assert data["custom_exchange_rate"] is True
    assert data["unore_exchange_rate"] == 2.0
    payment_list.get_unore_exchange_rate.assert_called_once_with()


def test_payment_list_detail_serializer_unore_exchange_rate_none_when_api_unavailable(
    payment_list_detail_context: dict[str, Any],
    django_assert_num_queries: Any,
) -> None:
    payment_list = payment_list_detail_context["payment_list"]
    user = payment_list_detail_context["user"]
    payment_list.payment_plan.currency = CurrencyFactory(code="PLN", name="Polish Zloty")
    payment_list.payment_plan.save(update_fields=["currency"])
    payment_list.get_unore_exchange_rate = Mock(side_effect=ConnectionError("exchange rate API unavailable"))

    with django_assert_num_queries(15):
        data = PaymentListDetailSerializer(instance=payment_list, context={"request": Mock(user=user)}).data

    assert data["id"] == str(payment_list.id)
    assert data["unore_exchange_rate"] is None
    assert data["unore_exchange_rate_unavailable"] is True


def test_payment_list_detail_serializer_unore_exchange_rate_not_unavailable_without_currency(
    payment_list_detail_context: dict[str, Any],
    django_assert_num_queries: Any,
) -> None:
    payment_list = payment_list_detail_context["payment_list"]
    user = payment_list_detail_context["user"]
    payment_list.payment_plan.currency = None
    payment_list.payment_plan.save(update_fields=["currency"])

    with django_assert_num_queries(15):
        data = PaymentListDetailSerializer(instance=payment_list, context={"request": Mock(user=user)}).data

    assert data["currency"] is None
    assert data["currency_vision_code"] is None
    assert data["unore_exchange_rate"] is None
    assert data["unore_exchange_rate_unavailable"] is False


def test_payment_list_detail_serializer_unore_exchange_rate_from_exchange_rate_client(
    payment_list_detail_context: dict[str, Any],
    django_assert_num_queries: Any,
) -> None:
    # USE_DUMMY_EXCHANGE_RATES is True in tests, so this exercises the real
    # get_unore_exchange_rate path through the dummy exchange rate client (no method mock).
    payment_list = payment_list_detail_context["payment_list"]
    user = payment_list_detail_context["user"]
    payment_list.payment_plan.currency = CurrencyFactory(code="BHD", name="Bahraini Dinar")
    payment_list.payment_plan.save(update_fields=["currency"])
    payment_list.payment_plan.custom_exchange_rate = False
    payment_list.payment_plan.save(update_fields=["custom_exchange_rate"])

    with django_assert_num_queries(15):
        data = PaymentListDetailSerializer(instance=payment_list, context={"request": Mock(user=user)}).data

    expected_rate = payment_list.get_unore_exchange_rate()
    assert expected_rate is not None
    assert data["unore_exchange_rate"] == expected_rate
    assert data["unore_exchange_rate_unavailable"] is False


def test_approval_process_serializer_all_fields(approval_process_context: dict[str, Any]) -> None:
    approval_process = approval_process_context["approval_process"]
    user = approval_process_context["user"]
    user_name_str = f"{user.first_name} {user.last_name}"
    data = ApprovalProcessSerializer(instance=approval_process).data
    assert len(data["actions"]) == 4
    reject = data["actions"]["reject"][0]
    approval = data["actions"]["approval"][0]
    assert reject["type"] == Approval.REJECT
    assert reject["info"] == f"Rejected by {user_name_str}"
    assert approval["type"] == Approval.APPROVAL
    assert approval["info"] == "Approved"
    assert data["sent_for_closure_by"] == ""
    assert data["sent_for_closure_date"] is None

    approval_process.sent_for_approval_by = user
    approval_process.sent_for_authorization_by = user
    approval_process.sent_for_finance_release_by = user
    approval_process.save(
        update_fields=[
            "sent_for_approval_by",
            "sent_for_authorization_by",
            "sent_for_finance_release_by",
        ]
    )
    data_with_users = ApprovalProcessSerializer(instance=approval_process).data
    assert data_with_users["sent_for_approval_by"] == user_name_str
    assert data_with_users["sent_for_authorization_by"] == user_name_str
    assert data_with_users["sent_for_finance_release_by"] == user_name_str


def test_approval_process_serializer_arrange_snapshot_rows_act_serialize_assert_snapshot_values_shown(
    snapshot_approval_process_context: dict[str, Any],
    django_assert_num_queries,
) -> None:
    approval_process = snapshot_approval_process_context["approval_process"]
    approval_process.refresh_from_db()

    # five payment_approval selects and one account_user fetch for the finance release row without a snapshot
    with django_assert_num_queries(6):
        data = ApprovalProcessSerializer(instance=approval_process).data

    assert data["sent_for_approval_by"] == "Old Name (Old Title)"
    assert data["sent_for_authorization_by"] == "Old Name"
    assert data["sent_for_finance_release_by"] == "Test User"
    assert data["sent_for_closure_by"] == "Old Name (Closure Title)"
    assert data["sent_for_closure_date"] == "2030-05-06T10:30:00Z"
    assert data["actions"]["approval"][0]["info"] == "Approved by Old Name (Old Title)"
    assert data["actions"]["authorization"][0]["info"] == "Authorized by Old Name"


@pytest.fixture
def renamed_snapshot_approval_process_context(snapshot_approval_process_context: dict[str, Any]) -> dict[str, Any]:
    user = snapshot_approval_process_context["user"]
    user.first_name = "New"
    user.last_name = "Name"
    user.job_title = "New Title"
    user.save(update_fields=["first_name", "last_name", "job_title"])
    return snapshot_approval_process_context


def test_approval_process_serializer_arrange_user_renamed_after_snapshot_act_serialize_assert_history_unchanged(
    renamed_snapshot_approval_process_context: dict[str, Any],
) -> None:
    data = ApprovalProcessSerializer(instance=renamed_snapshot_approval_process_context["approval_process"]).data

    assert data["sent_for_approval_by"] == "Old Name (Old Title)"
    assert data["sent_for_authorization_by"] == "Old Name"
    assert data["sent_for_finance_release_by"] == "New Name (New Title)"
    assert data["sent_for_closure_by"] == "Old Name (Closure Title)"
    assert data["actions"]["approval"][0]["info"] == "Approved by Old Name (Old Title)"
    assert data["actions"]["authorization"][0]["info"] == "Authorized by Old Name"


def test_payment_list_detail_serializer_arrange_user_renamed_after_close_act_get_closed_by_assert_snapshot_shown(
    closed_payment_list_with_snapshot: PaymentList, user: Any
) -> None:
    user.first_name = "New"
    user.last_name = "Name"
    user.job_title = "New Title"
    user.save(update_fields=["first_name", "last_name", "job_title"])

    closed_by = PaymentListDetailSerializer.get_closed_by(closed_payment_list_with_snapshot)

    assert closed_by == "Old Name (Old Title)"


def test_payment_plan_detail_serializer_arrange_user_renamed_after_close_act_get_closed_by_assert_snapshot_shown(
    closed_payment_plan_with_snapshot: PaymentPlan, user: Any
) -> None:
    user.first_name = "New"
    user.last_name = "Name"
    user.job_title = "New Title"
    user.save(update_fields=["first_name", "last_name", "job_title"])

    closed_by = PaymentPlanDetailSerializer.get_closed_by(closed_payment_plan_with_snapshot)

    assert closed_by == "Old Name (Old Title)"


def test_instruction_detail_serializer_arrange_user_renamed_after_close_act_get_closed_by_assert_snapshot_shown(
    closed_instruction_with_snapshot: FollowUpInstruction, user: Any
) -> None:
    user.first_name = "New"
    user.last_name = "Name"
    user.job_title = "New Title"
    user.save(update_fields=["first_name", "last_name", "job_title"])

    closed_by = FollowUpInstructionDetailSerializer.get_closed_by(closed_instruction_with_snapshot)

    assert closed_by == "Old Name (Old Title)"


def test_approval_process_serializer_rejected_on(approval_process_context: dict[str, Any]) -> None:
    approval_process = approval_process_context["approval_process"]
    user = approval_process_context["user"]
    payment_list = approval_process_context["payment_list"]

    approval_process = ApprovalProcessFactory(payment_list=payment_list, sent_for_approval_date="2025-11-12")
    ApprovalFactory(
        approval_process=approval_process,
        type=Approval.REJECT,
        created_by=user,
    )
    data = ApprovalProcessSerializer(instance=approval_process).data
    assert data["rejected_on"] == "IN_APPROVAL"

    approval_process.sent_for_authorization_date = approval_process.sent_for_approval_date
    approval_process.save(update_fields=["sent_for_authorization_date"])
    data = ApprovalProcessSerializer(instance=approval_process).data
    assert data["rejected_on"] == "IN_AUTHORIZATION"

    approval_process.sent_for_finance_release_date = approval_process.sent_for_approval_date
    approval_process.save(update_fields=["sent_for_finance_release_date"])
    data = ApprovalProcessSerializer(instance=approval_process).data
    assert data["rejected_on"] == "IN_REVIEW"


def test_volume_by_delivery_mechanism_serializer_get_volume_fields(volume_by_delivery_context: dict[str, Any]) -> None:
    payment_list = volume_by_delivery_context["payment_list"]
    data = VolumeByDeliveryMechanismSerializer(instance=payment_list).data

    assert data["volume"] is None
    assert data["volume_usd"] is None

    payment_list.payment_plan.financial_service_provider = volume_by_delivery_context["fsp"]
    payment_list.payment_plan.save(update_fields=["financial_service_provider"])
    data = VolumeByDeliveryMechanismSerializer(instance=payment_list).data

    assert data["volume"] == 222
    assert data["volume_usd"] == 111


def test_payment_row_serializer_snapshot_collector_data_with_collector_type_primary(
    payment_row_context: dict[str, Any],
) -> None:
    payment = payment_row_context["payment"]
    household_data = {
        "primary_collector": {"full_name": "Test Primary Collector"},
        "alternate_collector": {"full_name": "Test Alternate Collector"},
    }
    PaymentHouseholdSnapshotFactory(
        payment=payment,
        snapshot_data=household_data,
        household_id=payment.household.id,
    )
    payment = Payment.objects.get(id=payment.id)
    full_name = PaymentRowSerializer.get_collector_field(payment, "full_name", "PRIMARY")
    assert full_name == "Test Primary Collector"


def test_payment_row_serializer_snapshot_collector_data_with_collector_type_alternate(
    payment_row_context: dict[str, Any],
) -> None:
    payment = payment_row_context["payment"]
    household_data = {
        "primary_collector": {"full_name": "Test Primary Collector"},
        "alternate_collector": {"full_name": "Test Alternate Collector"},
    }
    PaymentHouseholdSnapshotFactory(
        payment=payment,
        snapshot_data=household_data,
        household_id=payment.household.id,
    )
    payment = Payment.objects.get(id=payment.id)
    full_name = PaymentRowSerializer.get_collector_field(payment, "full_name", "ALTERNATE")
    assert full_name == "Test Alternate Collector"


def test_payment_row_serializer_snapshot_collector_data_with_collector_type_based_on_payment(
    payment_row_context: dict[str, Any],
) -> None:
    payment = payment_row_context["payment"]
    household_data = {
        "primary_collector": {"full_name": "Test Primary Collector"},
        "alternate_collector": {"full_name": "Test Alternate Collector"},
    }
    PaymentHouseholdSnapshotFactory(
        payment=payment,
        snapshot_data=household_data,
        household_id=payment.household.id,
    )
    payment = Payment.objects.get(id=payment.id)

    assert payment.collector_type == ROLE_PRIMARY
    full_name = PaymentRowSerializer.get_collector_field(payment, "full_name")
    assert full_name == "Test Primary Collector"

    payment.collector_type = ROLE_ALTERNATE
    payment.save()
    role = payment.collector.households_and_roles.first()
    role.role = ROLE_ALTERNATE
    role.save()
    assert payment.collector_is_alternate is True
    full_name_alt = PaymentRowSerializer.get_collector_field(payment, "full_name")
    assert full_name_alt == "Test Alternate Collector"

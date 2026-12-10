from decimal import Decimal
import io
from typing import Any, Callable
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from flags.models import FlagState
import openpyxl
import pytest
from rest_framework import status
from rest_framework.reverse import reverse

from extras.test_utils.factories import (
    ApprovalFactory,
    ApprovalProcessFactory,
    BusinessAreaFactory,
    CurrencyFactory,
    DeliveryMechanismFactory,
    FileTempFactory,
    FinancialServiceProviderFactory,
    FinancialServiceProviderXlsxTemplateFactory,
    FollowUpInstructionFactory,
    FspXlsxTemplatePerDeliveryMechanismFactory,
    PartnerFactory,
    PaymentFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    ProgramCycleFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.account.permissions import Permissions
from hope.models import FollowUpInstruction, Payment, PaymentList, PaymentPlan

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area() -> Any:
    return BusinessAreaFactory(slug="afghanistan")


@pytest.fixture
def delivery_mechanism() -> Any:
    return DeliveryMechanismFactory(code="cash", name="Cash", payment_gateway_id="dm-cash")


@pytest.fixture
def fsp(delivery_mechanism: Any) -> Any:
    fsp = FinancialServiceProviderFactory()
    fsp.delivery_mechanisms.add(delivery_mechanism)
    return fsp


@pytest.fixture
def delivery_template(fsp: Any, delivery_mechanism: Any) -> Any:
    template = FinancialServiceProviderXlsxTemplateFactory(
        columns=["payment_id", "entitlement_quantity", "delivered_quantity"],
        core_fields=[],
        flex_fields=[],
        document_types=[],
    )
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
        xlsx_template=template,
    )
    return template


@pytest.fixture
def follow_up_context(api_client: Callable, business_area: Any) -> dict[str, Any]:
    partner = PartnerFactory()
    user = UserFactory(partner=partner)
    program = ProgramFactory(business_area=business_area)
    client = api_client(user)
    cycle = ProgramCycleFactory(program=program)
    currency = CurrencyFactory(code="USD")
    instruction = FollowUpInstructionFactory(
        program=program, business_area=business_area, created_by=user, exchange_rate=Decimal("1.00")
    )
    return {
        "business_area": business_area,
        "user": user,
        "client": client,
        "program": program,
        "cycle": cycle,
        "currency": currency,
        "instruction": instruction,
    }


@pytest.fixture
def vision_enabled_follow_up_review_context(follow_up_context: dict[str, Any]) -> dict[str, Any]:
    FlagState.objects.update_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        defaults={"value": "True"},
    )
    business_area = follow_up_context["business_area"]
    business_area.vision_integration_active = True
    business_area.save(update_fields=["vision_integration_active"])
    instruction = follow_up_context["instruction"]
    payment_list = PaymentListFactory(
        status=PaymentList.Status.IN_REVIEW,
        follow_up_instruction=instruction,
        program_cycle=follow_up_context["cycle"],
        currency=follow_up_context["currency"],
    )
    ApprovalProcessFactory(follow_up_instruction=instruction)
    return {**follow_up_context, "payment_list": payment_list}


@pytest.fixture
def instruction_child_plan(follow_up_context: dict[str, Any], pp_status: str) -> Any:
    return PaymentListFactory(
        status=pp_status,
        follow_up_instruction=follow_up_context["instruction"],
        program_cycle=follow_up_context["cycle"],
        currency=follow_up_context["currency"],
    )


def test_follow_up_instruction_detail_is_scoped_to_program(
    api_client: Callable,
    create_user_role_with_permissions: Any,
    business_area: Any,
) -> None:
    partner = PartnerFactory(name="Test Partner")
    user = UserFactory(partner=partner)
    client = api_client(user)
    program_with_access = ProgramFactory(business_area=business_area)
    other_program = ProgramFactory(business_area=business_area)
    instruction = FollowUpInstruction.objects.create(
        business_area=business_area,
        program=other_program,
        created_by=user,
    )

    create_user_role_with_permissions(
        user,
        [Permissions.PM_VIEW_DETAILS],
        business_area,
        program_with_access,
    )

    url = reverse(
        "api:payments:follow-up-instructions-detail",
        kwargs={
            "business_area_slug": business_area.slug,
            "program_code": program_with_access.code,
            "pk": instruction.pk,
        },
    )
    response = client.get(url)

    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_create_follow_up_instruction_rejects_duplicate_group_ids(
    api_client: Callable,
    create_user_role_with_permissions: Any,
    business_area: Any,
) -> None:
    partner = PartnerFactory(name="TestPartnerFI")
    user = UserFactory(partner=partner)
    program = ProgramFactory(business_area=business_area)
    create_user_role_with_permissions(user, [Permissions.PM_CREATE], business_area, program)
    client = api_client(user)
    cycle = ProgramCycleFactory(program=program)
    group = PaymentPlanFactory(cycle=cycle)
    duplicate_id = str(group.pk)
    url = reverse(
        "api:payments:follow-up-instructions-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.post(
        url,
        {
            "dispersion_start_date": "2025-01-01",
            "dispersion_end_date": "2025-03-31",
            "payment_plan_ids": [duplicate_id, duplicate_id],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Duplicate Payment Plan IDs are not allowed." in str(response.json()["payment_plan_ids"])


def test_follow_up_instruction_unlock(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_LOCK_AND_UNLOCK], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
    )
    url = reverse(
        "api:payments:follow-up-instructions-unlock",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.OPEN


def test_follow_up_instruction_unlock_fsp(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_LOCK_AND_UNLOCK_FSP], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.LOCKED_FSP,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
    )
    url = reverse(
        "api:payments:follow-up-instructions-unlock-fsp",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.LOCKED


def test_follow_up_instruction_reject(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"],
        [Permissions.PM_VIEW_LIST, Permissions.PM_ACCEPTANCE_PROCESS_APPROVE],
        ctx["business_area"],
        ctx["program"],
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.IN_APPROVAL,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
    )
    ApprovalProcessFactory(follow_up_instruction=ctx["instruction"])
    url = reverse(
        "api:payments:follow-up-instructions-reject",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"comment": "rejected"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.LOCKED_FSP


@pytest.mark.parametrize(
    ("pp_status", "permissions"),
    [
        pytest.param(
            PaymentList.Status.IN_APPROVAL,
            [Permissions.PM_VIEW_LIST, Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE],
            id="in-approval-without-approve",
        ),
        pytest.param(
            PaymentList.Status.IN_AUTHORIZATION,
            [Permissions.PM_VIEW_LIST, Permissions.PM_ACCEPTANCE_PROCESS_APPROVE],
            id="in-authorization-without-authorize",
        ),
        pytest.param(
            PaymentList.Status.IN_REVIEW,
            [Permissions.PM_VIEW_LIST, Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE],
            id="in-review-without-financial-review",
        ),
    ],
)
def test_follow_up_instruction_reject_without_permission_for_status_returns_403(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    instruction_child_plan: Any,
    pp_status: str,
    permissions: list,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], permissions, ctx["business_area"], ctx["program"])
    url = reverse(
        "api:payments:follow-up-instructions-reject",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"comment": "rejected"}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    instruction_child_plan.refresh_from_db()
    assert instruction_child_plan.status == pp_status


def test_follow_up_instruction_delivery_import_xlsx_missing_file(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION], ctx["business_area"], ctx["program"]
    )
    url = reverse(
        "api:payments:follow-up-instructions-delivery-import-xlsx",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {}, format="multipart")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in response.json()


def test_follow_up_instruction_delivery_import_xlsx_bad_zip_file(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION], ctx["business_area"], ctx["program"]
    )
    url = reverse(
        "api:payments:follow-up-instructions-delivery-import-xlsx",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )
    bad_file = SimpleUploadedFile("reconciliation.xlsx", b"not-a-zip-file", content_type="application/vnd.ms-excel")

    response = ctx["client"].post(url, {"file": bad_file}, format="multipart")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Wrong file type or password protected" in response.data[0]


def test_follow_up_instruction_delivery_import_xlsx_returns_400_on_errors(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION], ctx["business_area"], ctx["program"]
    )
    url = reverse(
        "api:payments:follow-up-instructions-delivery-import-xlsx",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["wrong_col_a", "wrong_col_b"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    xlsx_file = SimpleUploadedFile("reconciliation.xlsx", buf.read(), content_type="application/vnd.ms-excel")

    response = ctx["client"].post(url, {"file": xlsx_file}, format="multipart")

    assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_follow_up_instruction_abort(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_ABORT], ctx["business_area"], ctx["program"])
    pp = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
    )
    url = reverse(
        "api:payments:follow-up-instructions-abort",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"abort_comment": "stopping"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.ABORTED


@pytest.fixture
def locked_instruction_plan(follow_up_context: dict[str, Any]) -> PaymentList:
    return PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        follow_up_instruction=follow_up_context["instruction"],
        program_cycle=follow_up_context["cycle"],
        currency=follow_up_context["currency"],
    )


def test_follow_up_instruction_abort_with_2000_character_comment_keeps_the_comment(
    follow_up_context: dict[str, Any],
    locked_instruction_plan: PaymentList,
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_ABORT], ctx["business_area"], ctx["program"])
    url = reverse(
        "api:payments:follow-up-instructions-abort",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"abort_comment": "a" * 2000}, format="json")

    assert response.status_code == status.HTTP_200_OK
    ctx["instruction"].refresh_from_db()
    assert ctx["instruction"].abort_comment == "a" * 2000


def test_follow_up_instruction_reactivate_abort(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_REACTIVATE_ABORT], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.ABORTED,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )
    url = reverse(
        "api:payments:follow-up-instructions-reactivate-abort",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.OPEN


def test_create_follow_up_instruction(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    delivery_mechanism: Any,
    fsp: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_CREATE], ctx["business_area"], ctx["program"])
    group = PaymentPlanFactory(cycle=ctx["cycle"], status=PaymentPlan.Status.FINISHED)
    source_plan = PaymentListFactory(
        name="Source payment plan",
        program_cycle=ctx["cycle"],
        payment_plan=group,
        business_area=ctx["business_area"],
        currency=ctx["currency"],
        delivery_mechanism=delivery_mechanism,
        financial_service_provider=fsp,
        status=PaymentList.Status.FINISHED,
    )
    PaymentFactory(
        parent=source_plan,
        program=source_plan.program,
        currency=ctx["currency"],
        delivery_type=delivery_mechanism,
        financial_service_provider=fsp,
        entitlement_quantity=Decimal("100.00"),
        entitlement_quantity_usd=Decimal("100.00"),
        status=Payment.STATUS_ERROR,
    )
    url = reverse(
        "api:payments:follow-up-instructions-list",
        kwargs={"business_area_slug": ctx["business_area"].slug, "program_code": ctx["program"].code},
    )

    response = ctx["client"].post(
        url,
        {
            "dispersion_start_date": "2026-07-01",
            "dispersion_end_date": "2026-09-30",
            "payment_plan_ids": [str(group.pk)],
        },
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["currency"] == ctx["currency"].code
    assert response.json()["currency_vision_code"] == ctx["currency"].vision_code
    assert response.json()["payment_lists"][0]["currency_vision_code"] == ctx["currency"].vision_code
    created = FollowUpInstruction.objects.get(id=response.json()["id"])
    assert created.payment_lists.count() == 1
    assert created.payment_lists.first().source_payment_list_id == source_plan.id


def test_follow_up_instruction_lock(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    delivery_mechanism: Any,
    fsp: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_LOCK_AND_UNLOCK], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.OPEN,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        delivery_mechanism=delivery_mechanism,
        financial_service_provider=fsp,
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )
    PaymentFactory(
        parent=pp,
        program=pp.program,
        currency=ctx["currency"],
        delivery_type=delivery_mechanism,
        financial_service_provider=fsp,
        entitlement_quantity=Decimal("100.00"),
        entitlement_quantity_usd=Decimal("100.00"),
        status=Payment.STATUS_PENDING,
    )
    url = reverse(
        "api:payments:follow-up-instructions-lock",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.LOCKED


def test_follow_up_instruction_lock_fsp(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    delivery_mechanism: Any,
    fsp: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_LOCK_AND_UNLOCK_FSP], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        delivery_mechanism=delivery_mechanism,
        financial_service_provider=fsp,
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )
    PaymentFactory(
        parent=pp,
        program=pp.program,
        currency=ctx["currency"],
        delivery_type=delivery_mechanism,
        financial_service_provider=fsp,
        entitlement_quantity=Decimal("100.00"),
        entitlement_quantity_usd=Decimal("100.00"),
        status=Payment.STATUS_PENDING,
    )
    url = reverse(
        "api:payments:follow-up-instructions-lock-fsp",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.LOCKED_FSP


def test_follow_up_instruction_send_for_approval(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    delivery_mechanism: Any,
    fsp: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_SEND_FOR_APPROVAL], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.LOCKED_FSP,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        delivery_mechanism=delivery_mechanism,
        financial_service_provider=fsp,
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )
    url = reverse(
        "api:payments:follow-up-instructions-send-for-approval",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.IN_APPROVAL


def test_follow_up_instruction_approve(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.IN_APPROVAL,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
    )
    ApprovalProcessFactory(follow_up_instruction=ctx["instruction"])
    url = reverse(
        "api:payments:follow-up-instructions-approve",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"comment": "approved"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.IN_AUTHORIZATION


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=1.0)
def test_follow_up_instruction_authorize(
    mock_unore_rate,
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.IN_AUTHORIZATION,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
    )
    ApprovalProcessFactory(follow_up_instruction=ctx["instruction"])
    url = reverse(
        "api:payments:follow-up-instructions-authorize",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"comment": "authorized"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.IN_REVIEW
    assert mock_unore_rate.called


def test_follow_up_instruction_mark_as_released(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_ACCEPTANCE_PROCESS_FINANCIAL_REVIEW], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.IN_REVIEW,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
    )
    ApprovalProcessFactory(follow_up_instruction=ctx["instruction"])
    url = reverse(
        "api:payments:follow-up-instructions-mark-as-released",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"comment": "released"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.ACCEPTED


def test_follow_up_instruction_mark_as_released_with_vision_enabled(
    vision_enabled_follow_up_review_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = vision_enabled_follow_up_review_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_ACCEPTANCE_PROCESS_FINANCIAL_REVIEW], ctx["business_area"], ctx["program"]
    )
    url = reverse(
        "api:payments:follow-up-instructions-mark-as-released",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"comment": "released"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    ctx["payment_list"].refresh_from_db()
    assert ctx["payment_list"].status == PaymentList.Status.ACCEPTED


def test_follow_up_instruction_delivery_export_xlsx(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    delivery_mechanism: Any,
    fsp: Any,
    delivery_template: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], ctx["business_area"], ctx["program"]
    )
    PaymentFactory(
        parent=PaymentListFactory(
            status=PaymentList.Status.ACCEPTED,
            follow_up_instruction=ctx["instruction"],
            program_cycle=ctx["cycle"],
            currency=ctx["currency"],
            delivery_mechanism=delivery_mechanism,
            financial_service_provider=fsp,
            plan_type=PaymentList.PlanType.FOLLOW_UP,
        ),
        program=ctx["program"],
        currency=ctx["currency"],
        delivery_type=delivery_mechanism,
        financial_service_provider=fsp,
        entitlement_quantity=Decimal("100.00"),
        entitlement_quantity_usd=Decimal("100.00"),
        status=Payment.STATUS_PENDING,
    )
    url = reverse(
        "api:payments:follow-up-instructions-delivery-export-xlsx",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    instruction = ctx["instruction"]
    instruction.refresh_from_db()
    assert instruction.background_action_status == FollowUpInstruction.BackgroundActionStatus.XLSX_EXPORTING


def test_follow_up_instruction_delivery_export_xlsx_requires_export_permission(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_VIEW_LIST], ctx["business_area"], ctx["program"])
    url = reverse(
        "api:payments:follow-up-instructions-delivery-export-xlsx",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    ctx["instruction"].refresh_from_db()
    assert ctx["instruction"].background_action_status is None


@pytest.fixture
def instruction_in_inactive_currency(
    follow_up_context: dict[str, Any],
    delivery_mechanism: Any,
    fsp: Any,
    delivery_template: Any,
    currency_syp_deprecated: Any,
) -> FollowUpInstruction:
    ctx = follow_up_context
    PaymentFactory(
        parent=PaymentListFactory(
            status=PaymentList.Status.ACCEPTED,
            follow_up_instruction=ctx["instruction"],
            program_cycle=ctx["cycle"],
            currency=currency_syp_deprecated,
            delivery_mechanism=delivery_mechanism,
            financial_service_provider=fsp,
            plan_type=PaymentList.PlanType.FOLLOW_UP,
        ),
        program=ctx["program"],
        currency=currency_syp_deprecated,
        delivery_type=delivery_mechanism,
        financial_service_provider=fsp,
        status=Payment.STATUS_PENDING,
    )
    return ctx["instruction"]


def test_follow_up_instruction_delivery_export_xlsx_rejects_inactive_currency(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    instruction_in_inactive_currency: FollowUpInstruction,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], ctx["business_area"], ctx["program"]
    )
    url = reverse(
        "api:payments:follow-up-instructions-delivery-export-xlsx",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": instruction_in_inactive_currency.pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "currency SYP - Syrian Pound (old) is inactive" in str(response.json())
    instruction_in_inactive_currency.refresh_from_db()
    assert instruction_in_inactive_currency.background_action_status is None


def test_follow_up_instruction_delivery_import_xlsx(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    delivery_mechanism: Any,
    fsp: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.ACCEPTED,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        delivery_mechanism=delivery_mechanism,
        financial_service_provider=fsp,
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )
    payment = PaymentFactory(
        parent=pp,
        program=pp.program,
        currency=ctx["currency"],
        delivery_type=delivery_mechanism,
        financial_service_provider=fsp,
        entitlement_quantity=Decimal("100.00"),
        entitlement_quantity_usd=Decimal("100.00"),
        delivered_quantity=Decimal("0.00"),
        status=Payment.STATUS_PENDING,
    )
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["household_id", "delivered_quantity"])
    ws.append([payment.household.unicef_id, "100.00"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    xlsx_file = SimpleUploadedFile("reconciliation.xlsx", buf.read(), content_type="application/vnd.ms-excel")
    url = reverse(
        "api:payments:follow-up-instructions-delivery-import-xlsx",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"file": xlsx_file}, format="multipart")

    assert response.status_code == status.HTTP_200_OK
    instruction = ctx["instruction"]
    instruction.refresh_from_db()
    assert (
        instruction.background_action_status == FollowUpInstruction.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
    )
    assert instruction.reconciliation_import_file is not None


def test_follow_up_instruction_close(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    delivery_mechanism: Any,
    fsp: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_CLOSE_FINISHED], ctx["business_area"], ctx["program"]
    )
    pp = PaymentListFactory(
        status=PaymentList.Status.READY_FOR_CLOSURE,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        delivery_mechanism=delivery_mechanism,
        financial_service_provider=fsp,
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )
    url = reverse(
        "api:payments:follow-up-instructions-close",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url, {"closure_comment": "no verification needed"}, format="json")

    assert response.status_code == status.HTTP_200_OK
    pp.refresh_from_db()
    assert pp.status == PaymentList.Status.CLOSED
    assert response.json()["closure_comment"] == "no verification needed"
    assert response.json()["closed_by"] == f"{ctx['user'].first_name} {ctx['user'].last_name}"


@pytest.fixture
def finished_instruction_child(follow_up_context: dict[str, Any]) -> PaymentList:
    ctx = follow_up_context
    return PaymentListFactory(
        status=PaymentList.Status.FINISHED,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )


def test_follow_up_instruction_ready_for_closure(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    finished_instruction_child: PaymentList,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_MARK_READY_FOR_CLOSURE], ctx["business_area"], ctx["program"]
    )
    url = reverse(
        "api:payments:follow-up-instructions-ready-for-closure",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == FollowUpInstruction.Status.READY_FOR_CLOSURE
    finished_instruction_child.refresh_from_db()
    assert finished_instruction_child.status == PaymentList.Status.READY_FOR_CLOSURE


def test_follow_up_instruction_ready_for_closure_requires_permission(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    finished_instruction_child: PaymentList,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_VIEW_LIST], ctx["business_area"], ctx["program"])
    url = reverse(
        "api:payments:follow-up-instructions-ready-for-closure",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url)

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.fixture
def ready_for_closure_instruction_child(follow_up_context: dict[str, Any]) -> PaymentList:
    ctx = follow_up_context
    return PaymentListFactory(
        status=PaymentList.Status.READY_FOR_CLOSURE,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )


def test_follow_up_instruction_send_back_to_finished(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    ready_for_closure_instruction_child: PaymentList,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_MARK_READY_FOR_CLOSURE], ctx["business_area"], ctx["program"]
    )
    url = reverse(
        "api:payments:follow-up-instructions-send-back-to-finished",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].post(url)

    assert response.status_code == status.HTTP_200_OK
    ready_for_closure_instruction_child.refresh_from_db()
    assert ready_for_closure_instruction_child.status == PaymentList.Status.FINISHED


@pytest.fixture
def in_review_instruction_child(follow_up_context: dict[str, Any]) -> PaymentList:
    ctx = follow_up_context
    return PaymentListFactory(
        status=PaymentList.Status.IN_REVIEW,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )


@patch("hope.apps.payment.api.views.export_pdf_follow_up_instruction_summary_async_task")
def test_follow_up_instruction_export_pdf_queues_the_summary(
    mock_export: Any,
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    in_review_instruction_child: PaymentList,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_EXPORT_PDF_SUMMARY], ctx["business_area"], ctx["program"]
    )

    url = reverse(
        "api:payments:follow-up-instructions-export-pdf-payment-plan-summary",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    mock_export.assert_called_once_with(ctx["instruction"], str(ctx["user"].pk))


@pytest.fixture
def locked_instruction_child(follow_up_context: dict[str, Any]) -> PaymentList:
    ctx = follow_up_context
    return PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        follow_up_instruction=ctx["instruction"],
        program_cycle=ctx["cycle"],
        currency=ctx["currency"],
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )


def test_follow_up_instruction_export_pdf_outside_review_returns_400(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    locked_instruction_child: PaymentList,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(
        ctx["user"], [Permissions.PM_EXPORT_PDF_SUMMARY], ctx["business_area"], ctx["program"]
    )

    url = reverse(
        "api:payments:follow-up-instructions-export-pdf-payment-plan-summary",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": ctx["instruction"].pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert (
        "Export PDF is possible only within Status IN_REVIEW, ACCEPTED, FINISHED, READY_FOR_CLOSURE or CLOSED, "
        "got LOCKED" in str(response.json())
    )


@pytest.fixture
def instruction_with_approval(follow_up_context: dict[str, Any], in_review_instruction_child: PaymentList) -> Any:
    approval_process = ApprovalProcessFactory(follow_up_instruction=follow_up_context["instruction"])
    ApprovalFactory(approval_process=approval_process, comment="approved once")
    return follow_up_context["instruction"]


def test_follow_up_instruction_detail_returns_its_approval_process(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    instruction_with_approval: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_VIEW_DETAILS], ctx["business_area"], ctx["program"])
    url = reverse(
        "api:payments:follow-up-instructions-detail",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": instruction_with_approval.pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["approval_process"][0]["actions"]["approval"][0]["comment"] == "approved once"
    assert data["closed_by"] is None
    assert data["export_pdf_file_summary"] is None


@pytest.fixture
def instruction_with_export_file(follow_up_context: dict[str, Any]) -> Any:
    instruction = follow_up_context["instruction"]
    instruction.export_file = FileTempFactory(
        file=SimpleUploadedFile("payment-list.xlsx", b"data"), created_by=follow_up_context["user"]
    )
    instruction.save(update_fields=["export_file"])
    return instruction


def test_follow_up_instruction_detail_returns_export_file_download_url(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    instruction_with_export_file: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_VIEW_DETAILS], ctx["business_area"], ctx["program"])
    url = reverse(
        "api:payments:follow-up-instructions-detail",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": instruction_with_export_file.pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["export_file_link"] == reverse(
        "download-follow-up-instruction-xlsx", args=[str(instruction_with_export_file.id)]
    )


@pytest.fixture
def instruction_with_summary_pdf(follow_up_context: dict[str, Any]) -> Any:
    instruction = follow_up_context["instruction"]
    instruction.export_pdf_file_summary = FileTempFactory(
        file=SimpleUploadedFile("summary.pdf", b"data"), created_by=follow_up_context["user"]
    )
    instruction.save(update_fields=["export_pdf_file_summary"])
    return instruction


def test_follow_up_instruction_detail_returns_summary_pdf_url(
    follow_up_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    instruction_with_summary_pdf: Any,
) -> None:
    ctx = follow_up_context
    create_user_role_with_permissions(ctx["user"], [Permissions.PM_VIEW_DETAILS], ctx["business_area"], ctx["program"])
    url = reverse(
        "api:payments:follow-up-instructions-detail",
        kwargs={
            "business_area_slug": ctx["business_area"].slug,
            "program_code": ctx["program"].code,
            "pk": instruction_with_summary_pdf.pk,
        },
    )

    response = ctx["client"].get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["export_pdf_file_summary"] == reverse(
        "download-follow-up-instruction-summary-pdf", args=[str(instruction_with_summary_pdf.id)]
    )

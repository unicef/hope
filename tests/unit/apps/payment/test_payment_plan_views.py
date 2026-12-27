from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any, Callable
from unittest import mock
from unittest.mock import patch
from zipfile import BadZipFile

from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.http import Http404
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
import openpyxl
import pytest
from rest_framework import status

from extras.test_utils.factories import (
    BusinessAreaFactory,
    FileTempFactory,
    PaymentFactory,
    PaymentListFactory,
    PaymentListSplitFactory,
    PaymentPlanFactory,
    PaymentVerificationPlanFactory,
    PaymentVerificationSummaryFactory,
    ProgramCycleFactory,
    ProgramFactory,
    UserFactory,
)
from extras.test_utils.factories.core import CurrencyFactory
from extras.test_utils.factories.payment import (
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    FinancialServiceProviderXlsxTemplateFactory,
    FspXlsxTemplatePerDeliveryMechanismFactory,
    PaymentHouseholdSnapshotFactory,
)
from hope.apps.account.permissions import Permissions
from hope.apps.core.celery_tasks import NonRetriableTaskError, async_retry_job_task
from hope.apps.payment.api.serializers import PaymentPlanDetailSerializer
from hope.apps.payment.celery_tasks import (
    export_payment_plan_delivery_xlsx_async_task,
    import_payment_plan_delivery_from_xlsx_async_task,
    notify_payment_plan_reconciliation_import_failure,
)
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.apps.payment.xlsx.xlsx_error import XlsxError
from hope.models import (
    AsyncRetryJob,
    FileTemp,
    LogEntry,
    Payment,
    PaymentList,
    PaymentListSplit,
    PaymentPlan,
    User,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area() -> Any:
    return BusinessAreaFactory(slug="test-ba")


@pytest.fixture
def program(business_area: Any) -> Any:
    return ProgramFactory(business_area=business_area, cycle=False)


@pytest.fixture
def cycle(program: Any) -> Any:
    cycle = ProgramCycleFactory(program=program)
    PaymentPlanFactory(cycle=cycle, dispersion_start_date=None, dispersion_end_date=None)
    return cycle


@pytest.fixture
def user() -> Any:
    return UserFactory()


@pytest.fixture
def client(api_client: Callable, user: Any) -> Any:
    return api_client(user)


def _list_url(ba_slug: str, program_code: str) -> str:
    return reverse(
        "api:payments:payment-plans-list",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code},
    )


def _count_url(ba_slug: str, program_code: str) -> str:
    return reverse(
        "api:payments:payment-plans-count",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code},
    )


def _detail_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-detail",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


def _export_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-delivery-export-xlsx",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


def _import_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-delivery-import-xlsx",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


def _send_xlsx_password_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-send-xlsx-password",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


def _lock_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-lock",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


def _unlock_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-unlock",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


@pytest.fixture
def second_cycle_in_program(cycle: Any) -> Any:
    second_cycle = ProgramCycleFactory(program=cycle.program)
    PaymentPlanFactory(cycle=second_cycle)
    return second_cycle


@pytest.fixture
def extra_group_in_cycle(cycle: Any) -> Any:
    return PaymentPlanFactory(cycle=cycle)


@pytest.fixture
def existing_named_group_in_cycle(cycle: Any) -> Any:
    return PaymentPlanFactory(cycle=cycle, name="Existing Group")


@pytest.fixture
def taken_named_group_in_cycle(cycle: Any) -> Any:
    return PaymentPlanFactory(cycle=cycle, name="Taken Name")


@pytest.fixture
def shared_named_group_in_other_cycle(program: Any) -> Any:
    other_cycle = ProgramCycleFactory(program=program)
    return PaymentPlanFactory(cycle=other_cycle, name="Shared Name")


@pytest.fixture
def group_with_two_aggregated_plans(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        total_entitled_quantity_usd=Decimal("100.00"),
        total_delivered_quantity_usd=Decimal("60.00"),
        total_undelivered_quantity_usd=Decimal("40.00"),
    )
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        total_entitled_quantity_usd=Decimal("200.00"),
        total_delivered_quantity_usd=Decimal("150.00"),
        total_undelivered_quantity_usd=Decimal("50.00"),
    )
    return group


@pytest.fixture
def accepted_group(cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.ACCEPTED
    group.save(update_fields=["status"])
    return group


@pytest.fixture
def group_with_plan(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    PaymentListFactory(business_area=business_area, program_cycle=cycle, payment_plan=group)
    return group


@pytest.fixture
def group_with_accepted_plan(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.ACCEPTED
    group.save(update_fields=["status"])
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
    )
    return group


@pytest.fixture
def group_with_accepted_plan_and_payment(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.ACCEPTED
    group.save(update_fields=["status"])
    fsp = FinancialServiceProviderFactory()
    delivery_mechanism = DeliveryMechanismFactory()
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
    )
    plan = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
        status=PaymentList.Status.ACCEPTED,
    )
    payment = PaymentFactory(parent=plan, financial_service_provider=fsp, delivery_type=delivery_mechanism)
    PaymentHouseholdSnapshotFactory(payment=payment, snapshot_data={})
    return group


@pytest.fixture
def group_with_accepted_follow_up_plan_and_payment(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.ACCEPTED
    group.plan_type = PaymentList.PlanType.FOLLOW_UP
    group.source_payment_plan = PaymentPlanFactory(cycle=cycle)
    group.save(update_fields=["status", "plan_type", "source_payment_plan"])
    fsp = FinancialServiceProviderFactory()
    delivery_mechanism = DeliveryMechanismFactory()
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
    )
    plan = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
        status=PaymentList.Status.ACCEPTED,
        plan_type=PaymentList.PlanType.FOLLOW_UP,
    )
    payment = PaymentFactory(parent=plan, financial_service_provider=fsp, delivery_type=delivery_mechanism)
    PaymentHouseholdSnapshotFactory(payment=payment, snapshot_data={})
    return group


@pytest.fixture
def group_with_accepted_plan_and_payment_no_template(business_area: Any, cycle: Any) -> Any:
    """Accepted plan with an eligible payment but no resolvable FSP XLSX template - export yields no rows."""
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.ACCEPTED
    group.save(update_fields=["status"])
    plan = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
    )
    PaymentFactory(parent=plan)
    return group


@pytest.fixture
def group_with_locked_plan(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.LOCKED,
    )
    return group


@pytest.fixture
def other_business_area_cycle() -> Any:
    other_ba = BusinessAreaFactory(slug="other-ba")
    other_program = ProgramFactory(business_area=other_ba)
    other_cycle = ProgramCycleFactory(program=other_program)
    PaymentPlanFactory(cycle=other_cycle)
    return other_cycle


@pytest.fixture
def groups_for_name_search(cycle: Any) -> dict:
    alpha = PaymentPlanFactory(cycle=cycle, name="Alpha Group")
    beta = PaymentPlanFactory(cycle=cycle, name="Beta Group")
    return {"alpha": alpha, "beta": beta}


@pytest.fixture
def groups_for_unicef_id_search(cycle: Any) -> dict:
    target = PaymentPlanFactory(cycle=cycle)
    other = PaymentPlanFactory(cycle=cycle)
    PaymentPlan.objects.filter(pk=target.pk).update(unicef_id="GRP-FIND-ME")
    target.refresh_from_db()
    return {"target": target, "other": other}


@pytest.fixture
def two_named_groups_zebra_alpha(cycle: Any) -> dict:
    zebra = PaymentPlanFactory(cycle=cycle, name="Zebra")
    alpha = PaymentPlanFactory(cycle=cycle, name="Alpha")
    return {"zebra": zebra, "alpha": alpha}


@pytest.fixture
def two_named_groups_first_second(cycle: Any) -> dict:
    first = PaymentPlanFactory(cycle=cycle, name="First")
    second = PaymentPlanFactory(cycle=cycle, name="Second")
    return {"first": first, "second": second}


@pytest.fixture
def two_cycles_a_b(program: Any) -> dict:
    cycle_b = ProgramCycleFactory(program=program, title="Cycle B")
    cycle_a = ProgramCycleFactory(program=program, title="Cycle A")
    PaymentPlanFactory(cycle=cycle_b)
    PaymentPlanFactory(cycle=cycle_a)
    return {"cycle_a": cycle_a, "cycle_b": cycle_b}


@pytest.fixture
def e2e_import_setup(business_area: Any, cycle: Any) -> dict:
    fsp_one = FinancialServiceProviderFactory(name="E2E FSP One", vision_vendor_number="999111111")
    fsp_two = FinancialServiceProviderFactory(name="E2E FSP Two", vision_vendor_number="999222222")
    dm_one = DeliveryMechanismFactory(code="e2e-cash", name="E2ECash", payment_gateway_id="e2e-cash")
    dm_two = DeliveryMechanismFactory(code="e2e-voucher", name="E2EVoucher", payment_gateway_id="e2e-voucher")
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp_one,
        delivery_mechanism=dm_one,
        xlsx_template=FinancialServiceProviderXlsxTemplateFactory(columns=["payment_id", "delivered_quantity"]),
    )
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp_two,
        delivery_mechanism=dm_two,
        xlsx_template=FinancialServiceProviderXlsxTemplateFactory(columns=["payment_id", "delivered_quantity"]),
    )
    group = PaymentPlanFactory(
        cycle=cycle,
        status=PaymentPlan.Status.ACCEPTED,
        exchange_rate=Decimal("1.0"),
        custom_exchange_rate=True,
    )
    plan_one = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
        financial_service_provider=fsp_one,
        delivery_mechanism=dm_one,
    )
    plan_two = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
        financial_service_provider=fsp_two,
        delivery_mechanism=dm_two,
    )
    payment_one = PaymentFactory(
        parent=plan_one,
        financial_service_provider=fsp_one,
        delivery_type=dm_one,
        program=plan_one.program,
        entitlement_quantity=Decimal("100.00"),
        entitlement_quantity_usd=Decimal("10.00"),
        delivered_quantity=None,
        status=Payment.STATUS_SENT_TO_FSP,
    )
    PaymentHouseholdSnapshotFactory(payment=payment_one, snapshot_data={})
    payment_two = PaymentFactory(
        parent=plan_two,
        financial_service_provider=fsp_two,
        delivery_type=dm_two,
        program=plan_two.program,
        entitlement_quantity=Decimal("200.00"),
        entitlement_quantity_usd=Decimal("20.00"),
        delivered_quantity=None,
        status=Payment.STATUS_SENT_TO_FSP,
    )
    PaymentHouseholdSnapshotFactory(payment=payment_two, snapshot_data={})
    return {"group": group, "payment_one": payment_one, "payment_two": payment_two}


@pytest.fixture
def queued_reconciliation(e2e_import_setup: dict[str, Any], user: User, request: Any) -> dict[str, Any]:
    group = e2e_import_setup["group"]
    payment = e2e_import_setup["payment_one"]
    notification_user = user if request.param else None
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.append(["payment_id", "delivered_quantity"])
    worksheet.append([str(payment.unicef_id), Decimal("75.00")])
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    file_temp = FileTempFactory(
        object_id=group.pk,
        content_type=ContentType.objects.get_for_model(group),
        created_by=notification_user,
        file=SimpleUploadedFile(
            "import.xlsx",
            buffer.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        extras={"override": False, "null_delivery_policy": "reset"},
    )
    group.delivery_import_file = file_temp
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
    group.save(update_fields=["delivery_import_file", "background_action_status"])
    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        import_payment_plan_delivery_from_xlsx_async_task(group)
    return {**e2e_import_setup, "job": AsyncRetryJob.objects.latest("pk")}


def test_list_groups_for_cycle(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    second_cycle_in_program: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    with CaptureQueriesContext(connection) as ctx:
        response = client.get(_list_url(business_area.slug, program.code), {"cycle": str(cycle.id)})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert len(results) == 1
    assert results[0]["cycle"] == {"id": str(cycle.id), "title": cycle.title}
    assert len(ctx.captured_queries) == 13


def test_list_groups_no_cycle_filter(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    second_cycle_in_program: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    # cycle auto-creates 1 group; second cycle auto-creates another
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(_list_url(business_area.slug, program.code))

    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["results"]) == 2
    assert len(ctx.captured_queries) == 13


def test_count_groups_for_cycle(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    second_cycle_in_program: Any,
    extra_group_in_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    response = client.get(_count_url(business_area.slug, program.code), {"cycle": str(cycle.id)})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 2  # the cycle's group + one added


def test_count_groups_no_cycle_filter(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    second_cycle_in_program: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    response = client.get(_count_url(business_area.slug, program.code))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 2  # one group per cycle


def test_create_group_under_cycle(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(_list_url(business_area.slug, program.code), {"name": "New Group", "cycle": str(cycle.id)})

    assert response.status_code == status.HTTP_201_CREATED
    data = response.json()
    assert data["name"] == "New Group"
    assert data["cycle"] == str(cycle.id)
    assert data["unicef_id"] is not None
    assert PaymentPlan.objects.filter(id=data["id"]).exists()


def test_create_group_duplicate_name_in_same_cycle_rejected(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    existing_named_group_in_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _list_url(business_area.slug, program.code),
        {"name": existing_named_group_in_cycle.name, "cycle": str(cycle.id)},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["name"][0] == "A payment plan named 'Existing Group' already exists in this cycle."


def test_create_group_same_name_different_cycle_allowed(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    shared_named_group_in_other_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _list_url(business_area.slug, program.code),
        {"name": shared_named_group_in_other_cycle.name, "cycle": str(cycle.id)},
    )

    assert response.status_code == status.HTTP_201_CREATED


def test_create_group_status_in_payload_ignored(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _list_url(business_area.slug, program.code),
        {"name": "New Master", "cycle": str(cycle.id), "status": PaymentPlan.Status.CLOSED},
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert PaymentPlan.objects.get(id=response.json()["id"]).status == PaymentPlan.Status.OPEN


def test_create_group_with_fsp_and_currency(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)
    fsp = FinancialServiceProviderFactory()
    fsp.allowed_business_areas.add(business_area)
    currency = CurrencyFactory(code="PLN", name="Polish Zloty")

    response = client.post(
        _list_url(business_area.slug, program.code),
        {
            "name": "Configured Group",
            "cycle": str(cycle.id),
            "financial_service_provider": str(fsp.id),
            "currency": "PLN",
        },
    )

    assert response.status_code == status.HTTP_201_CREATED
    group = PaymentPlan.objects.get(id=response.json()["id"])
    assert group.financial_service_provider == fsp
    assert group.currency == currency


def test_create_group_with_dispersion_dates(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _list_url(business_area.slug, program.code),
        {
            "name": "Dated Group",
            "cycle": str(cycle.id),
            "dispersion_start_date": "2099-01-01",
            "dispersion_end_date": "2099-01-31",
        },
    )

    assert response.status_code == status.HTTP_201_CREATED
    group = PaymentPlan.objects.get(id=response.json()["id"])
    assert group.dispersion_start_date == date(2099, 1, 1)
    assert group.dispersion_end_date == date(2099, 1, 31)


def test_create_group_with_dispersion_end_before_start_rejected(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _list_url(business_area.slug, program.code),
        {
            "name": "Backwards Group",
            "cycle": str(cycle.id),
            "dispersion_start_date": "2099-01-31",
            "dispersion_end_date": "2099-01-01",
        },
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Dispersion End Date [2099-01-01] cannot be earlier than Dispersion Start Date [2099-01-31]" in str(
        response.json()
    )
    assert not PaymentPlan.objects.filter(name="Backwards Group").exists()


def test_create_group_with_past_dispersion_end_date_rejected(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _list_url(business_area.slug, program.code),
        {"name": "Past Group", "cycle": str(cycle.id), "dispersion_end_date": "2020-01-01"},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Dispersion End Date [2020-01-01] cannot be a past date" in str(response.json())


def test_create_group_with_fsp_not_allowed_in_business_area_rejected(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)
    foreign_fsp = FinancialServiceProviderFactory()

    response = client.post(
        _list_url(business_area.slug, program.code),
        {"name": "Foreign FSP Group", "cycle": str(cycle.id), "financial_service_provider": str(foreign_fsp.id)},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "financial_service_provider" in response.json()
    assert not PaymentPlan.objects.filter(name="Foreign FSP Group").exists()


def test_list_shows_group_fsp_and_currency(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)
    fsp = FinancialServiceProviderFactory(name="Listed FSP")
    group = PaymentPlanFactory(
        cycle=cycle, financial_service_provider=fsp, currency=CurrencyFactory(code="PLN", name="Polish Zloty")
    )

    response = client.get(_list_url(business_area.slug, program.code), {"cycle": str(cycle.id)})

    assert response.status_code == status.HTTP_200_OK
    listed = next(row for row in response.json()["results"] if row["id"] == str(group.id))
    assert listed["financial_service_provider"]["name"] == "Listed FSP"
    assert listed["currency"] == "PLN"


def test_list_filter_by_status(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)
    locked_payment_plan = PaymentPlanFactory(cycle=cycle, name="Locked", status=PaymentPlan.Status.LOCKED)
    PaymentPlanFactory(cycle=cycle, name="Open", status=PaymentPlan.Status.OPEN)

    response = client.get(_list_url(business_area.slug, program.code), {"status": PaymentPlan.Status.LOCKED})

    assert response.status_code == status.HTTP_200_OK
    returned_ids = {row["id"] for row in response.json()["results"]}
    assert returned_ids == {str(locked_payment_plan.id)}


@pytest.fixture
def group_with_lockable_plan(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    delivery_mechanism = DeliveryMechanismFactory()
    fsp = FinancialServiceProviderFactory()
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
    )
    currency = CurrencyFactory()
    group.financial_service_provider = fsp
    group.currency = currency
    group.save(update_fields=["financial_service_provider", "currency"])
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.LOCKED,
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
        currency=currency,
    )
    return group


def test_lock_group_with_correct_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_lockable_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_LOCK_AND_UNLOCK_FSP], business_area, program=program)

    response = client.post(_lock_url(business_area.slug, program.code, group_with_lockable_plan.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.LOCKED


def test_lock_group_without_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_lockable_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.post(_lock_url(business_area.slug, program.code, group_with_lockable_plan.id))

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.enable_activity_log
def test_lock_group_logs_activity_entry(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_lockable_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_LOCK_AND_UNLOCK_FSP], business_area, program=program)

    response = client.post(_lock_url(business_area.slug, program.code, group_with_lockable_plan.id))

    assert response.status_code == status.HTTP_200_OK
    log = LogEntry.objects.get(
        content_type=ContentType.objects.get_for_model(PaymentPlan),
        object_id=group_with_lockable_plan.pk,
    )
    assert log.user == user
    assert log.changes["status"] == {
        "from": PaymentPlan.Status.OPEN,
        "to": PaymentPlan.Status.LOCKED,
    }


def test_unlock_group_with_correct_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_lockable_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_LOCK_AND_UNLOCK_FSP], business_area, program=program)
    client.post(_lock_url(business_area.slug, program.code, group_with_lockable_plan.id))

    response = client.post(_unlock_url(business_area.slug, program.code, group_with_lockable_plan.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.OPEN


def test_lock_group_without_payment_lists_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_LOCK_AND_UNLOCK_FSP], business_area, program=program)
    empty_group = cycle.payment_plans.first()

    response = client.post(_lock_url(business_area.slug, program.code, empty_group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "without Payment Lists" in str(response.json())


def test_retrieve_detail_aggregated_totals(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_two_aggregated_plans: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_with_two_aggregated_plans.id))

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert Decimal(data["total_entitled_quantity_usd"]) == Decimal("300.00")
    assert Decimal(data["total_delivered_quantity_usd"]) == Decimal("210.00")
    assert Decimal(data["total_undelivered_quantity_usd"]) == Decimal("90.00")
    assert data["payment_lists_count"] == 2


@pytest.fixture
def group_with_verified_plan(group_with_plan: Any) -> Any:
    payment_list = group_with_plan.payment_lists.first()
    PaymentVerificationSummaryFactory(payment_list=payment_list)
    PaymentVerificationPlanFactory(payment_list=payment_list, responded_count=1)
    return group_with_plan


@pytest.fixture
def group_with_delivered_and_verified_payments(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    payment_list = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        total_households_count=3,
        total_individuals_count=7,
    )
    PaymentFactory(parent=payment_list, status=Payment.STATUS_DISTRIBUTION_SUCCESS)
    PaymentFactory(parent=payment_list, status=Payment.STATUS_DISTRIBUTION_PARTIAL)
    PaymentFactory(parent=payment_list, status=Payment.STATUS_NOT_DISTRIBUTED)
    PaymentVerificationSummaryFactory(payment_list=payment_list)
    PaymentVerificationPlanFactory(
        payment_list=payment_list,
        responded_count=2,
        received_count=1,
        not_received_count=1,
        received_with_problems_count=0,
    )
    return group


def test_retrieve_detail_closure_summary_counts_payments_and_verifications_of_every_list(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_delivered_and_verified_payments: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_with_delivered_and_verified_payments.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["closure_summary"] == {
        "total_households_count": 3,
        "total_individuals_count": 7,
        "number_of_payments": 3,
        "delivered_fully": 1,
        "delivered_partially": 1,
        "not_delivered": 1,
        "verified": 2,
        "received": 1,
        "not_received": 1,
        "received_with_problems": 0,
    }


def test_retrieve_detail_has_verification_false_without_responded_verification(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_with_plan.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["has_verification"] is False


def test_retrieve_detail_has_verification_true_when_every_list_was_verified(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_verified_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_with_verified_plan.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["has_verification"] is True


def test_retrieve_detail_can_export_true_for_unexported_accepted_plan(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_with_accepted_plan.id))

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["can_export"] is True


def test_retrieve_detail_can_export_false_for_open_plan(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_with_plan.id))

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["can_export"] is False


def test_retrieve_detail_can_export_false_when_already_exported(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_export_file: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_with_export_file.id))

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["can_export"] is False
    assert data["can_regenerate_export"] is True
    assert data["export_file_delivery"] == reverse("download-payment-plan-xlsx", args=[str(group_with_export_file.id)])
    assert data["export_file_has_password"] is False


def test_delete_group_with_no_plans_succeeds(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    extra_group_in_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_DELETE], business_area, program=program)

    response = client.delete(_detail_url(business_area.slug, program.code, extra_group_in_cycle.id))

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not PaymentPlan.objects.filter(id=extra_group_in_cycle.id).exists()


def test_delete_last_group_in_cycle_succeeds(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_DELETE], business_area, program=program)

    group = cycle.payment_plans.get()

    response = client.delete(_detail_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not PaymentPlan.objects.filter(id=group.id).exists()


def test_delete_group_with_plans_blocked(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_DELETE], business_area, program=program)

    response = client.delete(_detail_url(business_area.slug, program.code, group_with_plan.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()[0] == "Cannot delete a payment plan that has payment lists."
    assert PaymentPlan.objects.filter(id=group_with_plan.id).exists()


def test_list_excludes_other_business_area(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    other_business_area_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    # cycle auto-creates 1 group in business_area
    other_ba = BusinessAreaFactory(slug="other-ba")
    other_program = ProgramFactory(business_area=other_ba, cycle=False)
    ProgramCycleFactory(program=other_program)  # auto-creates 1 group in other_ba

    response = client.get(_list_url(business_area.slug, program.code))

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert len(results) == 1
    assert results[0]["cycle"]["id"] == str(cycle.id)


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_VIEW_LIST], status.HTTP_200_OK),
        ([Permissions.PM_PAYMENT_PLAN_CREATE], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_list_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)

    response = client.get(_list_url(business_area.slug, program.code))

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_CREATE], status.HTTP_201_CREATED),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_LIST], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_create_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)

    response = client.post(_list_url(business_area.slug, program.code), {"name": "X", "cycle": str(cycle.id)})

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], status.HTTP_200_OK),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_LIST], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_retrieve_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)

    group = cycle.payment_plans.first()

    response = client.get(_detail_url(business_area.slug, program.code, group.id))

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_UPDATE], status.HTTP_200_OK),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_LIST], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_update_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)

    group = cycle.payment_plans.first()

    response = client.put(_detail_url(business_area.slug, program.code, group.id), {"name": "Renamed"})

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_DELETE], status.HTTP_204_NO_CONTENT),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_LIST], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_delete_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    extra_group_in_cycle: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)

    response = client.delete(_detail_url(business_area.slug, program.code, extra_group_in_cycle.id))

    assert response.status_code == expected_status


def test_update_group_name_succeeds(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)

    group = cycle.payment_plans.first()

    response = client.put(_detail_url(business_area.slug, program.code, group.id), {"name": "Renamed Group"})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["name"] == "Renamed Group"
    group.refresh_from_db()
    assert group.name == "Renamed Group"


def test_update_group_rejects_version_read_before_another_edit(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = cycle.payment_plans.first()
    version_read_by_both_users = group.version
    client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": "First Edit", "version": version_read_by_both_users},
    )

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": "Second Edit", "version": version_read_by_both_users},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Someone has modified this" in str(response.json())
    group.refresh_from_db()
    assert group.name == "First Edit"


def test_update_group_fsp_and_currency_succeeds(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = cycle.payment_plans.first()
    fsp = FinancialServiceProviderFactory()
    fsp.allowed_business_areas.add(business_area)
    currency = CurrencyFactory(code="PLN", name="Polish Zloty")

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "financial_service_provider": str(fsp.id), "currency": "PLN"},
    )

    assert response.status_code == status.HTTP_200_OK
    group.refresh_from_db()
    assert group.financial_service_provider == fsp
    assert group.currency == currency


def test_update_group_dispersion_dates_succeeds(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = cycle.payment_plans.first()

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "dispersion_start_date": "2099-02-01", "dispersion_end_date": "2099-02-28"},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["dispersion_start_date"] == "2099-02-01"
    group.refresh_from_db()
    assert group.dispersion_start_date == date(2099, 2, 1)
    assert group.dispersion_end_date == date(2099, 2, 28)


@pytest.fixture
def group_with_rate_and_open_plan(cycle):
    group = cycle.payment_plans.first()
    group.currency = CurrencyFactory(code="PLN", name="Polish Zloty")
    group.exchange_rate = Decimal("1.25000000")
    group.exchange_rate_last_changed_on = date(2020, 1, 1)
    group.dispersion_start_date = date(1999, 1, 1)
    group.dispersion_end_date = date(2000, 11, 11)
    group.save(
        update_fields=[
            "currency",
            "exchange_rate",
            "exchange_rate_last_changed_on",
            "dispersion_start_date",
            "dispersion_end_date",
        ]
    )
    PaymentListFactory(program_cycle=cycle, payment_plan=group, status=PaymentList.Status.OPEN)
    return group


@pytest.fixture
def group_without_rate_and_open_plan(cycle):
    group = cycle.payment_plans.first()
    group.currency = CurrencyFactory(code="PLN", name="Polish Zloty")
    group.save(update_fields=["currency"])
    PaymentListFactory(program_cycle=cycle, payment_plan=group, status=PaymentList.Status.OPEN)
    return group


@pytest.fixture
def group_with_custom_rate_and_draft_plan(cycle, user):
    group = cycle.payment_plans.first()
    group.currency = CurrencyFactory(code="PLN", name="Polish Zloty")
    group.exchange_rate = Decimal("1.25000000")
    group.exchange_rate_last_changed_on = date(2020, 1, 1)
    group.custom_exchange_rate = True
    group.custom_exchange_rate_set_by = user
    group.save(
        update_fields=[
            "currency",
            "exchange_rate",
            "exchange_rate_last_changed_on",
            "custom_exchange_rate",
            "custom_exchange_rate_set_by",
        ]
    )
    PaymentListFactory(program_cycle=cycle, payment_plan=group, status=PaymentList.Status.DRAFT)
    CurrencyFactory(code="EUR", name="Euro")
    return group


@pytest.mark.parametrize(
    "extra_fields",
    [{}, {"dispersion_start_date": "2099-02-01", "dispersion_end_date": "2099-02-28"}],
    ids=["currency-only", "currency-and-dates"],
)
@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_update_group_currency_clears_rate_without_refresh(
    mock_queue,
    extra_fields,
    group_with_custom_rate_and_draft_plan,
    client,
    user,
    business_area,
    program,
    create_user_role_with_permissions,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = group_with_custom_rate_and_draft_plan

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "currency": "EUR", **extra_fields},
    )

    group.refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert group.currency.code == "EUR"
    assert group.exchange_rate is None
    assert group.exchange_rate_last_changed_on is None
    assert group.custom_exchange_rate is False
    assert group.custom_exchange_rate_set_by is None
    assert group.background_action_status is None
    mock_queue.assert_not_called()


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_update_group_start_date_after_end_date_keeps_rate_without_refresh(
    mock_queue,
    group_with_rate_and_open_plan,
    client,
    user,
    business_area,
    program,
    create_user_role_with_permissions,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = group_with_rate_and_open_plan

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "dispersion_start_date": "2000-02-01"},
    )

    group.refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert group.dispersion_start_date == date(2000, 2, 1)
    assert group.dispersion_end_date == date(2000, 11, 11)
    assert group.exchange_rate == Decimal("1.25000000")
    assert group.exchange_rate_last_changed_on == date(2020, 1, 1)
    assert group.background_action_status is None
    mock_queue.assert_not_called()


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_update_group_dates_leaves_unset_rate_until_entitlement(
    mock_queue,
    group_without_rate_and_open_plan,
    client,
    user,
    business_area,
    program,
    create_user_role_with_permissions,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = group_without_rate_and_open_plan

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "dispersion_start_date": "2099-02-01", "dispersion_end_date": "2099-02-28"},
    )

    group.refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert group.exchange_rate is None
    assert group.exchange_rate_last_changed_on is None
    assert group.background_action_status is None
    mock_queue.assert_not_called()


def test_update_group_dispersion_dates_rejected_when_group_is_locked(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = cycle.payment_plans.first()
    PaymentPlan.objects.filter(pk=group.pk).update(status=PaymentPlan.Status.LOCKED)

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "dispersion_start_date": "2099-02-01", "dispersion_end_date": "2099-02-28"},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Dispersion Dates can be changed only while the Payment Plan is Open." in str(response.json())
    group.refresh_from_db()
    assert group.dispersion_start_date is None


def test_update_group_past_dispersion_end_date_rejected(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = cycle.payment_plans.first()

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "dispersion_start_date": "2020-01-01", "dispersion_end_date": "2020-01-31"},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Dispersion End Date [2020-01-31] cannot be a past date" in str(response.json())
    group.refresh_from_db()
    assert group.dispersion_end_date is None


def test_update_group_start_date_keeps_unchanged_past_end_date(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = cycle.payment_plans.first()
    PaymentPlan.objects.filter(pk=group.pk).update(
        dispersion_start_date=date(2020, 1, 10), dispersion_end_date=date(2020, 1, 31)
    )

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "dispersion_start_date": "2020-01-01", "dispersion_end_date": "2020-01-31"},
    )

    assert response.status_code == status.HTTP_200_OK
    group.refresh_from_db()
    assert group.dispersion_start_date == date(2020, 1, 1)
    assert group.dispersion_end_date == date(2020, 1, 31)


def test_update_group_fsp_rejected_when_target_population_is_locked(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)
    group = cycle.payment_plans.first()
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.TP_LOCKED,
    )
    fsp = FinancialServiceProviderFactory()
    fsp.allowed_business_areas.add(business_area)

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": group.name, "financial_service_provider": str(fsp.id)},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    group.refresh_from_db()
    assert group.financial_service_provider is None


def test_update_group_name_duplicate_in_same_cycle_rejected(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    taken_named_group_in_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)

    group = cycle.payment_plans.exclude(pk=taken_named_group_in_cycle.pk).first()

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": taken_named_group_in_cycle.name},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Taken Name" in response.json()["name"][0]


def test_update_group_name_same_as_self_succeeds(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)

    group = cycle.payment_plans.first()
    original_name = group.name

    response = client.put(_detail_url(business_area.slug, program.code, group.id), {"name": original_name})

    assert response.status_code == status.HTTP_200_OK


def test_update_group_name_same_as_other_cycle_allowed(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    shared_named_group_in_other_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_UPDATE], business_area, program=program)

    group = cycle.payment_plans.first()

    response = client.put(
        _detail_url(business_area.slug, program.code, group.id),
        {"name": shared_named_group_in_other_cycle.name},
    )

    assert response.status_code == status.HTTP_200_OK


def test_list_cache_invalidated_on_group_create(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_PAYMENT_PLAN_VIEW_LIST, Permissions.PM_PAYMENT_PLAN_CREATE],
        business_area,
        program=program,
    )

    with CaptureQueriesContext(connection) as miss_ctx:
        first = client.get(_list_url(business_area.slug, program.code))
    assert first.status_code == status.HTTP_200_OK
    etag_before = first.headers["etag"]

    with CaptureQueriesContext(connection) as hit_ctx:
        cached = client.get(_list_url(business_area.slug, program.code))
    assert cached.status_code == status.HTTP_200_OK
    assert cached.headers["etag"] == etag_before
    assert len(hit_ctx.captured_queries) == 4
    assert len(miss_ctx.captured_queries) == 13

    with TestCase.captureOnCommitCallbacks(execute=True):
        client.post(_list_url(business_area.slug, program.code), {"name": "New Group", "cycle": str(cycle.id)})

    with CaptureQueriesContext(connection) as invalidated_ctx:
        second = client.get(_list_url(business_area.slug, program.code))
    assert second.status_code == status.HTTP_200_OK
    assert second.headers["etag"] != etag_before
    assert len(invalidated_ctx.captured_queries) == 7


def test_list_cache_invalidated_on_group_rename(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_PAYMENT_PLAN_VIEW_LIST, Permissions.PM_PAYMENT_PLAN_UPDATE],
        business_area,
        program=program,
    )

    group = cycle.payment_plans.first()

    with CaptureQueriesContext(connection) as miss_ctx:
        first = client.get(_list_url(business_area.slug, program.code))
    assert first.status_code == status.HTTP_200_OK
    etag_before = first.headers["etag"]

    with CaptureQueriesContext(connection) as hit_ctx:
        cached = client.get(_list_url(business_area.slug, program.code))
    assert cached.status_code == status.HTTP_200_OK
    assert cached.headers["etag"] == etag_before
    assert len(hit_ctx.captured_queries) == 4
    assert len(miss_ctx.captured_queries) == 13

    with TestCase.captureOnCommitCallbacks(execute=True):
        client.put(_detail_url(business_area.slug, program.code, group.id), {"name": "Renamed"})

    with CaptureQueriesContext(connection) as invalidated_ctx:
        second = client.get(_list_url(business_area.slug, program.code))
    assert second.status_code == status.HTTP_200_OK
    assert second.headers["etag"] != etag_before
    assert len(invalidated_ctx.captured_queries) == 7


def test_list_cache_invalidated_on_group_delete(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    extra_group_in_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_PAYMENT_PLAN_VIEW_LIST, Permissions.PM_PAYMENT_PLAN_DELETE],
        business_area,
        program=program,
    )

    group = extra_group_in_cycle

    with CaptureQueriesContext(connection) as miss_ctx:
        first = client.get(_list_url(business_area.slug, program.code))
    assert first.status_code == status.HTTP_200_OK
    etag_before = first.headers["etag"]

    with CaptureQueriesContext(connection) as hit_ctx:
        cached = client.get(_list_url(business_area.slug, program.code))
    assert cached.status_code == status.HTTP_200_OK
    assert cached.headers["etag"] == etag_before
    assert len(hit_ctx.captured_queries) == 4
    assert len(miss_ctx.captured_queries) == 13

    with TestCase.captureOnCommitCallbacks(execute=True):
        client.delete(_detail_url(business_area.slug, program.code, group.id))

    with CaptureQueriesContext(connection) as invalidated_ctx:
        second = client.get(_list_url(business_area.slug, program.code))
    assert second.status_code == status.HTTP_200_OK
    assert second.headers["etag"] != etag_before
    assert len(invalidated_ctx.captured_queries) == 7


@pytest.mark.parametrize(
    ("ordering", "reverse"),
    [("name", False), ("-name", True)],
)
def test_list_ordering_by_name(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    two_named_groups_zebra_alpha: Any,
    create_user_role_with_permissions: Any,
    ordering: str,
    reverse: bool,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    response = client.get(_list_url(business_area.slug, program.code), {"ordering": ordering})

    assert response.status_code == status.HTTP_200_OK
    names = [r["name"] for r in response.json()["results"]]
    assert names == sorted(names, reverse=reverse)


def test_list_ordering_by_created_at_descending(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    two_named_groups_first_second: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    response = client.get(_list_url(business_area.slug, program.code), {"ordering": "-created_at"})

    assert response.status_code == status.HTTP_200_OK
    ids = [r["id"] for r in response.json()["results"]]
    assert ids.index(str(two_named_groups_first_second["second"].id)) < ids.index(
        str(two_named_groups_first_second["first"].id)
    )


@pytest.mark.parametrize(
    ("ordering", "first_key", "second_key"),
    [("cycle", "cycle_a", "cycle_b"), ("-cycle", "cycle_b", "cycle_a")],
)
def test_list_ordering_by_cycle_title(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    two_cycles_a_b: Any,
    create_user_role_with_permissions: Any,
    ordering: str,
    first_key: str,
    second_key: str,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)
    first_group = two_cycles_a_b[first_key].payment_plans.first()
    second_group = two_cycles_a_b[second_key].payment_plans.first()

    response = client.get(_list_url(business_area.slug, program.code), {"ordering": ordering})

    assert response.status_code == status.HTTP_200_OK
    ids = [r["id"] for r in response.json()["results"]]
    assert ids.index(str(first_group.id)) < ids.index(str(second_group.id))


def test_search_by_name(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    groups_for_name_search: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    response = client.get(_list_url(business_area.slug, program.code), {"search": "Alpha"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    returned_ids = {r["id"] for r in results}
    assert str(groups_for_name_search["alpha"].id) in returned_ids
    assert str(groups_for_name_search["beta"].id) not in returned_ids


def test_search_by_unicef_id(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    groups_for_unicef_id_search: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)

    response = client.get(_list_url(business_area.slug, program.code), {"search": "FIND-ME"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    returned_ids = {r["id"] for r in results}
    assert str(groups_for_unicef_id_search["target"].id) in returned_ids
    assert str(groups_for_unicef_id_search["other"].id) not in returned_ids


def test_search_by_uuid(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    groups_for_name_search: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_LIST], business_area, program=program)
    target = groups_for_name_search["alpha"]

    response = client.get(_list_url(business_area.slug, program.code), {"search": str(target.id)})

    assert response.status_code == status.HTTP_200_OK
    assert [group["id"] for group in response.json()["results"]] == [str(target.id)]


def test_export_with_correct_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["id"] == str(group.id)
    mocked_task.assert_not_called()


def test_export_sets_background_action_status_to_exporting(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment
    version_before_export = group.version

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task"):
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    assert group.version != version_before_export


@pytest.mark.enable_activity_log
def test_export_logs_activity_entry(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task"):
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    log = LogEntry.objects.get(content_type=ContentType.objects.get_for_model(PaymentPlan), object_id=group.pk)
    assert log.action == LogEntry.UPDATE
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": None,
        "to": PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING,
    }
    assert list(log.programs.values_list("pk", flat=True)) == [program.pk]


def test_export_when_already_exporting_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    group.save(update_fields=["background_action_status"])

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Another background action is already in progress." in str(response.json())
    mocked_task.assert_not_called()


def test_export_on_group_not_accepted_or_finished_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_locked_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_locked_plan

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Export is possible only within Status ACCEPTED or FINISHED, got OPEN" in str(response.json())
    mocked_task.assert_not_called()
    group.refresh_from_db()
    assert group.background_action_status is None


def test_export_follow_up_group_queues_task(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_follow_up_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_follow_up_plan_and_payment

    with (
        patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    mocked_task.assert_called_once()


def test_export_without_eligible_payments_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "there are no eligible payments to export." in str(response.json())
    mocked_task.assert_not_called()
    group.refresh_from_db()
    assert group.background_action_status is None


@pytest.fixture
def accepted_group_without_plans(cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.ACCEPTED
    group.save(update_fields=["status"])
    return group


def test_export_group_without_payment_lists_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_without_plans: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, accepted_group_without_plans.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Export requires at least one payment list in the payment plan." in str(response.json())
    mocked_task.assert_not_called()


def test_export_without_resolvable_template_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment_no_template: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment_no_template

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "no FSP XLSX Template" in response.json()[0]
    mocked_task.assert_not_called()
    group.refresh_from_db()
    assert group.background_action_status is None


@pytest.mark.enable_activity_log
def test_export_task_error_logs_activity_entry(
    user: Any,
    program: Any,
    group_with_accepted_plan_and_payment_no_template: Any,
) -> None:
    group = group_with_accepted_plan_and_payment_no_template
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    group.save(update_fields=["background_action_status"])

    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        export_payment_plan_delivery_xlsx_async_task(group, str(user.pk))
    job = AsyncRetryJob.objects.latest("pk")
    with pytest.raises(NonRetriableTaskError):
        async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)

    log = LogEntry.objects.get(content_type=ContentType.objects.get_for_model(PaymentPlan), object_id=group.pk)
    assert log.action == LogEntry.UPDATE
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING,
        "to": PaymentPlan.BackgroundActionStatus.XLSX_EXPORT_ERROR,
    }


@pytest.mark.enable_activity_log
def test_export_task_unexpected_error_logs_activity_entry(
    user: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
) -> None:
    group = group_with_accepted_plan_and_payment
    template = FinancialServiceProviderXlsxTemplateFactory()
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    group.save(update_fields=["background_action_status"])

    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        export_payment_plan_delivery_xlsx_async_task(group, str(user.pk), str(template.pk))
    # the template disappears before the worker picks the job up
    template.delete()
    job = AsyncRetryJob.objects.latest("pk")
    with pytest.raises(Http404):
        async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)

    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_EXPORT_ERROR
    log = LogEntry.objects.get(content_type=ContentType.objects.get_for_model(PaymentPlan), object_id=group.pk)
    assert log.action == LogEntry.UPDATE
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING,
        "to": PaymentPlan.BackgroundActionStatus.XLSX_EXPORT_ERROR,
    }


@pytest.mark.enable_activity_log
def test_export_task_success_logs_activity_entry(
    user: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
) -> None:
    group = group_with_accepted_plan_and_payment
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    group.save(update_fields=["background_action_status"])

    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        export_payment_plan_delivery_xlsx_async_task(group, str(user.pk))
    job = AsyncRetryJob.objects.latest("pk")
    async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)

    group.refresh_from_db()
    assert group.background_action_status is None
    log = LogEntry.objects.get(content_type=ContentType.objects.get_for_model(PaymentPlan), object_id=group.pk)
    assert log.action == LogEntry.UPDATE
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING,
        "to": None,
    }
    assert list(log.programs.values_list("pk", flat=True)) == [program.pk]


def test_export_queues_async_task_on_commit(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment

    with (
        patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    mocked_task.assert_called_once()
    called_group, called_user_id, called_template_id = mocked_task.call_args[0]
    assert called_group.id == group.id
    assert called_user_id == str(user.pk)
    assert called_template_id is None


def test_export_rejected_for_group_in_other_business_area(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    other_business_area_cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    other_group = other_business_area_cycle.payment_plans.first()

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task"):
        response = client.post(_export_url(business_area.slug, program.code, other_group.id))

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], status.HTTP_200_OK),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_LIST], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_PAYMENT_PLAN_CREATE], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_PAYMENT_PLAN_UPDATE], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_PAYMENT_PLAN_DELETE], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_export_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)
    group = group_with_accepted_plan_and_payment

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task"):
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == expected_status


def _send_group_to_payment_gateway_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-send-to-payment-gateway",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


def test_detail_can_send_to_payment_gateway_true(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    create_sendable_payment_list: Callable,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)
    group = cycle.payment_plans.first()
    create_sendable_payment_list(cycle, group)

    response = client.get(_detail_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["can_send_to_payment_gateway"] is True


def test_detail_can_send_to_payment_gateway_false_without_sendable_plan(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)
    group = cycle.payment_plans.first()
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.OPEN,
    )

    response = client.get(_detail_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["can_send_to_payment_gateway"] is False


@pytest.fixture
def create_sendable_payment_list(business_area: Any) -> Callable:
    def _create_sendable_payment_list(cycle: Any, group: Any) -> Any:
        payment_list = PaymentListFactory(
            business_area=business_area,
            program_cycle=cycle,
            payment_plan=group,
            status=PaymentList.Status.ACCEPTED,
            financial_service_provider=FinancialServiceProviderFactory(),
            use_payment_gateway=True,
        )
        PaymentListSplitFactory(payment_list=payment_list)
        return payment_list

    return _create_sendable_payment_list


def test_send_group_to_payment_gateway_dispatches_each_plan(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    create_sendable_payment_list: Callable,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = accepted_group
    plan_a = create_sendable_payment_list(cycle, group)
    plan_b = create_sendable_payment_list(cycle, group)

    with (
        mock.patch(
            "hope.apps.payment.services.payment_list_services.PaymentListService.__init__",
            return_value=None,
        ) as mock_service_init,
        mock.patch(
            "hope.apps.payment.services.payment_list_services.PaymentListService.execute_update_status_action"
        ) as mock_execute_update_status_action,
    ):
        response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert mock_execute_update_status_action.call_count == 2
    dispatched_actions = {
        call.kwargs["input_data"]["action"] for call in mock_execute_update_status_action.call_args_list
    }
    assert dispatched_actions == {PaymentList.Action.SEND_TO_PAYMENT_GATEWAY}

    init_targets = {call.args[0].pk for call in mock_service_init.mock_calls}
    assert init_targets == {plan_a.pk, plan_b.pk}


@pytest.mark.enable_activity_log
def test_send_group_to_payment_gateway_logs_activity_entry_per_plan(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    create_sendable_payment_list: Callable,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = accepted_group
    plan_a = create_sendable_payment_list(cycle, group)
    plan_b = create_sendable_payment_list(cycle, group)

    response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK, response.json()
    logs = LogEntry.objects.filter(content_type=ContentType.objects.get_for_model(PaymentList))
    assert set(logs.values_list("object_id", flat=True)) == {plan_a.pk, plan_b.pk}
    log_a = logs.get(object_id=plan_a.pk)
    assert log_a.action == LogEntry.UPDATE
    assert log_a.user == user
    assert log_a.changes["background_action_status"] == {
        "from": None,
        "to": PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY,
    }
    assert list(log_a.programs.values_list("pk", flat=True)) == [program.pk]


def test_send_group_to_payment_gateway_with_no_plans_fails(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = PaymentPlanFactory(cycle=cycle, name="Empty Payment Plan", status=PaymentPlan.Status.ACCEPTED)

    response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "No payment lists can be sent" in response.json()[0]


def test_send_group_to_payment_gateway_dispatches_only_sendable_plans(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    create_sendable_payment_list: Callable,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = accepted_group
    sendable = create_sendable_payment_list(cycle, group)
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.OPEN,
    )

    with (
        mock.patch(
            "hope.apps.payment.services.payment_list_services.PaymentListService.__init__",
            return_value=None,
        ) as service_init,
        mock.patch(
            "hope.apps.payment.services.payment_list_services.PaymentListService.execute_update_status_action"
        ) as dispatch,
    ):
        response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert dispatch.call_count == 1
    init_targets = {call.args[0].pk for call in service_init.mock_calls}
    assert init_targets == {sendable.pk}


def test_send_group_to_payment_gateway_fails_when_no_plan_is_sendable(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = accepted_group
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.OPEN,
    )

    response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "No payment lists can be sent" in response.json()[0]


def test_send_group_to_payment_gateway_fails_when_plan_has_no_unsent_splits(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = accepted_group
    plan = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
        financial_service_provider=FinancialServiceProviderFactory(),
        use_payment_gateway=True,
    )
    PaymentListSplitFactory(payment_list=plan, sent_to_payment_gateway=True)

    response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "No payment lists can be sent" in response.json()[0]


def test_send_group_to_payment_gateway_skips_plan_already_being_sent(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    create_sendable_payment_list: Callable,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = accepted_group
    sendable = create_sendable_payment_list(cycle, group)
    in_progress = create_sendable_payment_list(cycle, group)
    in_progress.background_action_status = PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY
    in_progress.save(update_fields=("background_action_status",))

    with (
        mock.patch(
            "hope.apps.payment.services.payment_list_services.PaymentListService.__init__",
            return_value=None,
        ) as service_init,
        mock.patch(
            "hope.apps.payment.services.payment_list_services.PaymentListService.execute_update_status_action"
        ) as dispatch,
    ):
        response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert dispatch.call_count == 1
    init_targets = {call.args[0].pk for call in service_init.mock_calls}
    assert init_targets == {sendable.pk}


def test_send_group_to_payment_gateway_locks_the_group_object(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    create_sendable_payment_list: Callable,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )
    group = accepted_group
    create_sendable_payment_list(cycle, group)

    with mock.patch("hope.apps.payment.services.payment_list_services.PaymentListService.execute_update_status_action"):
        with CaptureQueriesContext(connection) as ctx:
            response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert any("payment_paymentplangroup" in q["sql"] and "FOR UPDATE" in q["sql"] for q in ctx.captured_queries)


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], status.HTTP_200_OK),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_LIST], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_send_group_to_payment_gateway_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
    create_sendable_payment_list: Callable,
    permissions: list,
    expected_status: int,
    accepted_group: Any,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)
    group = accepted_group
    create_sendable_payment_list(cycle, group)

    with mock.patch("hope.apps.payment.services.payment_list_services.PaymentListService.execute_update_status_action"):
        response = client.post(_send_group_to_payment_gateway_url(business_area.slug, program.code, group.id))
    assert response.status_code == expected_status


def test_detail_export_file_delivery_is_none_without_export(cycle: Any, business_area: Any) -> None:
    group = cycle.payment_plans.first()
    PaymentListFactory(business_area=business_area, program_cycle=cycle, payment_plan=group)

    data = PaymentPlanDetailSerializer(group).data

    assert data["export_file_delivery"] is None
    assert data["export_file_has_password"] is False
    assert data["can_regenerate_export"] is False


def test_detail_export_file_has_password_when_zip_is_protected(cycle: Any, business_area: Any) -> None:
    group = cycle.payment_plans.first()
    group.export_file_delivery = FileTempFactory(password="zip-pw")
    group.save(update_fields=["export_file_delivery"])

    data = PaymentPlanDetailSerializer(group).data

    assert data["export_file_has_password"] is True


def test_delivery_import_xlsx_returns_400_when_no_file(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)

    response = client.post(
        _import_url(business_area.slug, program.code, group_with_accepted_plan.id), {}, format="multipart"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in response.json()


def test_delivery_import_xlsx_rejects_invalid_null_delivery_policy(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    test_file = SimpleUploadedFile("test.xlsx", b"invalid", content_type="application/vnd.ms-excel")

    response = client.post(
        _import_url(business_area.slug, program.code, group_with_accepted_plan.id),
        {"file": test_file, "null_delivery_policy": "unsupported"},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "null_delivery_policy" in response.json()


def test_delivery_import_xlsx_rejects_bad_zip_file(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    test_file = SimpleUploadedFile("test.xlsx", b"not-a-zip", content_type="application/vnd.ms-excel")

    with patch("hope.apps.payment.api.views.XlsxPaymentPlanDeliveryImportService") as mock_cls:
        mock_cls.return_value.open_workbook.side_effect = BadZipFile("not a zip")
        response = client.post(
            _import_url(business_area.slug, program.code, group_with_accepted_plan.id),
            {"file": test_file},
            format="multipart",
        )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Wrong file type or password protected" in str(response.json())


def test_delivery_import_xlsx_returns_400_on_validation_errors(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    with patch("hope.apps.payment.api.views.XlsxPaymentPlanDeliveryImportService") as mock_cls:
        instance = mock_cls.return_value
        instance.errors = [XlsxError(sheet="Sheet", coordinates="B2", message="Missing column")]
        instance.conflict_errors = []
        response = client.post(
            _import_url(business_area.slug, program.code, group_with_accepted_plan.id),
            {"file": test_file},
            format="multipart",
        )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    body = response.json()
    assert body[0]["sheet"] == "Sheet"
    assert body[0]["message"] == "Missing column"


def test_delivery_import_xlsx_succeeds(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    with (
        patch("hope.apps.payment.api.views.XlsxPaymentPlanDeliveryImportService") as mock_cls,
        patch("hope.apps.payment.api.views.import_payment_plan_delivery_from_xlsx_async_task") as mocked_task,
    ):
        mock_cls.return_value.errors = []
        response = client.post(
            _import_url(business_area.slug, program.code, group.id),
            {"file": test_file},
            format="multipart",
        )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["id"] == str(group.id)
    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
    assert group.delivery_import_file_id is not None
    mocked_task.assert_not_called()


def test_delivery_import_xlsx_when_already_importing_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
    group.save(update_fields=["background_action_status"])
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    response = client.post(
        _import_url(business_area.slug, program.code, group.id),
        {"file": test_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Another background action is already in progress." in str(response.json())


def test_delivery_import_xlsx_when_exporting_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    group.save(update_fields=["background_action_status"])
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    response = client.post(
        _import_url(business_area.slug, program.code, group.id),
        {"file": test_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Another background action is already in progress." in str(response.json())


def test_export_when_importing_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
    group.save(update_fields=["background_action_status"])

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Another background action is already in progress." in str(response.json())
    mocked_task.assert_not_called()


def test_export_when_in_error_state_is_allowed(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORT_ERROR
    group.save(update_fields=["background_action_status"])

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task:
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    mocked_task.assert_not_called()


def test_delivery_import_xlsx_on_group_not_accepted_or_finished_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_locked_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    response = client.post(
        _import_url(business_area.slug, program.code, group_with_locked_plan.id),
        {"file": test_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Import is possible only within Status ACCEPTED or FINISHED, got OPEN" in str(response.json())


def test_delivery_import_xlsx_on_closed_group_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan
    group.status = PaymentPlan.Status.CLOSED
    group.save(update_fields=["status"])
    group.payment_lists.update(status=PaymentList.Status.CLOSED)
    workbook = openpyxl.Workbook()
    workbook.active.append(["payment_id", "delivered_quantity"])
    buffer = BytesIO()
    workbook.save(buffer)
    test_file = SimpleUploadedFile(
        "test.xlsx",
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    response = client.post(
        _import_url(business_area.slug, program.code, group.id),
        {"file": test_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Import is possible only within Status ACCEPTED or FINISHED, got CLOSED" in str(response.json())
    group.refresh_from_db()
    assert group.delivery_import_file is None


def test_delivery_import_xlsx_queues_async_task_on_commit(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    with (
        patch("hope.apps.payment.api.views.XlsxPaymentPlanDeliveryImportService") as mock_cls,
        patch("hope.apps.payment.api.views.import_payment_plan_delivery_from_xlsx_async_task") as mocked_task,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        mock_cls.return_value.errors = []
        response = client.post(
            _import_url(business_area.slug, program.code, group.id),
            {"file": test_file},
            format="multipart",
        )

    assert response.status_code == status.HTTP_200_OK
    mocked_task.assert_called_once()
    called_group, called_user_id = mocked_task.call_args[0]
    assert called_group.id == group.id
    assert called_user_id == str(user.pk)
    assert mocked_task.call_args.kwargs == {"override": False, "null_delivery_policy": "reset"}


def test_delivery_import_xlsx_override_requires_additional_scoped_permission(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    response = client.post(
        _import_url(business_area.slug, program.code, group_with_accepted_plan.id),
        {"file": test_file, "override": True},
        format="multipart",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION_OVERRIDE.value in str(response.json())


def test_delivery_import_xlsx_saves_override_options(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user,
        [
            Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX,
            Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION_OVERRIDE,
        ],
        business_area,
        program=program,
    )
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    with patch("hope.apps.payment.api.views.XlsxPaymentPlanDeliveryImportService") as mock_cls:
        mock_cls.return_value.errors = []
        response = client.post(
            _import_url(business_area.slug, program.code, group_with_accepted_plan.id),
            {"file": test_file, "override": True, "null_delivery_policy": "ignore"},
            format="multipart",
        )

    assert response.status_code == status.HTTP_200_OK
    group_with_accepted_plan.refresh_from_db()
    assert group_with_accepted_plan.delivery_import_file.extras == {
        "override": True,
        "null_delivery_policy": "ignore",
    }


def test_delivery_import_xlsx_conflict_emails_uploader(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment
    payment = group.payment_lists.get().payment_items.get()
    payment.entitlement_quantity = Decimal("100.00")
    payment.delivered_quantity = Decimal("100.00")
    payment.status = Payment.STATUS_DISTRIBUTION_SUCCESS
    payment.save(update_fields=["entitlement_quantity", "delivered_quantity", "status"])
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.append(["payment_id", "delivered_quantity"])
    worksheet.append([str(payment.unicef_id), Decimal("90.00")])
    buffer = BytesIO()
    workbook.save(buffer)
    upload = SimpleUploadedFile(
        "conflict.xlsx",
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    with patch.object(User, "email_user", autospec=True) as mock_email_user:
        response = client.post(
            _import_url(business_area.slug, program.code, group.id),
            {"file": upload},
            format="multipart",
        )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    with django_assert_num_queries(1):
        payment.refresh_from_db()
    assert payment.delivered_quantity == Decimal("100.00")
    mock_email_user.assert_called_once()
    assert mock_email_user.call_args.args[0].pk == user.pk
    assert mock_email_user.call_args.kwargs["subject"] == f"Reconciliation import failed for {group.name}"
    assert "conflict.xlsx" in mock_email_user.call_args.kwargs["text_body"]
    assert (
        f"Payment {payment.unicef_id}: Delivered quantity 90.00 conflicts"
        in mock_email_user.call_args.kwargs["text_body"]
    )


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], status.HTTP_200_OK),
        ([Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_delivery_import_xlsx_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)
    test_file = SimpleUploadedFile("test.xlsx", b"abc", content_type="application/vnd.ms-excel")

    with (
        patch("hope.apps.payment.api.views.XlsxPaymentPlanDeliveryImportService") as mock_cls,
        patch("hope.apps.payment.api.views.import_payment_plan_delivery_from_xlsx_async_task"),
    ):
        mock_cls.return_value.errors = []
        response = client.post(
            _import_url(business_area.slug, program.code, group_with_accepted_plan.id),
            {"file": test_file},
            format="multipart",
        )

    assert response.status_code == expected_status


def test_delivery_import_xlsx_end_to_end_updates_payment_data(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    e2e_import_setup: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = e2e_import_setup["group"]
    payment_one = e2e_import_setup["payment_one"]
    payment_two = e2e_import_setup["payment_two"]

    workbook = openpyxl.Workbook()
    ws = workbook.active
    ws.append(["payment_id", "delivered_quantity"])
    ws.append([str(payment_one.unicef_id), Decimal("75.00")])
    ws.append([str(payment_two.unicef_id), Decimal("125.00")])
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    upload = SimpleUploadedFile(
        "import.xlsx",
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    with (
        patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True),
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        response = client.post(
            _import_url(business_area.slug, program.code, group.id),
            {"file": upload},
            format="multipart",
        )

    assert response.status_code == status.HTTP_200_OK
    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION

    job = AsyncRetryJob.objects.latest("pk")
    with (
        patch.object(User, "email_user", autospec=True) as mock_email_user,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)
        mock_email_user.assert_not_called()

    mock_email_user.assert_called_once()

    payment_one.refresh_from_db()
    payment_two.refresh_from_db()
    group.refresh_from_db()
    assert payment_one.delivered_quantity == Decimal("75.00")
    assert payment_two.delivered_quantity == Decimal("125.00")
    assert group.background_action_status is None


@pytest.mark.parametrize("queued_reconciliation", [False], indirect=True)
def test_delivery_import_task_succeeds_without_notification_recipient(
    queued_reconciliation: dict[str, Any],
    django_assert_num_queries: Any,
) -> None:
    ctx = queued_reconciliation

    with (
        patch.object(User, "email_user", autospec=True) as mock_email_user,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        async_retry_job_task.run(ctx["job"]._meta.label_lower, ctx["job"].pk, ctx["job"].version)

    mock_email_user.assert_not_called()
    with django_assert_num_queries(2):
        ctx["payment_one"].refresh_from_db()
        ctx["group"].refresh_from_db()
    assert ctx["payment_one"].delivered_quantity == Decimal("75.00")
    assert ctx["group"].background_action_status is None


@pytest.mark.parametrize("queued_reconciliation", [False], indirect=True)
def test_delivery_import_final_failure_skips_notification_without_recipient(
    queued_reconciliation: dict[str, Any],
) -> None:
    with patch.object(User, "email_user", autospec=True) as mock_email_user:
        notify_payment_plan_reconciliation_import_failure(queued_reconciliation["job"], Exception("Import has failed"))

    mock_email_user.assert_not_called()


@pytest.mark.parametrize("queued_reconciliation", [False], indirect=True)
def test_delivery_import_task_reports_background_conflict_without_notification_recipient(
    queued_reconciliation: dict[str, Any],
    django_assert_num_queries: Any,
) -> None:
    ctx = queued_reconciliation
    payment = ctx["payment_one"]
    payment.delivered_quantity = Decimal("50.00")
    payment.status = Payment.STATUS_DISTRIBUTION_PARTIAL
    payment.save(update_fields=["delivered_quantity", "status"])

    with (
        patch.object(User, "email_user", autospec=True) as mock_email_user,
        TestCase.captureOnCommitCallbacks(execute=True),
        pytest.raises(NonRetriableTaskError),
    ):
        async_retry_job_task.run(ctx["job"]._meta.label_lower, ctx["job"].pk, ctx["job"].version)

    mock_email_user.assert_not_called()
    with django_assert_num_queries(2):
        ctx["group"].refresh_from_db()
        ctx["job"].refresh_from_db()
    assert ctx["group"].background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
    assert ctx["job"].errors["xlsx_errors"][0]["message"].endswith("delivered quantity 50.00.")


@pytest.mark.parametrize("queued_reconciliation", [True], indirect=True)
def test_delivery_import_task_notifies_recipient_about_background_conflict(
    queued_reconciliation: dict[str, Any],
) -> None:
    ctx = queued_reconciliation
    payment = ctx["payment_one"]
    payment.delivered_quantity = Decimal("50.00")
    payment.status = Payment.STATUS_DISTRIBUTION_PARTIAL
    payment.save(update_fields=["delivered_quantity", "status"])

    with patch.object(User, "email_user", autospec=True) as mock_email_user:
        with TestCase.captureOnCommitCallbacks(execute=True):
            with pytest.raises(NonRetriableTaskError):
                async_retry_job_task.run(ctx["job"]._meta.label_lower, ctx["job"].pk, ctx["job"].version)
            mock_email_user.assert_not_called()

    mock_email_user.assert_called_once()


@pytest.mark.enable_activity_log
def test_delivery_import_xlsx_logs_activity_entry(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    e2e_import_setup: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = e2e_import_setup["group"]
    workbook = openpyxl.Workbook()
    ws = workbook.active
    ws.append(["payment_id", "delivered_quantity"])
    ws.append([str(e2e_import_setup["payment_one"].unicef_id), Decimal("75.00")])
    ws.append([str(e2e_import_setup["payment_two"].unicef_id), Decimal("125.00")])
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    upload = SimpleUploadedFile(
        "import.xlsx",
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    response = client.post(
        _import_url(business_area.slug, program.code, group.id),
        {"file": upload},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK
    log = LogEntry.objects.get(content_type=ContentType.objects.get_for_model(PaymentPlan), object_id=group.pk)
    assert log.action == LogEntry.UPDATE
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": None,
        "to": PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION,
    }
    assert log.changes["delivery_import_file"]["from"] is None
    assert list(log.programs.values_list("pk", flat=True)) == [program.pk]


@pytest.mark.enable_activity_log
def test_delivery_import_xlsx_task_logs_completion_entry(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    e2e_import_setup: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = e2e_import_setup["group"]
    workbook = openpyxl.Workbook()
    ws = workbook.active
    ws.append(["payment_id", "delivered_quantity"])
    ws.append([str(e2e_import_setup["payment_one"].unicef_id), Decimal("75.00")])
    ws.append([str(e2e_import_setup["payment_two"].unicef_id), Decimal("125.00")])
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    upload = SimpleUploadedFile(
        "import.xlsx",
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    with (
        patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True),
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        client.post(
            _import_url(business_area.slug, program.code, group.id),
            {"file": upload},
            format="multipart",
        )
    job = AsyncRetryJob.objects.latest("pk")
    async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)

    log = LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(PaymentPlan), object_id=group.pk
    ).latest("timestamp")
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION,
        "to": None,
    }


@pytest.mark.enable_activity_log
def test_delivery_import_xlsx_task_error_logs_activity_entry(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    e2e_import_setup: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_IMPORT_XLSX], business_area, program=program)
    group = e2e_import_setup["group"]
    workbook = openpyxl.Workbook()
    ws = workbook.active
    ws.append(["payment_id", "delivered_quantity"])
    ws.append([str(e2e_import_setup["payment_one"].unicef_id), Decimal("75.00")])
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    upload = SimpleUploadedFile(
        "import.xlsx",
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    with (
        patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True),
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        client.post(
            _import_url(business_area.slug, program.code, group.id),
            {"file": upload},
            format="multipart",
        )
    # the uploaded file disappears from storage before the worker picks the job up
    group.refresh_from_db()
    group.delivery_import_file.delete()
    job = AsyncRetryJob.objects.latest("pk")
    with pytest.raises(NonRetriableTaskError, match="no longer exists"):
        async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)

    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
    log = LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(PaymentPlan), object_id=group.pk
    ).latest("timestamp")
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION,
        "to": PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR,
    }


# --- delivery_export_xlsx with fsp_xlsx_template_id ---


def test_export_with_template_queues_task_with_template_id_on_commit(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX, Permissions.PM_DOWNLOAD_FSP_AUTH_CODE],
        business_area,
        program=program,
    )
    group = group_with_accepted_plan_and_payment
    template = FinancialServiceProviderXlsxTemplateFactory()

    with (
        patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        response = client.post(
            _export_url(business_area.slug, program.code, group.id),
            {"fsp_xlsx_template_id": str(template.pk)},
        )

    assert response.status_code == status.HTTP_200_OK
    mocked_task.assert_called_once()
    called_group, called_user_id, called_template_id = mocked_task.call_args[0]
    assert called_group.id == group.id
    assert called_user_id == str(user.pk)
    assert called_template_id == str(template.pk)


@pytest.mark.parametrize(
    ("permissions", "body", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], {}, status.HTTP_200_OK),
        (
            [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX, Permissions.PM_DOWNLOAD_FSP_AUTH_CODE],
            {"fsp_xlsx_template_id": "some-template-id"},
            status.HTTP_200_OK,
        ),
        (
            [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX],
            {"fsp_xlsx_template_id": "some-template-id"},
            status.HTTP_403_FORBIDDEN,
        ),
        (
            [Permissions.PM_DOWNLOAD_FSP_AUTH_CODE],
            {"fsp_xlsx_template_id": "some-template-id"},
            status.HTTP_403_FORBIDDEN,
        ),
        ([], {}, status.HTTP_403_FORBIDDEN),
    ],
)
def test_export_with_template_permission_checks(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    body: dict,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)
    group = group_with_accepted_plan_and_payment

    if "fsp_xlsx_template_id" in body:
        template = FinancialServiceProviderXlsxTemplateFactory()
        body = {**body, "fsp_xlsx_template_id": str(template.pk)}

    with patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task"):
        response = client.post(_export_url(business_area.slug, program.code, group.id), body)

    assert response.status_code == expected_status


# --- send_xlsx_password ---


@pytest.fixture
def group_with_export_file(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.ACCEPTED
    group.export_file_delivery = FileTempFactory()
    group.save(update_fields=["status", "export_file_delivery"])
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
    )
    return group


def test_send_xlsx_password_queues_task_on_commit(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_export_file: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_SEND_XLSX_PASSWORD], business_area, program=program)
    group = group_with_export_file

    with (
        patch("hope.apps.payment.api.views.send_payment_plan_delivery_xlsx_password_async_task") as mocked_task,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        response = client.post(_send_xlsx_password_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["id"] == str(group.id)
    mocked_task.assert_called_once()
    called_group, called_user_id = mocked_task.call_args[0]
    assert called_group.id == group.id
    assert called_user_id == str(user.pk)


def test_send_xlsx_password_task_not_called_before_commit(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_export_file: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_SEND_XLSX_PASSWORD], business_area, program=program)
    group = group_with_export_file

    with patch("hope.apps.payment.api.views.send_payment_plan_delivery_xlsx_password_async_task") as mocked_task:
        response = client.post(_send_xlsx_password_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    mocked_task.assert_not_called()


def test_send_xlsx_password_without_export_file_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_SEND_XLSX_PASSWORD], business_area, program=program)
    group = cycle.payment_plans.first()
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
    )

    with patch("hope.apps.payment.api.views.send_payment_plan_delivery_xlsx_password_async_task") as mocked_task:
        response = client.post(_send_xlsx_password_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "No exported payment list file" in str(response.json())
    mocked_task.assert_not_called()


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_SEND_XLSX_PASSWORD], status.HTTP_200_OK),
        ([Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_DOWNLOAD_FSP_AUTH_CODE], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], status.HTTP_403_FORBIDDEN),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_send_xlsx_password_permissions(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_export_file: Any,
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program=program)
    group = group_with_export_file

    with patch("hope.apps.payment.api.views.send_payment_plan_delivery_xlsx_password_async_task"):
        response = client.post(_send_xlsx_password_url(business_area.slug, program.code, group.id))

    assert response.status_code == expected_status


def test_export_again_replaces_the_group_file(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_accepted_plan_and_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_EXPORT_XLSX], business_area, program=program)
    group = group_with_accepted_plan_and_payment
    group.export_file_delivery = FileTempFactory()
    group.save(update_fields=["export_file_delivery"])

    with (
        patch("hope.apps.payment.api.views.export_payment_plan_delivery_xlsx_async_task") as mocked_task,
        TestCase.captureOnCommitCallbacks(execute=True),
    ):
        response = client.post(_export_url(business_area.slug, program.code, group.id))

    assert response.status_code == status.HTTP_200_OK
    mocked_task.assert_called_once()
    assert response.json()["background_action_status"] == PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING


def _group_action_url(ba_slug: str, program_code: str, group_id: Any, action: str) -> str:
    return reverse(
        f"api:payments:payment-plans-{action}",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


@pytest.fixture
def locked_group_with_plan(group_with_lockable_plan: Any) -> Any:
    PaymentPlanService(group_with_lockable_plan).lock()
    group_with_lockable_plan.refresh_from_db()
    return group_with_lockable_plan


@pytest.fixture
def group_in_approval_with_plan(locked_group_with_plan: Any, user: Any) -> Any:
    PaymentPlanService(locked_group_with_plan).send_for_approval(user)
    locked_group_with_plan.refresh_from_db()
    return locked_group_with_plan


@pytest.fixture
def group_in_authorization_with_plan(group_in_approval_with_plan: Any, user: Any) -> Any:
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"):
        PaymentPlanService(group_in_approval_with_plan).acceptance_process(PaymentList.Action.APPROVE.value, user)
    group_in_approval_with_plan.refresh_from_db()
    group_in_approval_with_plan.exchange_rate = Decimal("1.00000000")
    group_in_approval_with_plan.exchange_rate_last_changed_on = date.today()
    group_in_approval_with_plan.custom_exchange_rate = True
    group_in_approval_with_plan.save(
        update_fields=["exchange_rate", "exchange_rate_last_changed_on", "custom_exchange_rate"]
    )
    return group_in_approval_with_plan


@pytest.fixture
def group_in_review_with_plan(group_in_authorization_with_plan: Any, user: Any) -> Any:
    with patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"):
        PaymentPlanService(group_in_authorization_with_plan).acceptance_process(
            PaymentList.Action.AUTHORIZE.value, user
        )
    group_in_authorization_with_plan.refresh_from_db()
    return group_in_authorization_with_plan


@pytest.fixture
def view_only_user(user: Any, business_area: Any, program: Any, create_user_role_with_permissions: Any) -> Any:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)
    return user


@pytest.fixture
def approval_only_user(user: Any, business_area: Any, program: Any, create_user_role_with_permissions: Any) -> Any:
    create_user_role_with_permissions(user, [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], business_area, program=program)
    return user


@pytest.fixture
def authorization_only_user(user: Any, business_area: Any, program: Any, create_user_role_with_permissions: Any) -> Any:
    create_user_role_with_permissions(
        user, [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE], business_area, program=program
    )
    return user


@pytest.mark.parametrize(
    ("group_fixture", "action", "required_permission", "initial_status", "payload"),
    [
        ("locked_group_with_plan", "unlock", Permissions.PM_LOCK_AND_UNLOCK_FSP, PaymentPlan.Status.LOCKED, {}),
        (
            "group_in_approval_with_plan",
            "approve",
            Permissions.PM_ACCEPTANCE_PROCESS_APPROVE,
            PaymentPlan.Status.IN_APPROVAL,
            {},
        ),
        (
            "group_in_authorization_with_plan",
            "authorize",
            Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE,
            PaymentPlan.Status.IN_AUTHORIZATION,
            {},
        ),
        (
            "finished_group_with_plan",
            "ready-for-closure",
            Permissions.PM_MARK_READY_FOR_CLOSURE,
            PaymentPlan.Status.FINISHED,
            {},
        ),
        (
            "ready_group_with_plan",
            "send-back-to-finished",
            Permissions.PM_MARK_READY_FOR_CLOSURE,
            PaymentPlan.Status.READY_FOR_CLOSURE,
            {},
        ),
        (
            "group_in_approval_with_plan",
            "abort",
            Permissions.PM_ABORT,
            PaymentPlan.Status.IN_APPROVAL,
            {"abort_comment": "stop"},
        ),
        (
            "aborted_group_with_plan",
            "reactivate-abort",
            Permissions.PM_REACTIVATE_ABORT,
            PaymentPlan.Status.ABORTED,
            {},
        ),
    ],
)
def test_group_workflow_actions_without_permission_return_403(
    request: pytest.FixtureRequest,
    client: Any,
    business_area: Any,
    program: Any,
    view_only_user: Any,
    group_fixture: str,
    action: str,
    required_permission: Permissions,
    initial_status: PaymentPlan.Status,
    payload: dict[str, str],
) -> None:
    group = request.getfixturevalue(group_fixture)

    response = client.post(_group_action_url(business_area.slug, program.code, group.id, action), payload)

    group.refresh_from_db()
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["required_permissions"] == [required_permission.value]
    assert group.status == initial_status


@pytest.fixture
def group_approved_by_user_renamed_afterwards(group_in_approval_with_plan: Any, user: Any) -> Any:
    user.first_name = "Jan"
    user.last_name = "Kowalski"
    user.job_title = "Stored Title"
    user.save(update_fields=["first_name", "last_name", "job_title"])
    with (
        patch("hope.apps.account.actor_snapshot.MicrosoftGraphAPI") as mock_graph,
        patch("hope.apps.payment.services.payment_plan_services.send_payment_plan_notification_emails_async_task"),
    ):
        mock_graph.return_value.get_user_data.return_value = {"jobTitle": "Programme Officer"}
        PaymentPlanService(group_in_approval_with_plan).acceptance_process(PaymentList.Action.APPROVE.value, user)
    user.first_name = "Renamed"
    user.last_name = "Person"
    user.job_title = "New Title"
    user.save(update_fields=["first_name", "last_name", "job_title"])
    return group_in_approval_with_plan


def test_retrieve_detail_keeps_the_approval_history_recorded_at_the_time_after_a_rename(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_approved_by_user_renamed_afterwards: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, group_approved_by_user_renamed_afterwards.id))

    assert response.status_code == status.HTTP_200_OK
    approval_process = response.json()["approval_process"][0]
    assert approval_process["sent_for_authorization_by"] == "Jan Kowalski (Programme Officer)"
    assert approval_process["actions"]["approval"][0]["info"] == "Approved by Jan Kowalski (Programme Officer)"


def test_send_group_for_approval_with_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    locked_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_SEND_FOR_APPROVAL], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, locked_group_with_plan.id, "send-for-approval")
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.IN_APPROVAL
    assert len(response.json()["approval_process"]) == 1


def test_send_group_for_approval_without_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    locked_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_LOCK_AND_UNLOCK_FSP], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, locked_group_with_plan.id, "send-for-approval")
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_approve_group_with_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "approve"),
        {"comment": "looks right"},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.IN_AUTHORIZATION
    assert response.json()["approval_process"][0]["actions"]["approval"][0]["comment"] == "looks right"


def test_authorize_group_with_permission_returns_200(
    client: Any,
    business_area: Any,
    program: Any,
    group_in_authorization_with_plan: Any,
    authorization_only_user: Any,
) -> None:
    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_authorization_with_plan.id, "authorize"),
        {"comment": "authorized"},
    )

    group_in_authorization_with_plan.refresh_from_db()
    payment_list = group_in_authorization_with_plan.payment_lists.get()
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.IN_REVIEW
    assert group_in_authorization_with_plan.status == PaymentPlan.Status.IN_REVIEW
    assert payment_list.status == PaymentList.Status.IN_REVIEW


def test_approve_group_with_2000_character_comment_keeps_the_comment(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "approve"),
        {"comment": "line one\n" + "a" * 1991},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["approval_process"][0]["actions"]["approval"][0]["comment"] == "line one\n" + "a" * 1991


def test_approve_group_with_too_long_comment_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "approve"),
        {"comment": "a" * 2001},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "comment" in response.json()
    group_in_approval_with_plan.refresh_from_db()
    assert group_in_approval_with_plan.status == PaymentPlan.Status.IN_APPROVAL


def test_approve_group_with_empty_comment_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "approve"),
        {"comment": ""},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.IN_AUTHORIZATION


def test_reject_group_in_approval_with_approve_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "reject")
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.LOCKED


def test_reject_group_in_approval_with_only_authorize_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE], business_area, program=program
    )

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "reject")
    )

    group_in_approval_with_plan.refresh_from_db()
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["required_permissions"] == [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE.value]
    assert group_in_approval_with_plan.status == PaymentPlan.Status.IN_APPROVAL


def test_reject_group_in_authorization_with_only_approve_permission_returns_403(
    client: Any,
    business_area: Any,
    program: Any,
    group_in_authorization_with_plan: Any,
    approval_only_user: Any,
) -> None:
    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_authorization_with_plan.id, "reject")
    )

    group_in_authorization_with_plan.refresh_from_db()
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["required_permissions"] == [Permissions.PM_ACCEPTANCE_PROCESS_AUTHORIZE.value]
    assert group_in_authorization_with_plan.status == PaymentPlan.Status.IN_AUTHORIZATION


def test_reject_group_in_review_with_only_authorize_permission_returns_403(
    client: Any,
    business_area: Any,
    program: Any,
    group_in_review_with_plan: Any,
    authorization_only_user: Any,
) -> None:
    response = client.post(_group_action_url(business_area.slug, program.code, group_in_review_with_plan.id, "reject"))

    group_in_review_with_plan.refresh_from_db()
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["required_permissions"] == [Permissions.PM_ACCEPTANCE_PROCESS_FINANCIAL_REVIEW.value]
    assert group_in_review_with_plan.status == PaymentPlan.Status.IN_REVIEW


def test_mark_group_as_released_without_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ACCEPTANCE_PROCESS_APPROVE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "mark-as-released")
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_create_group_records_creator(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    cycle: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(_list_url(business_area.slug, program.code), {"name": "Mine", "cycle": str(cycle.id)})

    assert response.status_code == status.HTTP_201_CREATED
    assert PaymentPlan.objects.get(id=response.json()["id"]).created_by == user


@pytest.fixture
def finished_group_with_plan(business_area: Any, cycle: Any) -> Any:
    group = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.FINISHED)
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.FINISHED,
    )
    return group


@pytest.fixture
def ready_group_with_plan(business_area: Any, cycle: Any) -> Any:
    group = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.READY_FOR_CLOSURE)
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.READY_FOR_CLOSURE,
    )
    return group


@pytest.fixture
def aborted_group_with_plan(business_area: Any, cycle: Any) -> Any:
    group = PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.ABORTED)
    PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ABORTED,
    )
    return group


def test_mark_group_ready_for_closure_with_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    finished_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_MARK_READY_FOR_CLOSURE], business_area, program=program)
    url = _group_action_url(business_area.slug, program.code, finished_group_with_plan.id, "ready-for-closure")

    response = client.post(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.READY_FOR_CLOSURE


def test_send_group_back_to_finished_with_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    ready_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_MARK_READY_FOR_CLOSURE], business_area, program=program)
    url = _group_action_url(business_area.slug, program.code, ready_group_with_plan.id, "send-back-to-finished")

    response = client.post(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.FINISHED


def test_close_group_with_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    ready_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_CLOSE_FINISHED], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, ready_group_with_plan.id, "close"),
        {"closure_comment": "done"},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.CLOSED
    assert response.json()["closure_comment"] == "done"
    assert response.json()["closed_by"] == user.email
    assert response.json()["status_date"] is not None


def test_close_group_without_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    ready_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_MARK_READY_FOR_CLOSURE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, ready_group_with_plan.id, "close"),
        {"closure_comment": "done"},
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_abort_group_with_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ABORT], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "abort"),
        {"abort_comment": "wrong list"},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.ABORTED
    assert response.json()["abort_comment"] == "wrong list"


def test_abort_group_with_2000_character_comment_keeps_the_comment(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ABORT], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "abort"),
        {"abort_comment": "a" * 2000},
    )

    assert response.status_code == status.HTTP_200_OK
    group_in_approval_with_plan.refresh_from_db()
    assert group_in_approval_with_plan.abort_comment == "a" * 2000


def test_abort_group_with_too_long_comment_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_in_approval_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_ABORT], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_in_approval_with_plan.id, "abort"),
        {"abort_comment": "a" * 2001},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "abort_comment" in response.json()
    group_in_approval_with_plan.refresh_from_db()
    assert group_in_approval_with_plan.status == PaymentPlan.Status.IN_APPROVAL


def test_reactivate_aborted_group_with_permission_returns_200(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    aborted_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_REACTIVATE_ABORT], business_area, program=program)
    url = _group_action_url(business_area.slug, program.code, aborted_group_with_plan.id, "reactivate-abort")

    response = client.post(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["status"] == PaymentPlan.Status.ABORTED
    assert response.json()["background_action_status"] == PaymentPlan.BackgroundActionStatus.REBUILDING


@pytest.fixture
def accepted_group_with_failed_payment(cycle: Any) -> Any:
    group = PaymentPlanFactory(
        name="Main Group",
        cycle=cycle,
        status=PaymentPlan.Status.ACCEPTED,
        currency=CurrencyFactory(code="PLN", name="Polish Zloty"),
        exchange_rate=Decimal("2.00000000"),
    )
    payment_list = PaymentListFactory(
        name="Main Plan",
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.ACCEPTED,
    )
    PaymentFactory(parent=payment_list, status=Payment.STATUS_ERROR)
    return group


@pytest.fixture
def in_approval_group_with_failed_payment(accepted_group_with_failed_payment: Any) -> Any:
    group = accepted_group_with_failed_payment
    group.status = PaymentPlan.Status.IN_APPROVAL
    group.save(update_fields=["status"])
    group.payment_lists.update(status=PaymentList.Status.IN_APPROVAL)
    return group


def test_create_follow_up_rejects_in_approval_group_with_failed_payment(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    in_approval_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_PAYMENT_PLAN_CREATE, Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL],
        business_area,
        program=program,
    )
    group = in_approval_group_with_failed_payment

    detail_response = client.get(_detail_url(business_area.slug, program.code, group.id))
    create_response = client.post(
        _group_action_url(business_area.slug, program.code, group.id, "create-follow-up"),
        {"dispersion_start_date": "2099-01-01", "dispersion_end_date": "2099-12-31"},
        format="json",
    )

    assert detail_response.status_code == status.HTTP_200_OK
    assert detail_response.json()["can_create_follow_up"] is False
    assert create_response.status_code == status.HTTP_400_BAD_REQUEST
    assert not group.linked_payment_plans.exists()


def test_create_follow_up_on_group_with_permission_returns_linked_group(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, accepted_group_with_failed_payment.id, "create-follow-up"),
        {"dispersion_start_date": "2099-01-01", "dispersion_end_date": "2099-12-31"},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    data = response.json()
    assert data["name"] == "Main Group Follow Up 1"
    assert data["plan_type"] == PaymentList.PlanType.FOLLOW_UP
    assert data["status"] == PaymentPlan.Status.OPEN
    assert data["source_payment_plan"]["id"] == str(accepted_group_with_failed_payment.id)
    assert data["currency"] == "PLN"
    assert data["dispersion_start_date"] == "2099-01-01"
    assert data["dispersion_end_date"] == "2099-12-31"
    assert data["payment_lists_count"] == 1


@pytest.fixture
def accepted_payment_gateway_group_with_failed_payment(accepted_group_with_failed_payment: Any) -> Any:
    accepted_group_with_failed_payment.use_payment_gateway = True
    accepted_group_with_failed_payment.save(update_fields=["use_payment_gateway"])
    return accepted_group_with_failed_payment


def test_create_follow_up_on_payment_gateway_group_keeps_use_payment_gateway(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_payment_gateway_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_CREATE], business_area, program=program)

    response = client.post(
        _group_action_url(
            business_area.slug, program.code, accepted_payment_gateway_group_with_failed_payment.id, "create-follow-up"
        ),
        {"dispersion_start_date": "2099-01-01", "dispersion_end_date": "2099-12-31"},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert PaymentPlan.objects.get(pk=response.json()["id"]).use_payment_gateway is True


def test_create_follow_up_on_group_without_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, accepted_group_with_failed_payment.id, "create-follow-up"),
        {"dispersion_start_date": "2099-01-01", "dispersion_end_date": "2099-12-31"},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert not accepted_group_with_failed_payment.linked_payment_plans.exists()


@pytest.fixture
def follow_up_group_of_source(accepted_group_with_failed_payment: Any, user: Any) -> Any:
    return PaymentPlanService(accepted_group_with_failed_payment).create_linked_payment_plan(
        PaymentList.PlanType.FOLLOW_UP, user, date(2099, 1, 1), date(2099, 12, 31)
    )


def test_group_detail_lists_linked_groups_and_what_can_be_created(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    follow_up_group_of_source: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(_detail_url(business_area.slug, program.code, accepted_group_with_failed_payment.id))

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["plan_type"] == PaymentList.PlanType.REGULAR
    assert data["source_payment_plan"] is None
    assert data["linked_payment_plans"] == [
        {
            "id": str(follow_up_group_of_source.id),
            "unicef_id": follow_up_group_of_source.unicef_id,
            "name": "Main Group Follow Up 1",
            "plan_type": PaymentList.PlanType.FOLLOW_UP,
            "status": PaymentPlan.Status.OPEN,
        }
    ]
    assert data["can_create_follow_up"] is True
    assert data["can_create_top_up"] is True
    assert data["can_create_top_up_amendment"] is False


def test_split_group_with_permission_splits_every_plan(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_SPLIT], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, accepted_group_with_failed_payment.id, "split"),
        {"split_type": PaymentListSplit.SplitType.BY_COLLECTOR},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["can_split"] is True
    payment_list = accepted_group_with_failed_payment.payment_lists.get()
    assert list(payment_list.splits.values_list("split_type", flat=True)) == [PaymentListSplit.SplitType.BY_COLLECTOR]


def test_split_group_without_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, accepted_group_with_failed_payment.id, "split"),
        {"split_type": PaymentListSplit.SplitType.BY_COLLECTOR},
        format="json",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_split_group_without_split_type_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_SPLIT], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, accepted_group_with_failed_payment.id, "split"),
        {},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "split_type" in response.json()


def test_split_group_not_accepted_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_locked_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_SPLIT], business_area, program=program)

    response = client.post(
        _group_action_url(business_area.slug, program.code, group_with_locked_plan.id, "split"),
        {"split_type": PaymentListSplit.SplitType.NO_SPLIT},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()[0] == "Split is possible only within Status ACCEPTED"


def test_export_pdf_group_summary_with_permission_queues_task(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_EXPORT_PDF_SUMMARY], business_area, program=program)

    with patch("hope.apps.payment.api.views.export_pdf_payment_plan_summary_async_task") as mocked_task:
        response = client.get(
            _group_action_url(
                business_area.slug,
                program.code,
                accepted_group_with_failed_payment.id,
                "export-pdf-payment-plan-summary",
            )
        )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["export_pdf_file_summary"] is None
    mocked_task.assert_called_once_with(accepted_group_with_failed_payment, str(user.pk))


@pytest.fixture
def closed_group(cycle: Any) -> Any:
    return PaymentPlanFactory(cycle=cycle, status=PaymentPlan.Status.CLOSED)


def test_export_pdf_group_summary_on_closed_group_queues_task(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    closed_group: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_EXPORT_PDF_SUMMARY], business_area, program=program)

    with patch("hope.apps.payment.api.views.export_pdf_payment_plan_summary_async_task") as mocked_task:
        response = client.get(
            _group_action_url(business_area.slug, program.code, closed_group.id, "export-pdf-payment-plan-summary")
        )

    assert response.status_code == status.HTTP_200_OK
    mocked_task.assert_called_once_with(closed_group, str(user.pk))


def test_export_pdf_group_summary_without_permission_returns_403(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)

    response = client.get(
        _group_action_url(
            business_area.slug, program.code, accepted_group_with_failed_payment.id, "export-pdf-payment-plan-summary"
        )
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_export_pdf_group_summary_on_locked_group_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_locked_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_EXPORT_PDF_SUMMARY], business_area, program=program)

    with patch("hope.apps.payment.api.views.export_pdf_payment_plan_summary_async_task") as mocked_task:
        response = client.get(
            _group_action_url(
                business_area.slug, program.code, group_with_locked_plan.id, "export-pdf-payment-plan-summary"
            )
        )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert (
        "Export PDF is possible only within Status IN_REVIEW, ACCEPTED, FINISHED, READY_FOR_CLOSURE or CLOSED"
        in response.json()[0]
    )
    mocked_task.assert_not_called()


def test_group_detail_exposes_summary_pdf_url(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    accepted_group_with_failed_payment: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL], business_area, program=program)
    accepted_group_with_failed_payment.export_pdf_file_summary = FileTempFactory(
        file=SimpleUploadedFile("summary.pdf", b"data"), created_by=user
    )
    accepted_group_with_failed_payment.save(update_fields=["export_pdf_file_summary"])

    response = client.get(_detail_url(business_area.slug, program.code, accepted_group_with_failed_payment.id))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["export_pdf_file_summary"] == reverse(
        "download-payment-plan-summary-pdf", args=[str(accepted_group_with_failed_payment.id)]
    )


def test_send_group_to_payment_gateway_on_open_group_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    group_with_locked_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )

    response = client.post(
        _send_group_to_payment_gateway_url(business_area.slug, program.code, group_with_locked_plan.id)
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()[0] == "Send to Payment Gateway is possible only within Status ACCEPTED, got OPEN"


def test_send_group_to_payment_gateway_on_finished_group_returns_400(
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    finished_group_with_plan: Any,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.PM_PAYMENT_PLAN_SEND_TO_PAYMENT_GATEWAY], business_area, program=program
    )

    response = client.post(
        _send_group_to_payment_gateway_url(business_area.slug, program.code, finished_group_with_plan.id)
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()[0] == "Send to Payment Gateway is possible only within Status ACCEPTED, got FINISHED"


def _fsp_extra_fields_template_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-fsp-extra-fields-template",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


def _fsp_extra_fields_import_url(ba_slug: str, program_code: str, group_id: Any) -> str:
    return reverse(
        "api:payments:payment-plans-fsp-extra-fields-import-xlsx",
        kwargs={"business_area_slug": ba_slug, "program_code": program_code, "pk": group_id},
    )


@pytest.fixture
def fsp_extra_fields_permissions(
    user: Any, business_area: Any, program: Any, create_user_role_with_permissions: Any
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_VIEW_LIST, Permissions.PM_IMPORT_XLSX_WITH_RECONCILIATION],
        business_area,
        program=program,
    )


@pytest.fixture
def locked_group_with_payment(business_area: Any, cycle: Any) -> Any:
    group = cycle.payment_plans.first()
    group.status = PaymentPlan.Status.LOCKED
    group.save(update_fields=["status"])
    payment_list = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        payment_plan=group,
        status=PaymentList.Status.LOCKED_FSP,
    )
    payment = PaymentFactory(parent=payment_list, program=cycle.program, unicef_id="PAYMENT-FSP-EXTRA-FIELDS")
    payment.save(update_fields=["unicef_id"])
    return group


@pytest.fixture
def open_group_with_payment(locked_group_with_payment: Any) -> Any:
    locked_group_with_payment.status = PaymentPlan.Status.OPEN
    locked_group_with_payment.save(update_fields=["status"])
    return locked_group_with_payment


@pytest.fixture
def locked_group_after_failed_import(locked_group_with_payment: Any) -> Any:
    locked_group_with_payment.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
    locked_group_with_payment.save(update_fields=["background_action_status"])
    return locked_group_with_payment


@pytest.fixture
def locked_group_after_failed_recalculation(locked_group_with_payment: Any) -> Any:
    locked_group_with_payment.background_action_status = PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR
    locked_group_with_payment.save(update_fields=["background_action_status"])
    return locked_group_with_payment


@pytest.fixture
def locked_group_importing_fsp_extra_fields(locked_group_with_payment: Any) -> Any:
    locked_group_with_payment.background_action_status = (
        PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS
    )
    locked_group_with_payment.save(update_fields=["background_action_status"])
    return locked_group_with_payment


@pytest.fixture
def fsp_extra_fields_import_file() -> SimpleUploadedFile:
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.append(["payment_id", "fsp_reference"])
    worksheet.append(["PAYMENT-FSP-EXTRA-FIELDS", "FSP-001"])
    stream = BytesIO()
    workbook.save(stream)
    return SimpleUploadedFile("fsp_extra_fields.xlsx", stream.getvalue())


@pytest.fixture
def fsp_extra_fields_file_without_payment_id() -> SimpleUploadedFile:
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.append(["fsp_reference"])
    worksheet.append(["FSP-001"])
    stream = BytesIO()
    workbook.save(stream)
    return SimpleUploadedFile("fsp_extra_fields.xlsx", stream.getvalue())


def test_fsp_extra_fields_template_is_available_for_locked_group(
    client: Any,
    business_area: Any,
    program: Any,
    locked_group_with_payment: Any,
    fsp_extra_fields_permissions: None,
) -> None:
    response = client.get(
        _fsp_extra_fields_template_url(business_area.slug, program.code, locked_group_with_payment.id)
    )

    assert response.status_code == status.HTTP_200_OK
    assert (
        f"payment_plan_{locked_group_with_payment.unicef_id}_fsp_extra_fields.xlsx" in response["Content-Disposition"]
    )


def test_fsp_extra_fields_template_is_not_available_for_open_group(
    client: Any,
    business_area: Any,
    program: Any,
    open_group_with_payment: Any,
    fsp_extra_fields_permissions: None,
) -> None:
    response = client.get(_fsp_extra_fields_template_url(business_area.slug, program.code, open_group_with_payment.id))

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "available only for LOCKED Payment Plans" in str(response.data)


@patch("hope.apps.payment.api.views.import_payment_plan_fsp_extra_fields_from_xlsx_async_task")
@pytest.mark.enable_activity_log
def test_fsp_extra_fields_import_starts_for_locked_group(
    mock_import_task: mock.Mock,
    client: Any,
    user: Any,
    business_area: Any,
    program: Any,
    locked_group_with_payment: Any,
    fsp_extra_fields_permissions: None,
    fsp_extra_fields_import_file: SimpleUploadedFile,
    django_capture_on_commit_callbacks: Any,
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            _fsp_extra_fields_import_url(business_area.slug, program.code, locked_group_with_payment.id),
            {"file": fsp_extra_fields_import_file},
            format="multipart",
        )

    locked_group_with_payment.refresh_from_db(fields=["background_action_status"])
    file_temp = FileTemp.objects.get(object_id=locked_group_with_payment.pk)
    log = LogEntry.objects.get(
        content_type=ContentType.objects.get_for_model(PaymentPlan),
        object_id=locked_group_with_payment.pk,
    )
    assert response.status_code == status.HTTP_200_OK
    assert (
        locked_group_with_payment.background_action_status
        == PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS
    )
    assert file_temp.created_by == user
    mock_import_task.assert_called_once_with(locked_group_with_payment, str(file_temp.id), str(user.pk))
    assert log.user == user
    assert log.changes["background_action_status"] == {
        "from": None,
        "to": PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS,
    }


@patch("hope.apps.payment.api.views.import_payment_plan_fsp_extra_fields_from_xlsx_async_task")
def test_fsp_extra_fields_import_can_retry_after_error(
    mock_import_task: mock.Mock,
    client: Any,
    business_area: Any,
    program: Any,
    locked_group_after_failed_import: Any,
    fsp_extra_fields_permissions: None,
    fsp_extra_fields_import_file: SimpleUploadedFile,
) -> None:
    response = client.post(
        _fsp_extra_fields_import_url(business_area.slug, program.code, locked_group_after_failed_import.id),
        {"file": fsp_extra_fields_import_file},
        format="multipart",
    )

    locked_group_after_failed_import.refresh_from_db(fields=["background_action_status"])
    assert response.status_code == status.HTTP_200_OK
    assert (
        locked_group_after_failed_import.background_action_status
        == PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS
    )


def test_fsp_extra_fields_import_rejects_active_background_action(
    client: Any,
    business_area: Any,
    program: Any,
    locked_group_importing_fsp_extra_fields: Any,
    fsp_extra_fields_permissions: None,
    fsp_extra_fields_import_file: SimpleUploadedFile,
) -> None:
    response = client.post(
        _fsp_extra_fields_import_url(business_area.slug, program.code, locked_group_importing_fsp_extra_fields.id),
        {"file": fsp_extra_fields_import_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Another background action is already in progress." in str(response.data)
    assert FileTemp.objects.filter(object_id=locked_group_importing_fsp_extra_fields.pk).exists() is False


def test_fsp_extra_fields_import_rejects_group_after_failed_recalculation(
    client: Any,
    business_area: Any,
    program: Any,
    locked_group_after_failed_recalculation: Any,
    fsp_extra_fields_permissions: None,
    fsp_extra_fields_import_file: SimpleUploadedFile,
) -> None:
    response = client.post(
        _fsp_extra_fields_import_url(business_area.slug, program.code, locked_group_after_failed_recalculation.id),
        {"file": fsp_extra_fields_import_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "USD recalculation failed for this payment plan. Retry it before importing FSP extra fields." in str(
        response.data
    )
    locked_group_after_failed_recalculation.refresh_from_db()
    assert (
        locked_group_after_failed_recalculation.background_action_status
        == PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR
    )


def test_fsp_extra_fields_import_requires_file(
    client: Any,
    business_area: Any,
    program: Any,
    locked_group_with_payment: Any,
    fsp_extra_fields_permissions: None,
) -> None:
    response = client.post(
        _fsp_extra_fields_import_url(business_area.slug, program.code, locked_group_with_payment.id),
        {},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in response.data


def test_fsp_extra_fields_import_rejects_unreadable_xlsx(
    client: Any,
    business_area: Any,
    program: Any,
    locked_group_with_payment: Any,
    fsp_extra_fields_permissions: None,
) -> None:
    response = client.post(
        _fsp_extra_fields_import_url(business_area.slug, program.code, locked_group_with_payment.id),
        {"file": SimpleUploadedFile("fsp_extra_fields.xlsx", b"not-an-xlsx-workbook")},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Invalid XLSX file. Upload another file." in str(response.data)


def test_fsp_extra_fields_import_returns_workbook_validation_errors(
    client: Any,
    business_area: Any,
    program: Any,
    locked_group_with_payment: Any,
    fsp_extra_fields_permissions: None,
    fsp_extra_fields_file_without_payment_id: SimpleUploadedFile,
) -> None:
    response = client.post(
        _fsp_extra_fields_import_url(business_area.slug, program.code, locked_group_with_payment.id),
        {"file": fsp_extra_fields_file_without_payment_id},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.data == [
        {"sheet": "Sheet", "coordinates": None, "message": "Header payment_id is required exactly once"}
    ]
    assert FileTemp.objects.filter(object_id=locked_group_with_payment.pk).exists() is False


def test_fsp_extra_fields_import_is_not_available_for_open_group(
    client: Any,
    business_area: Any,
    program: Any,
    open_group_with_payment: Any,
    fsp_extra_fields_permissions: None,
    fsp_extra_fields_import_file: SimpleUploadedFile,
) -> None:
    response = client.post(
        _fsp_extra_fields_import_url(business_area.slug, program.code, open_group_with_payment.id),
        {"file": fsp_extra_fields_import_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "imported only for LOCKED Payment Plans" in str(response.data)

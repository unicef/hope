from typing import Any, Callable

import pytest
from rest_framework import status
from rest_framework.reverse import reverse

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CurrencyFactory,
    PaymentFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    PaymentPlanPurposeFactory,
    ProgramCycleFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.account.permissions import Permissions
from hope.models import Payment, PaymentList, PaymentPlan, Program

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area() -> Any:
    return BusinessAreaFactory(slug="afghanistan")


@pytest.fixture
def amendment_view_context(api_client: Callable, business_area: Any) -> dict[str, Any]:
    user = UserFactory()
    program = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    cycle = ProgramCycleFactory(program=program)
    currency = CurrencyFactory(code="PLN", name="Polish Zloty")
    regular_pp = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        plan_type=PaymentList.PlanType.REGULAR,
        status=PaymentList.Status.ACCEPTED,
        currency=currency,
    )
    top_up_group = PaymentPlanFactory(
        name="Standard Group Top Up 1",
        cycle=cycle,
        plan_type=PaymentList.PlanType.TOP_UP,
        source_payment_plan=regular_pp.payment_plan,
        status=PaymentPlan.Status.ACCEPTED,
        currency=currency,
    )
    top_up_pp = PaymentListFactory(
        name="Standard PP Top Up",
        business_area=business_area,
        program_cycle=cycle,
        plan_type=PaymentList.PlanType.TOP_UP,
        status=PaymentList.Status.ACCEPTED,
        source_payment_list=regular_pp,
        payment_plan=top_up_group,
    )
    purpose = PaymentPlanPurposeFactory()
    program.payment_plan_purposes.add(purpose)
    top_up_pp.payment_plan_purposes.add(purpose)
    PaymentFactory(parent=top_up_pp, status=Payment.STATUS_DISTRIBUTION_SUCCESS)
    url = reverse(
        "api:payments:payment-plans-create-top-up-amendment",
        kwargs={
            "business_area_slug": business_area.slug,
            "program_code": program.code,
            "pk": top_up_group.pk,
        },
    )
    return {
        "business_area": business_area,
        "user": user,
        "program": program,
        "top_up_pp": top_up_pp,
        "top_up_group": top_up_group,
        "client": api_client(user),
        "url": url,
    }


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_PAYMENT_PLAN_CREATE], status.HTTP_201_CREATED),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_create_top_up_amendment_view_arrange_permissions_act_post_assert_status(
    amendment_view_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    permissions: list,
    expected_status: int,
) -> None:
    create_user_role_with_permissions(
        amendment_view_context["user"],
        permissions,
        amendment_view_context["business_area"],
        amendment_view_context["program"],
    )

    response = amendment_view_context["client"].post(
        amendment_view_context["url"],
        {"dispersion_start_date": "2024-01-01", "dispersion_end_date": "2099-12-31", "fixed_amount": "25.00"},
        format="json",
    )

    assert response.status_code == expected_status


def test_create_top_up_amendment_view_arrange_eligible_top_up_group_act_post_assert_linked_group_payload(
    amendment_view_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(
        amendment_view_context["user"],
        [Permissions.PM_PAYMENT_PLAN_CREATE],
        amendment_view_context["business_area"],
        amendment_view_context["program"],
    )

    response = amendment_view_context["client"].post(
        amendment_view_context["url"],
        {"dispersion_start_date": "2024-01-01", "dispersion_end_date": "2099-12-31", "fixed_amount": "25.00"},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    data = response.json()
    assert data["plan_type"] == PaymentList.PlanType.TOP_UP_AMENDMENT
    assert data["name"] == "Standard Group Top Up 1 Top Up Amendment 1"
    assert data["source_payment_plan"]["id"] == str(amendment_view_context["top_up_group"].id)
    with django_assert_num_queries(1):
        amendment_group = PaymentPlan.objects.get(pk=data["id"])
    assert amendment_group.exchange_rate is not None
    amendment_pp = PaymentList.objects.get(payment_plan_id=data["id"])
    assert amendment_pp.name == "Standard PP Top Up Amendment"
    assert amendment_pp.source_payment_list == amendment_view_context["top_up_pp"]


def test_create_top_up_amendment_view_arrange_missing_dispersion_dates_act_post_assert_400(
    amendment_view_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        amendment_view_context["user"],
        [Permissions.PM_PAYMENT_PLAN_CREATE],
        amendment_view_context["business_area"],
        amendment_view_context["program"],
    )

    response = amendment_view_context["client"].post(amendment_view_context["url"], {}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_create_top_up_amendment_view_arrange_end_date_before_start_act_post_assert_400(
    amendment_view_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        amendment_view_context["user"],
        [Permissions.PM_PAYMENT_PLAN_CREATE],
        amendment_view_context["business_area"],
        amendment_view_context["program"],
    )

    response = amendment_view_context["client"].post(
        amendment_view_context["url"],
        {"dispersion_start_date": "2099-12-31", "dispersion_end_date": "2099-01-01"},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_create_top_up_amendment_view_arrange_end_date_in_past_act_post_assert_400(
    amendment_view_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        amendment_view_context["user"],
        [Permissions.PM_PAYMENT_PLAN_CREATE],
        amendment_view_context["business_area"],
        amendment_view_context["program"],
    )

    response = amendment_view_context["client"].post(
        amendment_view_context["url"],
        {"dispersion_start_date": "2020-01-01", "dispersion_end_date": "2020-06-01"},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST

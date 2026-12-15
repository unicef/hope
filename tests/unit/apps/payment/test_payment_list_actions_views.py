from datetime import timezone as dt_timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any, Callable
from unittest.mock import Mock, patch

from django.conf import settings
from django.contrib.admin.options import get_content_type_for_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from flags.models import FlagState
import pytest
from rest_framework import status
from rest_framework.reverse import reverse

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CurrencyFactory,
    FileTempFactory,
    FinancialServiceProviderFactory,
    FinancialServiceProviderXlsxTemplateFactory,
    FollowUpInstructionFactory,
    FundsCommitmentHeaderFactory,
    FundsCommitmentItemFactory,
    PartnerFactory,
    PaymentFactory,
    PaymentListFactory,
    ProgramFactory,
    RuleCommitFactory,
    UserFactory,
)
from hope.apps.account.permissions import Permissions
from hope.apps.payment.api.views import PaymentListViewSet
from hope.apps.payment.xlsx.xlsx_error import XlsxError
from hope.models import (
    FollowUpInstruction,
    Payment,
    PaymentList,
    PaymentPlan,
    Program,
    Rule,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area() -> Any:
    return BusinessAreaFactory(slug="afghanistan")


@pytest.fixture
def payment_list_actions_context(
    api_client: Callable,
    business_area: Any,
) -> dict[str, Any]:
    partner = PartnerFactory(name="unittest")
    user = UserFactory(partner=partner)
    program_active = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    cycle = program_active.cycles.first()
    client = api_client(user)
    CurrencyFactory(code="USD", name="United States Dollar")
    currency_pln = CurrencyFactory(code="PLN", name="Polish Zloty")
    pp = PaymentListFactory(
        unicef_id="PP-0060-23-0.000.001",
        name="DRAFT PP",
        business_area=business_area,
        program_cycle=cycle,
        status=PaymentList.Status.DRAFT,
        created_by=user,
        created_at=timezone.datetime(2022, 2, 24, tzinfo=dt_timezone.utc),
        currency=currency_pln,
    )
    pp.payment_plan.currency = currency_pln
    pp.payment_plan.save(update_fields=["currency"])
    purpose = pp.payment_plan_purposes.first()
    url_kwargs = {
        "business_area_slug": business_area.slug,
        "program_code": program_active.code,
        "pk": pp.pk,
    }
    url_kwargs_ba_program = {
        "business_area_slug": business_area.slug,
        "program_code": program_active.code,
    }
    return {
        "business_area": business_area,
        "partner": partner,
        "user": user,
        "client": client,
        "program_active": program_active,
        "cycle": cycle,
        "pp": pp,
        "purpose": purpose,
        "url_kwargs_ba_program": url_kwargs_ba_program,
        "url_list": reverse("api:payments:payment-lists-list", kwargs=url_kwargs_ba_program),
        "url_lock": reverse("api:payments:payment-lists-lock", kwargs=url_kwargs),
        "url_unlock": reverse("api:payments:payment-lists-unlock", kwargs=url_kwargs),
        "url_exclude_hh": reverse("api:payments:payment-lists-exclude-beneficiaries", kwargs=url_kwargs),
        "url_apply_steficon": reverse("api:payments:payment-lists-apply-engine-formula", kwargs=url_kwargs),
        "url_export_entitlement_xlsx": reverse("api:payments:payment-lists-entitlement-export-xlsx", kwargs=url_kwargs),
        "url_import_entitlement_xlsx": reverse("api:payments:payment-lists-entitlement-import-xlsx", kwargs=url_kwargs),
        "url_import_entitlement_flat_amount": reverse(
            "api:payments:payment-lists-entitlement-flat-amount", kwargs=url_kwargs
        ),
        "url_custom_exchange_rate": reverse(
            "api:payments:payment-plans-custom-exchange-rate",
            kwargs={**url_kwargs_ba_program, "pk": pp.payment_plan_id},
        ),
        "url_funds_commitments": reverse(
            "api:payments:payment-plans-assign-funds-commitments",
            kwargs={**url_kwargs_ba_program, "pk": pp.payment_plan_id},
        ),
    }


@pytest.fixture
def locked_payment_list_actions_context(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> dict[str, Any]:
    context = payment_list_actions_context
    create_user_role_with_permissions(
        context["user"],
        [Permissions.PM_LOCK_AND_UNLOCK_FSP],
        context["business_area"],
        context["program_active"],
    )
    context["pp"].status = PaymentList.Status.LOCKED
    context["pp"].save(update_fields=["status"])
    return context


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_CREATE], status.HTTP_201_CREATED),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_create_pp(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    data = {"target_population_id": str(payment_list_actions_context["pp"].id)}
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_list"],
        data,
        format="json",
    )

    assert response.status_code == expected_status
    if expected_status == status.HTTP_201_CREATED:
        resp_data = response.json()
        assert "id" in resp_data
        assert resp_data["currency"] == "PLN"
        assert resp_data["status"] == "OPEN"


def test_create_pp_rejects_group_without_dispersion_dates(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CREATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    PaymentPlan.objects.filter(pk=payment_list_actions_context["pp"].payment_plan_id).update(
        dispersion_start_date=None, dispersion_end_date=None
    )

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_list"],
        {"target_population_id": str(payment_list_actions_context["pp"].pk)},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Payment Plan needs Dispersion Dates before a Payment List can be opened." in response.json()


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_LOCK_AND_UNLOCK], status.HTTP_200_OK),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_pp_lock(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.OPEN
    payment_list_actions_context["pp"].save()
    PaymentFactory(parent=payment_list_actions_context["pp"])
    response = payment_list_actions_context["client"].get(payment_list_actions_context["url_lock"])

    assert response.status_code == expected_status
    if expected_status == status.HTTP_200_OK:
        assert response.json() == {"message": "Payment List locked"}


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_LOCK_AND_UNLOCK], status.HTTP_200_OK),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_pp_unlock(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()

    response = payment_list_actions_context["client"].get(payment_list_actions_context["url_unlock"])
    assert response.status_code == expected_status
    if expected_status == status.HTTP_200_OK:
        assert response.json() == {"message": "Payment List unlocked"}


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_CREATE], status.HTTP_204_NO_CONTENT),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_payment_list_delete(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    pp = PaymentListFactory(
        name="new pp for delete test",
        business_area=payment_list_actions_context["business_area"],
        program_cycle=payment_list_actions_context["cycle"],
        status=PaymentList.Status.OPEN,
        created_by=payment_list_actions_context["user"],
    )
    delete_url = reverse(
        "api:payments:payment-lists-detail",
        kwargs={
            "business_area_slug": payment_list_actions_context["business_area"].slug,
            "program_code": payment_list_actions_context["program_active"].code,
            "pk": str(pp.pk),
        },
    )
    response = payment_list_actions_context["client"].delete(delete_url)

    assert response.status_code == expected_status
    if expected_status == status.HTTP_204_NO_CONTENT:
        assert PaymentList.objects.filter(name="new pp for delete test").count() == 1
        assert PaymentList.objects.filter(name="new pp for delete test").first().status == PaymentList.Status.DRAFT


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_EXCLUDE_BENEFICIARIES_FROM_FOLLOW_UP_PP], status.HTTP_200_OK),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_exclude_beneficiaries(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()
    data = {
        "excluded_households_ids": ["HH-1", "HH-2"],
        "exclusion_reason": "Test Reason",
    }
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_exclude_hh"],
        data,
        format="json",
    )

    assert response.status_code == expected_status
    if expected_status == status.HTTP_200_OK:
        resp_data = response.json()
        assert "id" in resp_data
        assert resp_data["background_action_status"] == "EXCLUDE_BENEFICIARIES"


def test_exclude_beneficiaries_accepts_blank_exclusion_reason(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_EXCLUDE_BENEFICIARIES_FROM_FOLLOW_UP_PP],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_exclude_hh"],
        {"excluded_households_ids": ["HH-1"], "exclusion_reason": ""},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["background_action_status"] == "EXCLUDE_BENEFICIARIES"


def test_exclude_beneficiaries_validation_errors(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_EXCLUDE_BENEFICIARIES_FROM_FOLLOW_UP_PP],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )

    response_1 = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_exclude_hh"],
        {"excluded_households_ids": ["HH-1"]},
        format="json",
    )
    assert response_1.status_code == status.HTTP_400_BAD_REQUEST
    assert "Beneficiary can be excluded only for 'Open' or 'Locked' status of Payment List" in response_1.data

    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()
    response_2 = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_exclude_hh"],
        {"excluded_households_ids": ["HH-1", "HH-1"]},
        format="json",
    )
    assert response_2.status_code == status.HTTP_400_BAD_REQUEST
    assert "Duplicate IDs are not allowed." in response_2.data["excluded_households_ids"][0]

    response_3 = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_exclude_hh"],
        {},
        format="json",
    )
    assert response_3.status_code == status.HTTP_400_BAD_REQUEST
    assert "excluded_households_ids" in response_3.json()


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_apply_custom_exchange_rate(
    mock_queue: Mock,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.OPEN
    payment_list_actions_context["pp"].save(update_fields=["status"])
    payment_plan = payment_list_actions_context["pp"].payment_plan
    payment_plan.refresh_from_db(fields=["version"])

    with TestCase.captureOnCommitCallbacks(execute=True):
        response = payment_list_actions_context["client"].post(
            payment_list_actions_context["url_custom_exchange_rate"],
            {
                "custom_exchange_rate": "1.25000000",
                "version": payment_list_actions_context["pp"].payment_plan.version,
            },
            format="json",
        )

    payment_list_actions_context["pp"].payment_plan.refresh_from_db(
        fields=["custom_exchange_rate", "exchange_rate", "custom_exchange_rate_set_by", "background_action_status"]
    )
    assert response.status_code == status.HTTP_200_OK
    assert payment_list_actions_context["pp"].payment_plan.background_action_status == "RECALCULATING"
    assert payment_list_actions_context["pp"].custom_exchange_rate is True
    assert payment_list_actions_context["pp"].exchange_rate == Decimal("1.25000000")
    assert payment_list_actions_context["pp"].custom_exchange_rate_set_by == payment_list_actions_context["user"]
    mock_queue.assert_called_once()


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_group_exchange_rate_uses_group_status_even_when_child_plan_is_busy(
    mock_queue: Mock,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    context = payment_list_actions_context
    create_user_role_with_permissions(
        context["user"], [Permissions.PM_CUSTOM_EXCHANGE_RATE], context["business_area"], context["program_active"]
    )
    plan = context["pp"]
    plan.status = PaymentList.Status.ACCEPTED
    plan.background_action_status = PaymentList.BackgroundActionStatus.XLSX_EXPORTING
    plan.save(update_fields=["status", "background_action_status"])
    group = plan.payment_plan

    with TestCase.captureOnCommitCallbacks(execute=True):
        response = context["client"].post(
            context["url_custom_exchange_rate"],
            {"custom_exchange_rate": "1.25000000", "version": group.version},
            format="json",
        )

    group.refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert group.exchange_rate == Decimal("1.25000000")
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.RECALCULATING
    mock_queue.assert_called_once()


@pytest.mark.parametrize(
    "background_action_status",
    [
        PaymentList.BackgroundActionStatus.RULE_ENGINE_RUN,
        PaymentList.BackgroundActionStatus.XLSX_IMPORTING_ENTITLEMENTS,
        PaymentList.BackgroundActionStatus.IMPORTING_ENTITLEMENTS,
    ],
)
def test_group_exchange_rate_waits_for_entitlement_action(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    background_action_status: PaymentList.BackgroundActionStatus,
) -> None:
    context = payment_list_actions_context
    create_user_role_with_permissions(
        context["user"], [Permissions.PM_CUSTOM_EXCHANGE_RATE], context["business_area"], context["program_active"]
    )
    payment_list = context["pp"]
    payment_list.status = PaymentList.Status.LOCKED
    payment_list.background_action_status = background_action_status
    payment_list.save(update_fields=["status", "background_action_status"])
    group = payment_list.payment_plan
    original_rate = group.exchange_rate

    response = context["client"].post(
        context["url_custom_exchange_rate"],
        {"custom_exchange_rate": "1.25000000", "version": group.version},
        format="json",
    )

    group.refresh_from_db()
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Wait for the current entitlement action to finish before changing the rate" in response.data
    assert group.exchange_rate == original_rate
    assert group.background_action_status is None


@pytest.mark.parametrize("plan_status", [PaymentPlan.Status.LOCKED, PaymentPlan.Status.IN_REVIEW])
def test_apply_custom_exchange_rate_rejects_non_open_plan(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    plan_status: str,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    group = payment_list_actions_context["pp"].payment_plan
    group.status = plan_status
    group.save(update_fields=["status"])

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_custom_exchange_rate"],
        {
            "custom_exchange_rate": "1.25000000",
            "version": group.version,
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Exchange rate can be changed only while the payment plan is OPEN" in response.data


def test_apply_custom_exchange_rate_requires_one_rate_value(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.IN_REVIEW
    payment_list_actions_context["pp"].save(update_fields=["status"])
    payment_plan = payment_list_actions_context["pp"].payment_plan
    payment_plan.status = PaymentPlan.Status.IN_REVIEW
    payment_plan.save(update_fields=["status"])
    payment_plan.refresh_from_db(fields=["version"])

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_custom_exchange_rate"],
        {
            "version": payment_list_actions_context["pp"].payment_plan.version,
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.data["non_field_errors"] == ["Choose UNORE or provide a positive custom exchange rate."]


@pytest.mark.parametrize("field", ["custom_exchange_rate", "unore_exchange_rate"])
@pytest.mark.parametrize("rate", ["0", "-1"])
def test_apply_custom_exchange_rate_rejects_nonpositive_rate(
    field: str,
    rate: str,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    group = payment_list_actions_context["pp"].payment_plan

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_custom_exchange_rate"],
        {field: rate, "version": group.version},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert field in response.data


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_apply_unore_exchange_rate_clears_custom_flag(
    mock_queue: Mock,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.OPEN
    group = payment_list_actions_context["pp"].payment_plan
    group.custom_exchange_rate = True
    group.exchange_rate = Decimal("1.25000000")
    group.custom_exchange_rate_set_by = payment_list_actions_context["user"]
    group.save(update_fields=["custom_exchange_rate", "exchange_rate", "custom_exchange_rate_set_by"])
    payment_list_actions_context["pp"].save(update_fields=["status"])
    group.refresh_from_db(fields=["version"])

    with TestCase.captureOnCommitCallbacks(execute=True):
        response = payment_list_actions_context["client"].post(
            payment_list_actions_context["url_custom_exchange_rate"],
            {
                "unore_exchange_rate": "2.00000000",
                "version": group.version,
            },
            format="json",
        )

    payment_list_actions_context["pp"].payment_plan.refresh_from_db(
        fields=["custom_exchange_rate", "exchange_rate", "custom_exchange_rate_set_by", "background_action_status"]
    )
    assert response.status_code == status.HTTP_200_OK
    assert payment_list_actions_context["pp"].custom_exchange_rate is False
    assert payment_list_actions_context["pp"].exchange_rate == Decimal("2.00000000")
    assert payment_list_actions_context["pp"].custom_exchange_rate_set_by is None
    assert payment_list_actions_context["pp"].payment_plan.background_action_status == "RECALCULATING"
    mock_queue.assert_called_once()


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS], status.HTTP_200_OK),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_apply_engine_formula_pp(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    rule_for_pp = RuleCommitFactory(rule__type=Rule.TYPE_PAYMENT_LIST, rule__enabled=True, version=11).rule
    rule_for_pp.allowed_business_areas.add(payment_list_actions_context["business_area"])
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()
    payment_list_actions_context["pp"].refresh_from_db()
    data = {
        "engine_formula_rule_id": str(rule_for_pp.pk),
        "version": payment_list_actions_context["pp"].version,
    }
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_apply_steficon"],
        data,
        format="json",
    )

    assert response.status_code == expected_status
    if expected_status == status.HTTP_200_OK:
        resp_data = response.json()
        assert "id" in resp_data
        payment_list_actions_context["pp"].refresh_from_db(fields=["background_action_status"])
        assert payment_list_actions_context["pp"].background_action_status == "RULE_ENGINE_RUN"
        assert "RULE_ENGINE_RUN" in resp_data["background_action_status"]


def test_apply_engine_formula_pp_validation_errors(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    rule_for_pp = RuleCommitFactory(rule__type=Rule.TYPE_PAYMENT_LIST, rule__enabled=False, version=22).rule
    rule_for_pp.allowed_business_areas.add(payment_list_actions_context["business_area"])
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()

    data = {
        "engine_formula_rule_id": str(rule_for_pp.pk),
        "version": payment_list_actions_context["pp"].version,
    }
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_apply_steficon"],
        data,
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "This engine rule is not enabled or is deprecated." in response.data

    payment_list_actions_context["pp"].status = PaymentList.Status.TP_OPEN
    payment_list_actions_context["pp"].save()
    data = {
        "engine_formula_rule_id": str(rule_for_pp.pk),
        "version": payment_list_actions_context["pp"].version,
    }
    response_2 = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_apply_steficon"],
        data,
        format="json",
    )

    assert response_2.status_code == status.HTTP_400_BAD_REQUEST
    assert "Not allowed to run engine formula within status TP_OPEN." in response_2.data

    response_3 = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_apply_steficon"],
        {},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "engine_formula_rule_id" in response_3.data


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_VIEW_LIST], status.HTTP_200_OK),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_pp_entitlement_export_xlsx(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
    django_capture_on_commit_callbacks: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()

    with django_capture_on_commit_callbacks(execute=True):
        response = payment_list_actions_context["client"].get(
            payment_list_actions_context["url_export_entitlement_xlsx"]
        )
    assert response.status_code == expected_status
    if expected_status == status.HTTP_200_OK:
        payment_list_actions_context["pp"].refresh_from_db()
        assert payment_list_actions_context["pp"].has_entitlement_file is True


def test_pp_entitlement_export_xlsx_invalid_status(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_VIEW_LIST],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.OPEN
    payment_list_actions_context["pp"].save()

    response = payment_list_actions_context["client"].get(payment_list_actions_context["url_export_entitlement_xlsx"])
    assert status.HTTP_400_BAD_REQUEST
    assert "You can only export Payment List for LOCKED Payment List" in response.data


@pytest.mark.parametrize(
    ("permission", "url_key", "method", "payload"),
    [
        (
            Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS,
            "url_apply_steficon",
            "post",
            {"engine_formula_rule_id": None},
        ),
        (
            Permissions.PM_VIEW_LIST,
            "url_export_entitlement_xlsx",
            "get",
            None,
        ),
        (
            Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS,
            "url_import_entitlement_xlsx",
            "post",
            {"file": SimpleUploadedFile("test.xlsx", b"123", content_type="application/vnd.ms-excel")},
        ),
        (
            Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS,
            "url_import_entitlement_flat_amount",
            "post",
            {"flat_amount_value": "100.00"},
        ),
    ],
)
def test_entitlement_actions_are_blocked_for_follow_up_payment_lists(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    permission: Permissions,
    url_key: str,
    method: str,
    payload: dict[str, Any] | None,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [permission],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].plan_type = PaymentList.PlanType.FOLLOW_UP
    payment_list_actions_context["pp"].save(update_fields=["status", "plan_type"])

    if url_key == "url_apply_steficon":
        rule_for_pp = RuleCommitFactory(rule__type=Rule.TYPE_PAYMENT_LIST, rule__enabled=True, version=99).rule
        rule_for_pp.allowed_business_areas.add(payment_list_actions_context["business_area"])
        payload = {
            "engine_formula_rule_id": str(rule_for_pp.pk),
            "version": payment_list_actions_context["pp"].version,
        }
    elif url_key == "url_import_entitlement_flat_amount":
        payload = {
            "flat_amount_value": "100.00",
            "version": payment_list_actions_context["pp"].version,
        }

    response = getattr(payment_list_actions_context["client"], method)(
        payment_list_actions_context[url_key],
        payload,
        format="multipart" if url_key == "url_import_entitlement_xlsx" else "json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Entitlement actions are not available for Follow Up Payment Lists." in response.data


@pytest.mark.parametrize(
    ("permission", "url_key"),
    [
        (Permissions.PM_EXCLUDE_BENEFICIARIES_FROM_FOLLOW_UP_PP, "url_exclude_hh"),
        (Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS, "url_apply_steficon"),
        (Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS, "url_import_entitlement_xlsx"),
        (Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS, "url_import_entitlement_flat_amount"),
    ],
)
def test_list_changes_are_refused_once_payment_plan_is_locked(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    permission: Permissions,
    url_key: str,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [permission],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list = payment_list_actions_context["pp"]
    payment_list.status = PaymentList.Status.LOCKED
    payment_list.save(update_fields=["status"])
    PaymentPlan.objects.filter(pk=payment_list.payment_plan_id).update(status=PaymentPlan.Status.LOCKED)

    response = payment_list_actions_context["client"].post(payment_list_actions_context[url_key], {}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "This Payment List can be changed only while its Payment Plan is Open." in response.data
    payment_list.refresh_from_db()
    assert payment_list.background_action_status is None


@pytest.mark.parametrize(
    ("permission", "url_key"),
    [
        (Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS, "url_apply_steficon"),
        (Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS, "url_import_entitlement_xlsx"),
        (Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS, "url_import_entitlement_flat_amount"),
    ],
)
@pytest.mark.parametrize(
    ("background_action_status", "expected_error"),
    [
        (
            PaymentPlan.BackgroundActionStatus.RECALCULATING,
            "Wait for the Payment Plan exchange rate recalculation to finish.",
        ),
        (
            PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR,
            (
                "USD recalculation failed for this Payment Plan. Reapply the exchange rate or ask an administrator "
                "to retry recalculation before changing Payment Lists."
            ),
        ),
    ],
)
def test_entitlement_actions_reject_unsettled_group_exchange_rate_recalculation(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    permission: Permissions,
    url_key: str,
    background_action_status: PaymentPlan.BackgroundActionStatus,
    expected_error: str,
) -> None:
    context = payment_list_actions_context
    create_user_role_with_permissions(
        context["user"], [permission], context["business_area"], context["program_active"]
    )
    payment_list = context["pp"]
    payment_list.status = PaymentList.Status.LOCKED
    payment_list.save(update_fields=["status"])
    PaymentPlan.objects.filter(pk=payment_list.payment_plan_id).update(
        background_action_status=background_action_status
    )

    response = context["client"].post(context[url_key], {}, format="json")

    payment_list.refresh_from_db()
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert expected_error in response.data
    assert payment_list.background_action_status is None


@patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
def test_pp_entitlement_import_xlsx(
    mock_exchange_rate: Any,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()
    payment_1 = PaymentFactory(
        parent=payment_list_actions_context["pp"],
        status=Payment.STATUS_PENDING,
    )
    payment_2 = PaymentFactory(
        unicef_id="RCPT-0060-24-0.000.022",
        parent=payment_list_actions_context["pp"],
        status=Payment.STATUS_PENDING,
    )
    payment_1.unicef_id = "RCPT-0060-24-0.000.011"
    payment_1.save()
    payment_2.unicef_id = "RCPT-0060-24-0.000.022"
    payment_2.save()

    file = BytesIO(Path(f"{settings.TESTS_ROOT}/apps/payment/test_file/pp_entitlement_valid.xlsx").read_bytes())
    file.name = "pp_entitlement_valid.xlsx"
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_xlsx"],
        {"file": file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_200_OK
    pp = response.json()
    assert pp["background_action_status"] == "XLSX_IMPORTING_ENTITLEMENTS"
    assert pp["imported_file_name"].startswith("pp_entitlement_valid") is True


def test_pp_entitlement_flat_value_invalid_status(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.OPEN
    payment_list_actions_context["pp"].save()

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_flat_amount"],
        {"flat_amount_value": "111"},
        format="json",
    )
    assert status.HTTP_400_BAD_REQUEST
    assert "User can only set entitlements for LOCKED Payment List" in response.data

    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context[
        "pp"
    ].background_action_status = PaymentList.BackgroundActionStatus.IMPORTING_ENTITLEMENTS
    payment_list_actions_context["pp"].save()

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_flat_amount"],
        {"flat_amount_value": "222"},
        format="json",
    )
    assert status.HTTP_400_BAD_REQUEST
    assert "Import in progress" in response.data


@patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
def test_pp_entitlement_import_flat_value(
    mock_exchange_rate: Any,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].background_action_status = None
    payment_list_actions_context["pp"].save()
    PaymentFactory(
        parent=payment_list_actions_context["pp"],
        status=Payment.STATUS_PENDING,
    )
    # check serializer validation
    response400 = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_flat_amount"],
        {"version": payment_list_actions_context["pp"].version},
        format="json",
    )
    assert response400.status_code == status.HTTP_400_BAD_REQUEST
    assert "flat_amount_value" in response400.data

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_flat_amount"],
        {"flat_amount_value": "25.11", "version": payment_list_actions_context["pp"].version},
        format="json",
    )
    assert response.status_code == status.HTTP_200_OK
    pp = response.json()
    assert pp["background_action_status"] == "IMPORTING_ENTITLEMENTS"
    assert pp["flat_amount_value"] == "25.11"


def test_pp_entitlement_import_xlsx_status_invalid(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    payment_list_actions_context["pp"].status = PaymentList.Status.OPEN
    payment_list_actions_context["pp"].save()
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    test_file = SimpleUploadedFile("test.xlsx", b"123", content_type="application/vnd.ms-excel")
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_xlsx"],
        {"file": test_file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "User can only import for LOCKED Payment List" in response.data[0]


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_ASSIGN_FUNDS_COMMITMENTS], status.HTTP_200_OK),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_assign_funds_commitments(
    payment_list_actions_context: dict[str, Any],
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        permissions,
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.IN_REVIEW
    payment_list_actions_context["pp"].save()
    group = payment_list_actions_context["pp"].payment_plan
    group.status = group.Status.IN_REVIEW
    group.save(update_fields=["status"])

    first_header = FundsCommitmentHeaderFactory()
    second_header = FundsCommitmentHeaderFactory()
    FundsCommitmentItemFactory(
        funds_commitment_header=first_header,
        office=payment_list_actions_context["business_area"],
        rec_serial_number=999,
    )
    FundsCommitmentItemFactory(
        funds_commitment_header=second_header,
        office=payment_list_actions_context["business_area"],
        rec_serial_number=1000,
    )

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_funds_commitments"],
        {
            "funds_commitment_numbers": [
                first_header.funds_commitment_number,
                second_header.funds_commitment_number,
            ]
        },
        format="json",
    )
    assert response.status_code == expected_status

    if expected_status == status.HTTP_200_OK:
        assert "id" in response.json()
        assert set(group.funds_commitment_headers.all()) == {
            first_header,
            second_header,
        }


@pytest.fixture
def group_with_existing_fc_assignment(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> dict[str, Any]:
    context = payment_list_actions_context
    create_user_role_with_permissions(
        context["user"],
        [Permissions.PM_ASSIGN_FUNDS_COMMITMENTS],
        context["business_area"],
        context["program_active"],
    )
    context["pp"].status = PaymentList.Status.IN_REVIEW
    context["pp"].save(update_fields=["status"])
    group = context["pp"].payment_plan
    group.status = group.Status.IN_REVIEW
    group.save(update_fields=["status"])
    original_header = FundsCommitmentHeaderFactory()
    replacement_header = FundsCommitmentHeaderFactory()
    FundsCommitmentItemFactory(funds_commitment_header=original_header, office=context["business_area"])
    FundsCommitmentItemFactory(funds_commitment_header=replacement_header, office=context["business_area"])
    group.funds_commitment_headers.add(original_header)
    return {**context, "group": group, "replacement_header": replacement_header}


def test_assign_funds_commitments_replaces_group_selection(
    group_with_existing_fc_assignment: dict[str, Any],
    django_assert_num_queries,
) -> None:
    context = group_with_existing_fc_assignment
    replacement_header = context["replacement_header"]

    response = context["client"].post(
        context["url_funds_commitments"],
        {"funds_commitment_numbers": [replacement_header.funds_commitment_number]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    with django_assert_num_queries(1):
        assigned_numbers = list(
            context["group"].funds_commitment_headers.values_list("funds_commitment_number", flat=True)
        )
    assert assigned_numbers == [replacement_header.funds_commitment_number]


def test_assign_funds_commitments_validation_errors(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_ASSIGN_FUNDS_COMMITMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_funds_commitments"],
        {"funds_commitment_numbers": ["FC333"]},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Payment Plan must be in review" in response.json()[0]

    payment_list_actions_context["pp"].status = PaymentList.Status.IN_REVIEW
    payment_list_actions_context["pp"].save()
    group = payment_list_actions_context["pp"].payment_plan
    group.status = group.Status.IN_REVIEW
    group.save(update_fields=["status"])
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_funds_commitments"],
        {"funds_commitment_numbers": ["UNKNOWN"]},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "One or more Funds Commitment Headers were not found" in response.json()

    wrong_business_area_header = FundsCommitmentHeaderFactory()
    FundsCommitmentItemFactory(
        funds_commitment_header=wrong_business_area_header,
        office=None,
        rec_serial_number=2355,
    )
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_funds_commitments"],
        {"funds_commitment_numbers": [wrong_business_area_header.funds_commitment_number]},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert any("not available for this Business Area" in error for error in response.json())


def test_fsp_xlsx_template_list(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_EXPORT_XLSX_FOR_FSP],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )

    xlsx_1 = FinancialServiceProviderXlsxTemplateFactory(name="XLSX_1")
    xlsx_2 = FinancialServiceProviderXlsxTemplateFactory(name="XLSX_2")
    xlsx_3 = FinancialServiceProviderXlsxTemplateFactory(name="Other BA")

    financial_service_provider = FinancialServiceProviderFactory()
    financial_service_provider.allowed_business_areas.set([payment_list_actions_context["business_area"]])
    fsp_2 = FinancialServiceProviderFactory()

    financial_service_provider.xlsx_templates.set([xlsx_1, xlsx_2])
    fsp_2.xlsx_templates.set([xlsx_3])

    response = payment_list_actions_context["client"].get(
        reverse(
            "api:payments:payment-lists-fsp-xlsx-template-list",
            kwargs=payment_list_actions_context["url_kwargs_ba_program"],
        ),
        {},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert len(results) == 2
    assert results[0]["name"] == "XLSX_1"
    assert results[1]["name"] == "XLSX_2"


def test_create_pp_without_target_population_id_returns_400(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CREATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_list"],
        {},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "target_population_id is required" in response.data[0]


def test_apply_engine_formula_without_version_skips_concurrency_check(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    rule = RuleCommitFactory(rule__type=Rule.TYPE_PAYMENT_LIST, rule__enabled=True, version=12).rule
    rule.allowed_business_areas.add(payment_list_actions_context["business_area"])
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_apply_steficon"],
        {"engine_formula_rule_id": str(rule.pk)},
        format="json",
    )
    assert response.status_code == status.HTTP_200_OK


def test_apply_engine_formula_rejects_when_rule_engine_already_running(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    rule = RuleCommitFactory(rule__type=Rule.TYPE_PAYMENT_LIST, rule__enabled=True, version=13).rule
    rule.allowed_business_areas.add(payment_list_actions_context["business_area"])
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].background_action_status = PaymentList.BackgroundActionStatus.RULE_ENGINE_RUN
    payment_list_actions_context["pp"].save()

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_apply_steficon"],
        {"engine_formula_rule_id": str(rule.pk), "version": payment_list_actions_context["pp"].version},
        format="json",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Rule Engine run in progress" in response.data


def test_entitlement_import_xlsx_rejects_when_already_importing(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context[
        "pp"
    ].background_action_status = PaymentList.BackgroundActionStatus.XLSX_IMPORTING_ENTITLEMENTS
    payment_list_actions_context["pp"].save()
    test_file = SimpleUploadedFile("test.xlsx", b"123", content_type="application/vnd.ms-excel")
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_xlsx"],
        {"file": test_file},
        format="multipart",
    )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Import in progress" in response.data[0]


def test_entitlement_import_xlsx_returns_400_on_validation_errors(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].save()
    test_file = SimpleUploadedFile("test.xlsx", b"123", content_type="application/vnd.ms-excel")
    with patch("hope.apps.payment.api.views.XlsxPaymentListImportService") as mock_cls:
        instance = mock_cls.return_value
        instance.errors = [XlsxError(sheet="Sheet1", coordinates="A1", message="Bad row")]
        response = payment_list_actions_context["client"].post(
            payment_list_actions_context["url_import_entitlement_xlsx"],
            {"file": test_file},
            format="multipart",
        )
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    body = response.json()
    assert body[0]["sheet"] == "Sheet1"
    assert body[0]["message"] == "Bad row"


@patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
def test_entitlement_import_xlsx_copies_existing_imported_file(
    mock_exchange_rate: Any,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    pp = payment_list_actions_context["pp"]
    pp.status = PaymentList.Status.LOCKED
    pp.imported_file = FileTempFactory(
        object_id=pp.pk,
        content_type=get_content_type_for_model(pp),
        created_by=payment_list_actions_context["user"],
    )
    pp.save()
    payment_1 = PaymentFactory(parent=pp, status=Payment.STATUS_PENDING)
    payment_2 = PaymentFactory(parent=pp, status=Payment.STATUS_PENDING)
    payment_1.unicef_id = "RCPT-0060-24-0.000.011"
    payment_1.save()
    payment_2.unicef_id = "RCPT-0060-24-0.000.022"
    payment_2.save()

    file = BytesIO(Path(f"{settings.TESTS_ROOT}/apps/payment/test_file/pp_entitlement_valid.xlsx").read_bytes())
    file.name = "pp_entitlement_valid.xlsx"
    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_xlsx"],
        {"file": file},
        format="multipart",
    )
    assert response.status_code == status.HTTP_200_OK


def test_entitlement_flat_amount_without_version_skips_concurrency_check(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.LOCKED
    payment_list_actions_context["pp"].background_action_status = None
    payment_list_actions_context["pp"].save()
    PaymentFactory(parent=payment_list_actions_context["pp"], status=Payment.STATUS_PENDING)

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_import_entitlement_flat_amount"],
        {"flat_amount_value": "10.00"},
        format="json",
    )
    assert response.status_code == status.HTTP_200_OK


@pytest.fixture
def failed_flat_entitlement_context(
    payment_list_actions_context: dict[str, Any], create_user_role_with_permissions: Any
) -> dict[str, Any]:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list = payment_list_actions_context["pp"]
    payment_list.status = PaymentList.Status.LOCKED
    payment_list.background_action_status = PaymentList.BackgroundActionStatus.XLSX_IMPORT_ERROR
    payment_list.save(update_fields=["status", "background_action_status"])
    PaymentFactory(parent=payment_list, status=Payment.STATUS_PENDING)
    return payment_list_actions_context


def test_entitlement_flat_amount_can_retry_after_rate_failure(failed_flat_entitlement_context: dict[str, Any]) -> None:
    response = failed_flat_entitlement_context["client"].post(
        failed_flat_entitlement_context["url_import_entitlement_flat_amount"],
        {"flat_amount_value": "10.00"},
        format="json",
    )

    payment_list = failed_flat_entitlement_context["pp"]
    payment_list.refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.IMPORTING_ENTITLEMENTS


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_apply_custom_exchange_rate_rejects_version_read_before_another_apply(
    mock_queue: Mock,
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.OPEN
    payment_list_actions_context["pp"].save(update_fields=["status"])
    group = payment_list_actions_context["pp"].payment_plan
    group.exchange_rate = Decimal("1.00000000")
    group.save(update_fields=["exchange_rate"])
    group.refresh_from_db(fields=["version"])
    version_read_by_both_users = group.version
    first_response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_custom_exchange_rate"],
        {"custom_exchange_rate": "1.25000000", "version": version_read_by_both_users},
        format="json",
    )
    assert first_response.status_code == status.HTTP_200_OK
    group.refresh_from_db()
    assert group.version != version_read_by_both_users
    assert group.exchange_rate_last_changed_on == timezone.now().date()
    PaymentPlan.objects.filter(pk=group.pk).update(background_action_status=None)

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_custom_exchange_rate"],
        {"custom_exchange_rate": "2.50000000", "version": version_read_by_both_users},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Someone has modified this" in str(response.data)
    group.refresh_from_db()
    assert group.exchange_rate == Decimal("1.25000000")


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_manual_rate_can_be_set_before_first_entitlement(
    mock_queue: Mock, payment_list_actions_context: dict[str, Any], create_user_role_with_permissions: Any
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    group = payment_list_actions_context["pp"].payment_plan
    assert group.exchange_rate is None

    with TestCase.captureOnCommitCallbacks(execute=True):
        response = payment_list_actions_context["client"].post(
            payment_list_actions_context["url_custom_exchange_rate"],
            {"custom_exchange_rate": "1.25000000", "version": group.version},
            format="json",
        )

    group.refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert group.exchange_rate == Decimal("1.25000000")
    assert group.exchange_rate_last_changed_on == timezone.now().date()
    assert group.custom_exchange_rate is True
    mock_queue.assert_called_once()


@pytest.fixture
def instruction_exchange_rate_context(payment_list_actions_context: dict[str, Any]) -> dict[str, Any]:
    instruction = FollowUpInstructionFactory(
        program=payment_list_actions_context["program_active"],
        business_area=payment_list_actions_context["business_area"],
        created_by=payment_list_actions_context["user"],
        currency=payment_list_actions_context["pp"].currency,
    )
    plan = payment_list_actions_context["pp"]
    plan.follow_up_instruction = instruction
    plan.payment_plan = None
    plan.status = PaymentList.Status.OPEN
    plan.save(update_fields=["follow_up_instruction", "payment_plan", "status"])
    payment_list_actions_context["instruction"] = instruction
    payment_list_actions_context["url_custom_exchange_rate"] = reverse(
        "api:payments:follow-up-instructions-custom-exchange-rate",
        kwargs={**payment_list_actions_context["url_kwargs_ba_program"], "pk": instruction.pk},
    )
    return payment_list_actions_context


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_instruction_custom_exchange_rate_updates_instruction_and_child(
    mock_queue: Mock,
    instruction_exchange_rate_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    context = instruction_exchange_rate_context
    create_user_role_with_permissions(
        context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        context["business_area"],
        context["program_active"],
    )

    with TestCase.captureOnCommitCallbacks(execute=True):
        response = context["client"].post(
            context["url_custom_exchange_rate"],
            {"custom_exchange_rate": "1.25000000", "version": context["instruction"].version},
            format="json",
        )

    context["instruction"].refresh_from_db()
    context["pp"].refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert context["instruction"].exchange_rate == Decimal("1.25000000")
    assert context["instruction"].custom_exchange_rate_set_by == context["user"]
    assert context["instruction"].background_action_status == "RECALCULATING"
    assert context["pp"].background_action_status is None
    mock_queue.assert_called_once()


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_instruction_custom_exchange_rate_rejects_stale_version(
    mock_queue: Mock,
    instruction_exchange_rate_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    context = instruction_exchange_rate_context
    create_user_role_with_permissions(
        context["user"],
        [Permissions.PM_CUSTOM_EXCHANGE_RATE],
        context["business_area"],
        context["program_active"],
    )
    instruction = context["instruction"]
    old_version = instruction.version

    with TestCase.captureOnCommitCallbacks(execute=True):
        first_response = context["client"].post(
            context["url_custom_exchange_rate"],
            {"custom_exchange_rate": "1.25000000", "version": old_version},
            format="json",
        )
    assert first_response.status_code == status.HTTP_200_OK
    mock_queue.assert_called_once()

    instruction.refresh_from_db()
    assert instruction.version != old_version
    FollowUpInstruction.objects.filter(pk=instruction.pk).update(background_action_status=None)
    response = context["client"].post(
        context["url_custom_exchange_rate"],
        {"custom_exchange_rate": "2.50000000", "version": old_version},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Someone has modified this" in str(response.data)
    instruction.refresh_from_db()
    assert instruction.exchange_rate == Decimal("1.25000000")


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_instruction_exchange_rate_uses_instruction_status_even_when_child_plan_is_busy(
    mock_queue: Mock,
    instruction_exchange_rate_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    context = instruction_exchange_rate_context
    create_user_role_with_permissions(
        context["user"], [Permissions.PM_CUSTOM_EXCHANGE_RATE], context["business_area"], context["program_active"]
    )
    plan = context["pp"]
    plan.background_action_status = PaymentList.BackgroundActionStatus.XLSX_EXPORTING
    plan.save(update_fields=["background_action_status"])

    with TestCase.captureOnCommitCallbacks(execute=True):
        response = context["client"].post(
            context["url_custom_exchange_rate"],
            {"custom_exchange_rate": "1.25000000", "version": context["instruction"].version},
            format="json",
        )

    context["instruction"].refresh_from_db()
    assert response.status_code == status.HTTP_200_OK
    assert context["instruction"].exchange_rate == Decimal("1.25000000")
    assert context["instruction"].background_action_status == FollowUpInstruction.BackgroundActionStatus.RECALCULATING
    mock_queue.assert_called_once()


@pytest.mark.parametrize("plan_status", [PaymentList.Status.IN_REVIEW, PaymentList.Status.ACCEPTED])
def test_instruction_exchange_rate_rejects_non_open_instruction(
    instruction_exchange_rate_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    plan_status: str,
) -> None:
    context = instruction_exchange_rate_context
    create_user_role_with_permissions(
        context["user"], [Permissions.PM_CUSTOM_EXCHANGE_RATE], context["business_area"], context["program_active"]
    )
    plan = context["pp"]
    plan.status = plan_status
    plan.save(update_fields=["status"])

    response = context["client"].post(
        context["url_custom_exchange_rate"],
        {"custom_exchange_rate": "1.25000000", "version": context["instruction"].version},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "Exchange rate can be changed only while the instruction is OPEN" in response.data


def test_fsp_xlsx_template_list_without_pagination_returns_flat_response(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_EXPORT_XLSX_FOR_FSP],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    monkeypatch.setattr(PaymentListViewSet, "pagination_class", None)
    template = FinancialServiceProviderXlsxTemplateFactory(name="XLSX_FLAT")
    fsp = FinancialServiceProviderFactory()
    fsp.allowed_business_areas.set([payment_list_actions_context["business_area"]])
    fsp.xlsx_templates.set([template])

    response = payment_list_actions_context["client"].get(
        reverse(
            "api:payments:payment-lists-fsp-xlsx-template-list",
            kwargs=payment_list_actions_context["url_kwargs_ba_program"],
        ),
    )
    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert isinstance(body, list)
    assert any(item["name"] == "XLSX_FLAT" for item in body)


def test_get_object_raises_for_instruction_managed_blocked_action(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_LOCK_AND_UNLOCK],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    instruction = FollowUpInstructionFactory(
        program=payment_list_actions_context["program_active"],
        business_area=payment_list_actions_context["business_area"],
        created_by=payment_list_actions_context["user"],
    )
    pp = payment_list_actions_context["pp"]
    pp.follow_up_instruction = instruction
    pp.payment_plan = None
    pp.save(update_fields=["follow_up_instruction", "payment_plan"])

    response = payment_list_actions_context["client"].get(payment_list_actions_context["url_lock"])

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "This Payment List is managed by a Follow Up Instruction." in str(response.data)


def _enable_vision_flag(payment_list_actions_context: dict[str, Any]) -> None:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    business_area = payment_list_actions_context["business_area"]
    business_area.vision_integration_active = True
    business_area.save(update_fields=["vision_integration_active"])


@pytest.fixture
def vision_enabled_payment_list_actions(payment_list_actions_context: dict[str, Any]) -> None:
    _enable_vision_flag(payment_list_actions_context)


def test_manual_fc_assignment_is_blocked_for_vision_managed_plan(
    payment_list_actions_context: dict[str, Any],
    create_user_role_with_permissions: Any,
) -> None:
    _enable_vision_flag(payment_list_actions_context)
    create_user_role_with_permissions(
        payment_list_actions_context["user"],
        [Permissions.PM_ASSIGN_FUNDS_COMMITMENTS],
        payment_list_actions_context["business_area"],
        payment_list_actions_context["program_active"],
    )
    payment_list_actions_context["pp"].status = PaymentList.Status.IN_REVIEW
    payment_list_actions_context["pp"].save(update_fields=["status"])
    group = payment_list_actions_context["pp"].payment_plan
    group.status = group.Status.IN_REVIEW
    group.save(update_fields=["status"])

    response = payment_list_actions_context["client"].post(
        payment_list_actions_context["url_funds_commitments"],
        {"funds_commitment_numbers": ["FC1"]},
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "managed by Vision" in str(response.data)

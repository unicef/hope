from decimal import Decimal
from typing import Any, Callable, Iterator

from django.contrib.contenttypes.models import ContentType
from django.db import OperationalError, connection
import pytest
from rest_framework.reverse import reverse
from rest_framework.test import APIClient

from extras.test_utils.factories import (
    FinancialServiceProviderFactory,
    HouseholdFactory,
    PaymentFactory,
    PaymentListFactory,
    PaymentListSplitFactory,
    PaymentPlanFactory,
    UserFactory,
)
from hope.apps.account.permissions import Permissions
from hope.apps.payment.celery_tasks import periodic_sync_payment_gateway_records_async_task_action
from hope.apps.payment.services.handle_total_cash_in_households import handle_total_cash_in_specific_households
from hope.apps.payment.services.payment_gateway import PaymentGatewayService
from hope.models import FinancialServiceProvider, Household, Payment, PaymentList, PaymentPlan

pytestmark = pytest.mark.django_db

PAYMENT_GATEWAY_API = "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI"


@pytest.fixture
def household() -> Household:
    return HouseholdFactory()


@pytest.fixture
def household_with_totals(household: Household) -> Household:
    household.total_cash_received = Decimal("100.00")
    household.total_cash_received_usd = Decimal("50.00")
    household.save()
    return household


@pytest.fixture
def payment(household: Household) -> Payment:
    payment_plan = PaymentPlanFactory(
        cycle__program=household.program,
        status=PaymentPlan.Status.ACCEPTED,
        financial_service_provider=FinancialServiceProviderFactory(
            communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API
        ),
        exchange_rate=Decimal("2.0"),
    )
    payment_list = PaymentListFactory(
        status=PaymentList.Status.ACCEPTED, payment_plan=payment_plan, program_cycle=payment_plan.cycle
    )
    return PaymentFactory(
        parent=payment_list,
        parent_split=PaymentListSplitFactory(payment_list=payment_list, sent_to_payment_gateway=True),
        household=household,
        status=Payment.STATUS_SENT_TO_PG,
        entitlement_quantity=Decimal("100.00"),
    )


@pytest.fixture
def delivered_payment(payment: Payment) -> Payment:
    payment.status = Payment.STATUS_DISTRIBUTION_SUCCESS
    payment.delivered_quantity = Decimal("100.00")
    payment.delivered_quantity_usd = Decimal("50.00")
    payment.save()
    return payment


@pytest.fixture
def earlier_payment(household: Household) -> Payment:
    return PaymentFactory(
        parent=PaymentListFactory(program_cycle__program=household.program),
        household=household,
        status=Payment.STATUS_DISTRIBUTION_SUCCESS,
        delivered_quantity=Decimal("30.00"),
        delivered_quantity_usd=Decimal("15.00"),
    )


@pytest.fixture
def gateway_result() -> dict[str, Any]:
    return {"status": "TRANSFERRED_TO_BENEFICIARY", "payout_amount": 100.0, "payout_date": "2023-10-11"}


@pytest.fixture
def gateway_records(payment: Payment, gateway_result: dict[str, Any], settings: Any, mocker: Any) -> list[dict]:
    settings.PAYMENT_GATEWAY_API_KEY = "TEST"
    settings.PAYMENT_GATEWAY_API_URL = "TEST/"
    records = [
        {
            "id": 1,
            "remote_id": str(payment.pk),
            "created": "2023-10-10",
            "modified": "2023-10-11",
            "record_code": "1",
            "parent": str(payment.parent_split_id),
            "auth_code": "1",
            "fsp_code": "1",
            **gateway_result,
        }
    ]
    mocker.patch(f"{PAYMENT_GATEWAY_API}._get", return_value=(records, 200))
    mocker.patch(f"{PAYMENT_GATEWAY_API}._post", return_value=({"status": "FINALIZED"}, 200))
    return records


@pytest.fixture
def partially_paid_household(payment: Payment, gateway_records: list[dict]) -> Household:
    partial_payment = PaymentFactory(
        parent=payment.parent,
        parent_split=payment.parent_split,
        status=Payment.STATUS_SENT_TO_PG,
        entitlement_quantity=Decimal("100.00"),
    )
    gateway_records.append({**gateway_records[0], "remote_id": str(partial_payment.pk), "payout_amount": 40.0})
    return partial_payment.household


@pytest.fixture
def failing_household_update() -> Iterator[None]:
    def fail_on_household_update(execute: Callable, sql: str, *args: Any) -> Any:
        if sql.startswith('UPDATE "household_household"'):
            raise OperationalError("deadlock detected")
        return execute(sql, *args)

    with connection.execute_wrapper(fail_on_household_update):
        yield


@pytest.fixture
def cached_content_type() -> None:
    # The activity log queries it only once per process, so the number of queries would depend on the test order.
    ContentType.objects.get_for_model(Payment)


@pytest.fixture
def authenticated_client(
    household: Household, api_client: Callable, create_user_role_with_permissions: Callable
) -> APIClient:
    user = UserFactory()
    create_user_role_with_permissions(
        user,
        [Permissions.POPULATION_VIEW_HOUSEHOLDS_LIST, Permissions.POPULATION_VIEW_HOUSEHOLDS_DETAILS],
        household.business_area,
        household.program,
    )
    return api_client(user)


@pytest.fixture
def household_list_url(household: Household) -> str:
    return reverse("api:households:households-list", args=[household.business_area.slug, household.program.code])


@pytest.fixture
def household_details_url(household: Household) -> str:
    return reverse(
        "api:households:households-detail", args=[household.business_area.slug, household.program.code, household.pk]
    )


@pytest.mark.parametrize(
    "sync",
    [
        pytest.param(lambda payment: periodic_sync_payment_gateway_records_async_task_action(), id="periodic-task"),
        pytest.param(lambda payment: PaymentGatewayService().sync_payment_list(payment.parent), id="payment-list"),
        pytest.param(lambda payment: PaymentGatewayService().sync_record(payment), id="single-payment"),
    ],
)
def test_sync_adds_delivered_payment_to_household_totals(
    sync: Callable, payment: Payment, household: Household, gateway_records: list[dict]
) -> None:
    sync(payment)

    household.refresh_from_db()
    assert (household.total_cash_received, household.total_cash_received_usd) == (100, 50)


def test_sync_keeps_payments_from_other_payment_lists_in_household_totals(
    household: Household, earlier_payment: Payment, gateway_records: list[dict]
) -> None:
    periodic_sync_payment_gateway_records_async_task_action()

    household.refresh_from_db()
    assert (household.total_cash_received, household.total_cash_received_usd) == (130, 65)


@pytest.mark.parametrize("gateway_result", [{"status": "REFUND"}, {"status": "ERROR"}], ids=["refund", "error"])
def test_sync_removes_payment_that_is_no_longer_delivered_from_household_totals(
    household_with_totals: Household, delivered_payment: Payment, gateway_records: list[dict]
) -> None:
    PaymentGatewayService().sync_payment_list(delivered_payment.parent)

    household_with_totals.refresh_from_db()
    assert (household_with_totals.total_cash_received, household_with_totals.total_cash_received_usd) == (0, 0)


@pytest.mark.parametrize("gateway_result", [{"status": "PENDING"}], ids=["pending"])
def test_sync_does_not_recalculate_household_totals_for_pending_payment(
    household_with_totals: Household,
    gateway_records: list[dict],
    cached_content_type: None,
    django_assert_num_queries: Any,
) -> None:
    with django_assert_num_queries(16):
        periodic_sync_payment_gateway_records_async_task_action()

    household_with_totals.refresh_from_db()
    assert (household_with_totals.total_cash_received, household_with_totals.total_cash_received_usd) == (100, 50)


def test_sync_updates_totals_of_all_households_of_payment_list(
    household: Household,
    partially_paid_household: Household,
    cached_content_type: None,
    django_assert_num_queries: Any,
) -> None:
    with django_assert_num_queries(44):
        periodic_sync_payment_gateway_records_async_task_action()
        # Inside the block (one of the queries), so wrong totals are reported before a wrong number of queries.
        assert dict(Household.objects.values_list("pk", "total_cash_received_usd")) == {
            household.pk: 50,
            partially_paid_household.pk: 20,
        }


def test_payment_stays_pending_for_next_sync_when_household_update_fails(
    payment: Payment, gateway_records: list[dict], failing_household_update: None
) -> None:
    with pytest.raises(OperationalError):
        periodic_sync_payment_gateway_records_async_task_action()

    payment.refresh_from_db()
    assert payment.status == Payment.STATUS_SENT_TO_PG


def test_household_details_show_payment_in_total_cash_received_after_sync(
    authenticated_client: APIClient, household_details_url: str, gateway_records: list[dict]
) -> None:
    periodic_sync_payment_gateway_records_async_task_action()

    data = authenticated_client.get(household_details_url).json()
    assert data["delivered_quantities"][0]["total_delivered_quantity"] == "50.00"
    assert data["total_cash_received_usd"] == "50.00"


def test_cached_household_list_shows_new_total_after_sync(
    authenticated_client: APIClient,
    household_list_url: str,
    gateway_records: list[dict],
    django_capture_on_commit_callbacks: Any,
) -> None:
    authenticated_client.get(household_list_url)

    with django_capture_on_commit_callbacks(execute=True):
        periodic_sync_payment_gateway_records_async_task_action()

    assert authenticated_client.get(household_list_url).json()["results"][0]["total_cash_received_usd"] == "50.00"


def test_cached_household_list_shows_new_total_after_recalculation(
    authenticated_client: APIClient,
    household_list_url: str,
    delivered_payment: Payment,
    django_capture_on_commit_callbacks: Any,
) -> None:
    authenticated_client.get(household_list_url)

    with django_capture_on_commit_callbacks(execute=True):
        handle_total_cash_in_specific_households([delivered_payment.household_id])

    assert authenticated_client.get(household_list_url).json()["results"][0]["total_cash_received_usd"] == "50.00"


def test_recalculation_locks_households_without_blocking_new_payments(
    delivered_payment: Payment, django_assert_num_queries: Any
) -> None:
    with django_assert_num_queries(4) as captured:
        handle_total_cash_in_specific_households([delivered_payment.household_id])

    assert "FOR NO KEY UPDATE" in captured.captured_queries[1]["sql"]


def test_payments_are_updated_in_the_same_order_in_every_sync(
    delivered_payment: Payment,
    earlier_payment: Payment,
    django_assert_num_queries: Any,
) -> None:
    payments_by_update_fields = {
        ("status",): [earlier_payment],
        ("delivered_quantity", "status"): [delivered_payment],
    }

    with django_assert_num_queries(2) as first_sync:
        PaymentGatewayService._bulk_update_payments(payments_by_update_fields)
    with django_assert_num_queries(2) as second_sync:
        PaymentGatewayService._bulk_update_payments(dict(reversed(payments_by_update_fields.items())))

    assert [query["sql"] for query in first_sync] == [query["sql"] for query in second_sync]

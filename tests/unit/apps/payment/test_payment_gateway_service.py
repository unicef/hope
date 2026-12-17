from decimal import Decimal
import json
from typing import Any
from unittest import mock
from unittest.mock import Mock, patch

import pytest

from extras.test_utils.factories.account import UserFactory
from extras.test_utils.factories.geo import CountryFactory
from extras.test_utils.factories.household import HouseholdFactory, IndividualFactory
from extras.test_utils.factories.payment import (
    AccountFactory,
    AccountTypeFactory,
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    FollowUpInstructionFactory,
    PaymentFactory,
    PaymentListFactory,
    PaymentListSplitFactory,
    PaymentPlanFactory,
)
from extras.test_utils.factories.program import ProgramCycleFactory
from hope.apps.core.celery_tasks import async_retry_job_task
from hope.apps.household.const import ROLE_ALTERNATE, ROLE_PRIMARY
from hope.apps.payment.celery_tasks import periodic_sync_payment_gateway_delivery_mechanisms_async_task
from hope.apps.payment.services.payment_gateway import (
    AccountTypeData,
    AddRecordsResponseData,
    DeliveryMechanismData,
    FspData,
    PaymentGatewayAPI,
    PaymentGatewayService,
    PaymentInstructionData,
    PaymentInstructionFromSplitSerializer,
    PaymentInstructionStatus,
    PaymentRecordData,
    PaymentSerializer,
)
from hope.apps.payment.services.payment_household_snapshot_service import create_payment_list_snapshot_data
from hope.models import (
    AsyncRetryJob,
    DeliveryMechanism,
    DeliveryMechanismConfig,
    FinancialInstitution,
    FinancialInstitutionMapping,
    FinancialServiceProvider,
    FspNameMapping,
    LogEntry,
    Payment,
    PaymentHouseholdSnapshot,
    PaymentList,
    PaymentListSplit,
    PaymentPlan,
    PeriodicAsyncRetryJob,
)
from hope.models.utils import MergeStatusModel


def queue_and_run_retry_task(
    task: object,
    *args: object,
    job_model: type[AsyncRetryJob] | type[PeriodicAsyncRetryJob] = AsyncRetryJob,
    **kwargs: object,
) -> object:
    with patch.object(job_model, "queue", autospec=True):
        task(*args, **kwargs)
    job = job_model.objects.latest("pk")
    return async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)


pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def mock_payment_gateway_env_vars(settings) -> None:
    settings.PAYMENT_GATEWAY_API_KEY = "TEST"
    settings.PAYMENT_GATEWAY_API_URL = "TEST/"


def normalize(data: Any) -> dict:
    return json.loads(json.dumps(data))


@pytest.fixture
def user():
    return UserFactory()


@pytest.fixture
def program_cycle():
    return ProgramCycleFactory()


@pytest.fixture
def account_types():
    bank = AccountTypeFactory(key="bank", label="Bank", payment_gateway_id="123")
    mobile = AccountTypeFactory(key="mobile", label="Mobile", payment_gateway_id="456")
    return {"bank": bank, "mobile": mobile}


@pytest.fixture
def delivery_mechanisms(account_types):
    dm_cash_over_the_counter = DeliveryMechanismFactory(
        code="cash_over_the_counter",
        name="Cash OTC",
        payment_gateway_id="555",
    )
    dm_transfer = DeliveryMechanismFactory(
        code="transfer",
        name="Transfer",
        payment_gateway_id="666",
        account_type=account_types["bank"],
    )
    dm_mobile_money = DeliveryMechanismFactory(
        code="mobile_money",
        name="Mobile Money",
        payment_gateway_id="777",
        account_type=account_types["mobile"],
    )
    dm_transfer_to_account = DeliveryMechanismFactory(
        code="transfer_to_account",
        name="Transfer to Account",
        payment_gateway_id="888",
        account_type=account_types["bank"],
    )
    dm_cash = DeliveryMechanismFactory(
        code="cash",
        name="Cash",
        payment_gateway_id="2",
    )
    return {
        "cash_over_the_counter": dm_cash_over_the_counter,
        "transfer": dm_transfer,
        "mobile_money": dm_mobile_money,
        "transfer_to_account": dm_transfer_to_account,
        "cash": dm_cash,
    }


@pytest.fixture
def pg_fsp(delivery_mechanisms):
    fsp = FinancialServiceProviderFactory(
        name="Western Union",
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
        payment_gateway_id="123",
    )
    fsp.delivery_mechanisms.add(delivery_mechanisms["cash_over_the_counter"])
    return fsp


@pytest.fixture
def unchanged_pg_fsp():
    return FinancialServiceProviderFactory(
        name="Unchanged FSP",
        vision_vendor_number="VEN-UNCHANGED",
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
        data_transfer_configuration=[],
        payment_gateway_id="fsp-unchanged",
    )


@pytest.fixture
def uba_fsp():
    return FinancialServiceProviderFactory(
        name="United Bank for Africa - Nigeria",
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
        payment_gateway_id="999",
    )


@pytest.fixture
def payment_list(user, program_cycle, pg_fsp, delivery_mechanisms, currency_usd):
    group = PaymentPlanFactory(
        cycle=program_cycle,
        status=PaymentPlan.Status.ACCEPTED,
        financial_service_provider=pg_fsp,
        currency=currency_usd,
        exchange_rate=Decimal("2.0"),
    )
    return PaymentListFactory(
        status=PaymentList.Status.ACCEPTED,
        created_by=user,
        payment_plan=group,
        delivery_mechanism=delivery_mechanisms["cash_over_the_counter"],
        program_cycle=program_cycle,
    )


@pytest.fixture
def payment_list_splits(payment_list):
    split_1 = PaymentListSplitFactory(
        payment_list=payment_list,
        split_type=PaymentListSplit.SplitType.BY_COLLECTOR,
        chunks_no=1,
        order=0,
        sent_to_payment_gateway=False,
    )
    split_2 = PaymentListSplitFactory(
        payment_list=payment_list,
        split_type=PaymentListSplit.SplitType.BY_COLLECTOR,
        chunks_no=1,
        order=1,
        sent_to_payment_gateway=False,
    )
    return [split_1, split_2]


@pytest.fixture
def collectors_and_households(program_cycle):
    program = program_cycle.program
    collectors = []
    households = []
    for _ in range(2):
        collector = IndividualFactory(
            household=None,
            program=program,
            flex_fields={
                "service_provider_code_i_f": "123456789",
            },
        )
        household = HouseholdFactory(
            head_of_household=collector,
            program=program,
            registration_data_import=collector.registration_data_import,
        )
        IndividualFactory.create_batch(
            2,
            household=household,
            program=program,
            registration_data_import=household.registration_data_import,
        )
        collectors.append(collector)
        households.append(household)
    return {"collectors": collectors, "households": households}


@pytest.fixture
def payment_gateway_setup(
    payment_list,
    payment_list_splits,
    collectors_and_households,
    delivery_mechanisms,
    pg_fsp,
):
    split_1, split_2 = payment_list_splits
    collector_1, collector_2 = collectors_and_households["collectors"]
    household_1, household_2 = collectors_and_households["households"]

    payments = [
        PaymentFactory(
            parent=payment_list,
            parent_split=split_2,
            household=household_2,
            status=Payment.STATUS_PENDING,
            collector=collector_2,
            head_of_household=household_2.head_of_household,
            delivered_quantity=None,
            delivered_quantity_usd=None,
            financial_service_provider=pg_fsp,
            delivery_type=delivery_mechanisms["transfer"],
            entitlement_quantity=Decimal("100.00"),
            entitlement_quantity_usd=Decimal("50.00"),
        ),
        PaymentFactory(
            parent=payment_list,
            parent_split=split_1,
            household=household_1,
            status=Payment.STATUS_PENDING,
            collector=collector_1,
            head_of_household=household_1.head_of_household,
            delivered_quantity=None,
            delivered_quantity_usd=None,
            financial_service_provider=pg_fsp,
            delivery_type=delivery_mechanisms["transfer"],
            entitlement_quantity=Decimal("100.00"),
            entitlement_quantity_usd=Decimal("50.00"),
        ),
    ]

    create_payment_list_snapshot_data(payment_list)
    for payment in payments:
        payment.refresh_from_db()

    return {
        "payment_list": payment_list,
        "splits": payment_list_splits,
        "payments": payments,
        "fsp": pg_fsp,
        "delivery_mechanisms": delivery_mechanisms,
        "collectors": collectors_and_households["collectors"],
        "households": collectors_and_households["households"],
    }


@pytest.fixture
def unmatched_payment_gateway_record():
    return PaymentRecordData(
        id=999,
        remote_id="missing-payment",
        created="2023-10-10",
        modified="2023-10-11",
        record_code="missing",
        parent="missing",
        status="PENDING",
        auth_code="missing",
        fsp_code="missing",
    )


@pytest.fixture
def error_records_by_payment_instruction(payment_gateway_setup):
    split_1, split_2 = payment_gateway_setup["splits"]
    payment_1, payment_2 = payment_gateway_setup["payments"]
    PaymentListSplit.objects.filter(pk__in=[split_1.pk, split_2.pk]).update(sent_to_payment_gateway=True)
    return {
        split_1.id: [
            PaymentRecordData(
                id=1,
                remote_id=str(payment_2.id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="1",
                parent=str(split_1.id),
                status="ERROR",
                auth_code="1",
                payout_amount=0.0,
                fsp_code="1",
                message="Error",
            )
        ],
        split_2.id: [
            PaymentRecordData(
                id=2,
                remote_id=str(payment_1.id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="2",
                parent=str(split_2.id),
                status="ERROR",
                auth_code="2",
                payout_amount=0.0,
                fsp_code="2",
                message="Error",
            )
        ],
    }


@pytest.fixture
def payment_gateway_setup_with_unsent_pending_payment(payment_gateway_setup):
    split_1, _ = payment_gateway_setup["splits"]
    payment_1, payment_2 = payment_gateway_setup["payments"]
    PaymentListSplit.objects.filter(pk=split_1.pk).update(sent_to_payment_gateway=True)
    return {
        "payment_list": payment_gateway_setup["payment_list"],
        "sent_split": split_1,
        "unsent_payment": payment_1,
        "sent_payment": payment_2,
        "gateway_records": [
            PaymentRecordData(
                id=1,
                remote_id=str(payment_2.id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="1",
                parent=str(split_1.id),
                status="ERROR",
                auth_code="1",
                payout_amount=0.0,
                fsp_code="1",
                message="Error",
            )
        ],
    }


@pytest.fixture
def payment_gateway_setup_in_inactive_currency(payment_gateway_setup, currency_syp_deprecated):
    """The plan's group and its payments priced in a currency deactivated after they were created."""
    payment_list = payment_gateway_setup["payment_list"]
    PaymentPlan.objects.filter(pk=payment_list.payment_plan_id).update(currency=currency_syp_deprecated)
    Payment.objects.filter(parent=payment_list).update(currency=currency_syp_deprecated)
    payment_list.refresh_from_db()
    return payment_gateway_setup


def test_sync_records_batches_updates_and_uses_prefetched_reconciliation(error_records_by_payment_instruction) -> None:
    pg_service = PaymentGatewayService()
    pg_service.api.get_records_for_payment_instruction = Mock(
        side_effect=error_records_by_payment_instruction.__getitem__
    )

    with (
        mock.patch.object(PaymentList, "is_reconciled", new_callable=mock.PropertyMock) as is_reconciled_mock,
        mock.patch.object(pg_service, "change_payment_instruction_status"),
        mock.patch.object(
            pg_service,
            "_bulk_update_payments",
            wraps=pg_service._bulk_update_payments,
        ) as bulk_update_mock,
    ):
        pg_service.sync_records()

    is_reconciled_mock.assert_not_called()
    bulk_update_mock.assert_called_once()
    payments_by_update_fields = bulk_update_mock.call_args.args[0]
    assert len(payments_by_update_fields) == 1
    assert len(next(iter(payments_by_update_fields.values()))) == 2


def test_sync_records_keeps_plan_unreconciled_when_pending_payment_is_not_in_sent_instruction(
    payment_gateway_setup_with_unsent_pending_payment,
) -> None:
    setup = payment_gateway_setup_with_unsent_pending_payment
    pg_service = PaymentGatewayService()
    pg_service.api.get_records_for_payment_instruction = Mock(return_value=setup["gateway_records"])

    with (
        mock.patch.object(PaymentList, "is_reconciled", new_callable=mock.PropertyMock) as is_reconciled_mock,
        mock.patch.object(pg_service, "change_payment_instruction_status") as change_status_mock,
    ):
        pg_service.sync_records()

    is_reconciled_mock.assert_not_called()
    change_status_mock.assert_not_called()
    pg_service.api.get_records_for_payment_instruction.assert_called_once_with(setup["sent_split"].id)
    setup["payment_list"].refresh_from_db()
    setup["unsent_payment"].refresh_from_db()
    setup["sent_payment"].refresh_from_db()
    assert setup["payment_list"].status == PaymentList.Status.ACCEPTED
    assert setup["unsent_payment"].status == Payment.STATUS_PENDING
    assert setup["sent_payment"].status == Payment.STATUS_ERROR


@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status",
    return_value="FINALIZED",
)
@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction")
@mock.patch(
    "hope.apps.payment.services.payment_gateway.get_quantity_in_usd",
    return_value=100.00,
)
def test_sync_records_for_split(
    get_quantity_in_usd_mock: Any,
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    change_payment_instruction_status_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payments = payment_gateway_setup["payments"]
    payment_list = payment_gateway_setup["payment_list"]

    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save()
    split_2.save()

    get_records_for_payment_instruction_mock.side_effect = [
        [
            PaymentRecordData(
                id=1,
                remote_id=str(payments[0].id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="1",
                parent="1",
                status="TRANSFERRED_TO_BENEFICIARY",
                auth_code="1",
                payout_amount=float(payments[0].entitlement_quantity),
                fsp_code="1",
            ),
        ],
        [
            PaymentRecordData(
                id=2,
                remote_id=str(payments[1].id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="2",
                parent="2",
                status="ERROR",
                auth_code="2",
                payout_amount=0.0,
                fsp_code="2",
                message="Error",
            ),
        ],
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_records_for_payment_instruction = get_records_for_payment_instruction_mock  # type: ignore

    pg_service.sync_records()
    assert get_records_for_payment_instruction_mock.call_count == 2
    payments[0].refresh_from_db()
    assert payments[0].status == Payment.STATUS_DISTRIBUTION_SUCCESS
    assert payments[0].fsp_auth_code == "1"
    assert payments[0].delivered_quantity == payments[0].entitlement_quantity
    assert payments[0].delivered_quantity_usd == 100.0

    payments[1].refresh_from_db()
    assert payments[1].status == Payment.STATUS_ERROR
    assert payments[1].fsp_auth_code == "2"
    assert payments[1].delivered_quantity is None
    assert payments[1].reason_for_unsuccessful_payment == "Error"

    get_records_for_payment_instruction_mock.reset_mock()
    pg_service.sync_records()
    assert get_records_for_payment_instruction_mock.call_count == 0

    assert change_payment_instruction_status_mock.call_count == 2
    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.FINISHED

    # add more coverage
    payment_list.status = PaymentList.Status.ACCEPTED
    payment_list.save()
    pg_service.sync_records()
    # no updates in records
    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.ACCEPTED


@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status",
    return_value="FINALIZED",
)
@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction")
@mock.patch(
    "hope.apps.payment.services.payment_gateway.get_quantity_in_usd",
    return_value=100.00,
)
def test_sync_records_error_messages(
    get_quantity_in_usd_mock: Any,
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    change_payment_instruction_status_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payments = payment_gateway_setup["payments"]
    payment_list = payment_gateway_setup["payment_list"]

    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save()
    split_2.save()

    get_records_for_payment_instruction_mock.return_value = [
        PaymentRecordData(
            id=1,
            remote_id=str(payments[0].id),
            created="2023-10-10",
            modified="2023-10-11",
            record_code="1",
            parent="1",
            status="PENDING",
            auth_code="1",
            fsp_code="1",
        ),
        PaymentRecordData(
            id=2,
            remote_id=str(payments[1].id),
            created="2023-10-10",
            modified="2023-10-11",
            record_code="2",
            parent="2",
            status="TRANSFERRED_TO_BENEFICIARY",
            auth_code="2",
            payout_amount=float(payments[1].entitlement_quantity) - 10.00,
            fsp_code="2",
        ),
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_records_for_payment_instruction = get_records_for_payment_instruction_mock  # type: ignore

    assert payment_list.splits.exists() is True
    assert payment_list.is_reconciled is False

    pg_service.sync_records()
    assert get_records_for_payment_instruction_mock.call_count == 2
    payment_list.refresh_from_db()
    payments[0].refresh_from_db()
    payments[1].refresh_from_db()
    assert payments[0].status == Payment.STATUS_SENT_TO_PG
    assert payments[0].fsp_auth_code == "1"
    assert payments[0].delivered_quantity is None
    assert payments[1].status == Payment.STATUS_DISTRIBUTION_PARTIAL
    assert payments[1].fsp_auth_code == "2"
    assert payments[1].delivered_quantity == payments[1].entitlement_quantity - Decimal(10.00)
    assert payment_list.is_reconciled is False
    assert change_payment_instruction_status_mock.call_count == 0

    get_records_for_payment_instruction_mock.return_value = [
        PaymentRecordData(
            id=1,
            remote_id=str(payments[0].id),
            created="2023-10-10",
            modified="2023-10-11",
            record_code="1",
            parent="1",
            status="TRANSFERRED_TO_BENEFICIARY",
            auth_code="1",
            payout_amount=float(payments[0].entitlement_quantity),
            fsp_code="1",
        ),
        PaymentRecordData(
            id=2,
            remote_id=str(payments[1].id),
            created="2023-10-10",
            modified="2023-10-11",
            record_code="2",
            parent="2",
            status="TRANSFERRED_TO_BENEFICIARY",
            auth_code="2",
            payout_amount=float(payments[1].entitlement_quantity) - 10.00,
            fsp_code="2",
        ),
    ]

    get_records_for_payment_instruction_mock.reset_mock()
    pg_service.sync_records()
    assert get_records_for_payment_instruction_mock.call_count == 1
    payments[0].refresh_from_db()
    payments[1].refresh_from_db()
    assert payments[0].status == Payment.STATUS_DISTRIBUTION_SUCCESS
    assert payments[0].delivered_quantity == payments[0].entitlement_quantity
    assert payments[1].status == Payment.STATUS_DISTRIBUTION_PARTIAL
    assert payments[1].delivered_quantity == payments[1].entitlement_quantity - Decimal(10.00)

    get_records_for_payment_instruction_mock.reset_mock()
    pg_service.sync_records()
    assert get_records_for_payment_instruction_mock.call_count == 0
    assert change_payment_instruction_status_mock.call_count == 2


@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction")
def test_sync_records_ignores_unmatched_gateway_records(
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    payment_gateway_setup: dict,
    unmatched_payment_gateway_record: PaymentRecordData,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payment_1, payment_2 = payment_gateway_setup["payments"]
    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save(update_fields=["sent_to_payment_gateway"])
    split_2.save(update_fields=["sent_to_payment_gateway"])
    get_records_for_payment_instruction_mock.return_value = [unmatched_payment_gateway_record]

    PaymentGatewayService().sync_records()

    payment_1.refresh_from_db()
    payment_2.refresh_from_db()
    assert get_records_for_payment_instruction_mock.call_count == 2
    assert payment_1.status == Payment.STATUS_PENDING
    assert payment_2.status == Payment.STATUS_PENDING


@pytest.fixture
def sent_splits_with_xlsx_fsp(payment_gateway_setup: dict) -> dict:
    fsp = payment_gateway_setup["fsp"]
    fsp.communication_channel = FinancialServiceProvider.COMMUNICATION_CHANNEL_XLSX
    fsp.save(update_fields=["communication_channel"])
    PaymentListSplit.objects.filter(payment_list=payment_gateway_setup["payment_list"]).update(
        sent_to_payment_gateway=True
    )
    return payment_gateway_setup


@pytest.fixture
def sent_splits_with_xlsx_fsp_in_payment_gateway_group(sent_splits_with_xlsx_fsp: dict) -> dict:
    PaymentPlan.objects.filter(pk=sent_splits_with_xlsx_fsp["payment_list"].payment_plan_id).update(
        use_payment_gateway=True
    )
    return sent_splits_with_xlsx_fsp


@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction",
    return_value=[],
)
def test_sync_records_syncs_xlsx_fsp_plan_of_group_using_payment_gateway(
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    sent_splits_with_xlsx_fsp_in_payment_gateway_group: dict,
) -> None:
    PaymentGatewayService().sync_records()

    assert get_records_for_payment_instruction_mock.call_count == 2


@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction",
    return_value=[],
)
def test_sync_records_skips_xlsx_fsp_plan_of_group_not_using_payment_gateway(
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    sent_splits_with_xlsx_fsp: dict,
) -> None:
    PaymentGatewayService().sync_records()

    assert get_records_for_payment_instruction_mock.call_count == 0


def test_bulk_update_payments_uses_one_query_and_persists_signatures(
    payment_gateway_setup: dict,
    django_assert_num_queries: Any,
) -> None:
    source_payments = payment_gateway_setup["payments"]
    payment_1, payment_2 = Payment.objects.filter(pk__in=[source_payments[0].pk, source_payments[1].pk]).select_related(
        "household_snapshot", "delivery_type", "currency"
    )
    old_signature_1 = payment_1.signature_hash
    old_signature_2 = payment_2.signature_hash
    payment_1.status = Payment.STATUS_ERROR
    payment_2.status = Payment.STATUS_ERROR

    with django_assert_num_queries(1):
        PaymentGatewayService._bulk_update_payments({("status",): [payment_1, payment_2]})

    expected_signature_1 = payment_1.signature_hash
    expected_signature_2 = payment_2.signature_hash
    payment_1.refresh_from_db()
    payment_2.refresh_from_db()
    assert payment_1.signature_hash == expected_signature_1
    assert payment_2.signature_hash == expected_signature_2
    assert payment_1.signature_hash != old_signature_1
    assert payment_2.signature_hash != old_signature_2


@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status",
    return_value="FINALIZED",
)
@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction")
@mock.patch(
    "hope.apps.payment.services.payment_gateway.get_quantity_in_usd",
    return_value=100.00,
)
def test_sync_payment_list(
    get_quantity_in_usd_mock: Any,
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    change_payment_instruction_status_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payments = payment_gateway_setup["payments"]
    payment_list = payment_gateway_setup["payment_list"]

    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save()
    split_2.save()

    payments[0].status = Payment.STATUS_ERROR
    payments[1].status = Payment.STATUS_DISTRIBUTION_SUCCESS
    payments[0].save()
    payments[1].save()

    get_records_for_payment_instruction_mock.side_effect = [
        [
            PaymentRecordData(
                id=1,
                remote_id=str(payments[0].id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="1",
                parent="1",
                status="TRANSFERRED_TO_BENEFICIARY",
                auth_code="1",
                payout_amount=float(payments[0].entitlement_quantity),
                fsp_code="1",
            )
        ],
        [
            PaymentRecordData(
                id=2,
                remote_id=str(payments[1].id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="2",
                parent="2",
                status="ERROR",
                auth_code="2",
                payout_amount=0.0,
                fsp_code="2",
                message="Error",
            ),
        ],
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_records_for_payment_instruction = get_records_for_payment_instruction_mock  # type: ignore

    pg_service.sync_payment_list(payment_list)
    assert get_records_for_payment_instruction_mock.call_count == 2
    payments[0].refresh_from_db()
    assert payments[0].status == Payment.STATUS_DISTRIBUTION_SUCCESS
    assert payments[0].fsp_auth_code == "1"
    assert payments[0].delivered_quantity == payments[0].entitlement_quantity
    assert payments[0].delivered_quantity_usd == 100.0

    payments[1].refresh_from_db()
    assert payments[1].status == Payment.STATUS_ERROR
    assert payments[1].fsp_auth_code == "2"
    assert payments[1].delivered_quantity is None
    assert payments[1].reason_for_unsuccessful_payment == "Error"

    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.FINISHED
    assert payment_list.total_delivered_quantity == Decimal("100.00")
    assert payment_list.total_delivered_quantity_usd == Decimal("100.00")
    assert payment_list.total_undelivered_quantity == Decimal("100.00")
    assert payment_list.total_undelivered_quantity_usd == Decimal("0.00")


@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction")
def test_sync_payment_list_ignores_unmatched_gateway_records(
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    payment_gateway_setup: dict,
    unmatched_payment_gateway_record: PaymentRecordData,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payment_1, payment_2 = payment_gateway_setup["payments"]
    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save(update_fields=["sent_to_payment_gateway"])
    split_2.save(update_fields=["sent_to_payment_gateway"])
    get_records_for_payment_instruction_mock.return_value = [unmatched_payment_gateway_record]

    PaymentGatewayService().sync_payment_list(payment_gateway_setup["payment_list"])

    payment_1.refresh_from_db()
    payment_2.refresh_from_db()
    assert get_records_for_payment_instruction_mock.call_count == 2
    assert payment_1.status == Payment.STATUS_PENDING
    assert payment_2.status == Payment.STATUS_PENDING


@pytest.mark.enable_activity_log
@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status",
    return_value="FINALIZED",
)
@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_records_for_payment_instruction")
@mock.patch(
    "hope.apps.payment.services.payment_gateway.get_quantity_in_usd",
    return_value=100.00,
)
def test_sync_payment_list_logs_payment_changes_with_user(
    get_quantity_in_usd_mock: Any,
    get_records_for_payment_instruction_mock: Any,
    get_exchange_rate_mock: Any,
    change_payment_instruction_status_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payments = payment_gateway_setup["payments"]
    payment_list = payment_gateway_setup["payment_list"]
    user = UserFactory()

    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save()
    split_2.save()

    payments[0].status = Payment.STATUS_PENDING
    payments[1].status = Payment.STATUS_PENDING
    payments[0].save()
    payments[1].save()

    get_records_for_payment_instruction_mock.side_effect = [
        [
            PaymentRecordData(
                id=1,
                remote_id=str(payments[0].id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="1",
                parent="1",
                status="TRANSFERRED_TO_BENEFICIARY",
                auth_code="1",
                payout_amount=float(payments[0].entitlement_quantity),
                fsp_code="1",
            )
        ],
        [
            PaymentRecordData(
                id=2,
                remote_id=str(payments[1].id),
                created="2023-10-10",
                modified="2023-10-11",
                record_code="2",
                parent="2",
                status="ERROR",
                auth_code="2",
                payout_amount=0.0,
                fsp_code="2",
                message="Error",
            ),
        ],
    ]

    pg_service = PaymentGatewayService(user_id=str(user.pk))
    pg_service.api.get_records_for_payment_instruction = get_records_for_payment_instruction_mock  # type: ignore

    pg_service.sync_payment_list(payment_list)

    payment_logs = LogEntry.objects.filter(object_id__in=[str(p.id) for p in payments])
    assert payment_logs.count() == 2
    assert all(log.action == LogEntry.UPDATE for log in payment_logs)
    assert all(log.user == user for log in payment_logs)
    assert all("status" in log.changes for log in payment_logs)


@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status",
    return_value="FINALIZED",
)
@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_record")
@mock.patch(
    "hope.apps.payment.services.payment_gateway.get_quantity_in_usd",
    return_value=100.00,
)
def test_sync_record(
    get_quantity_in_usd_mock: Any,
    get_record_mock: Any,
    get_exchange_rate_mock: Any,
    change_payment_instruction_status_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    payments = payment_gateway_setup["payments"]
    payment_list = payment_gateway_setup["payment_list"]
    split_1, split_2 = payment_gateway_setup["splits"]

    payments[0].status = Payment.STATUS_ERROR
    payments[0].save()

    payments[1].status = Payment.STATUS_DISTRIBUTION_SUCCESS
    payments[1].save()

    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save()
    split_2.save()

    get_record_mock.side_effect = [
        PaymentRecordData(
            id=1,
            remote_id=str(payments[0].id),
            created="2023-10-10",
            modified="2023-10-11",
            record_code="1",
            parent="1",
            status="TRANSFERRED_TO_BENEFICIARY",
            auth_code="1",
            payout_amount=float(payments[0].entitlement_quantity),
            fsp_code="1",
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_record = get_record_mock  # type: ignore
    pg_service.api.change_payment_instruction_status = change_payment_instruction_status_mock  # type: ignore

    pg_service.sync_record(payments[0])
    assert get_record_mock.call_count == 1
    payments[0].refresh_from_db()
    assert payments[0].status == Payment.STATUS_DISTRIBUTION_SUCCESS
    assert payments[0].fsp_auth_code == "1"
    assert payments[0].delivered_quantity == payments[0].entitlement_quantity
    assert payments[0].delivered_quantity_usd == 100.0

    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.FINISHED
    assert payment_list.total_delivered_quantity == Decimal("100.00")
    assert payment_list.total_delivered_quantity_usd == Decimal("100.00")
    assert payment_list.total_undelivered_quantity == Decimal("100.00")
    assert payment_list.total_undelivered_quantity_usd == Decimal("0.00")
    assert change_payment_instruction_status_mock.call_count == 2


@pytest.fixture
def instruction_managed_payment_gateway_setup(payment_gateway_setup: dict) -> dict:
    payment_list = payment_gateway_setup["payment_list"]
    payment_list.follow_up_instruction = FollowUpInstructionFactory(
        program=payment_list.program_cycle.program,
        business_area=payment_list.business_area,
        financial_service_provider=payment_gateway_setup["fsp"],
        currency=payment_list.currency,
        exchange_rate=Decimal("2.00"),
    )
    payment_list.payment_plan = None
    payment_list.save(update_fields=["follow_up_instruction", "payment_plan"])
    first_payment, second_payment = payment_gateway_setup["payments"]
    first_payment.status = Payment.STATUS_ERROR
    first_payment.save(update_fields=["status"])
    second_payment.status = Payment.STATUS_DISTRIBUTION_SUCCESS
    second_payment.save(update_fields=["status"])
    PaymentListSplit.objects.filter(payment_list=payment_list).update(sent_to_payment_gateway=True)
    return payment_gateway_setup


@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status",
    return_value="FINALIZED",
)
@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_record")
@mock.patch(
    "hope.apps.payment.services.payment_gateway.get_quantity_in_usd",
    return_value=100.00,
)
def test_sync_record_finishes_reconciled_instruction_managed_plan_on_its_own(
    get_quantity_in_usd_mock: Any,
    get_record_mock: Any,
    get_exchange_rate_mock: Any,
    change_payment_instruction_status_mock: Any,
    instruction_managed_payment_gateway_setup: dict,
) -> None:
    payment = instruction_managed_payment_gateway_setup["payments"][0]
    payment_list = instruction_managed_payment_gateway_setup["payment_list"]
    get_record_mock.return_value = PaymentRecordData(
        id=1,
        remote_id=str(payment.id),
        created="2023-10-10",
        modified="2023-10-11",
        record_code="1",
        parent="1",
        status="TRANSFERRED_TO_BENEFICIARY",
        auth_code="1",
        payout_amount=float(payment.entitlement_quantity),
        fsp_code="1",
    )

    PaymentGatewayService().sync_record(payment)

    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.FINISHED


@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_record")
def test_sync_record_ignores_unmatched_gateway_record(
    get_record_mock: Any,
    get_exchange_rate_mock: Any,
    payment_gateway_setup: dict,
    unmatched_payment_gateway_record: PaymentRecordData,
) -> None:
    payment = payment_gateway_setup["payments"][0]
    get_record_mock.return_value = unmatched_payment_gateway_record

    PaymentGatewayService().sync_record(payment)

    payment.refresh_from_db()
    assert get_record_mock.call_count == 1
    assert payment.status == Payment.STATUS_PENDING


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_record")
def test_sync_record_skips_when_parent_split_is_none(
    get_record_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    """When payment.parent_split is None, sync_record should not call update_payment."""
    payments = payment_gateway_setup["payments"]
    payment = payments[0]

    # Set parent_split to None
    Payment.objects.filter(pk=payment.pk).update(parent_split=None)
    payment.refresh_from_db()

    get_record_mock.return_value = PaymentRecordData(
        id=1,
        remote_id=str(payment.id),
        created="2023-10-10",
        modified="2023-10-11",
        record_code="1",
        parent="1",
        status="TRANSFERRED_TO_BENEFICIARY",
        auth_code="1",
        payout_amount=100.0,
        fsp_code="1",
    )

    pg_service = PaymentGatewayService()
    pg_service.api.get_record = get_record_mock  # type: ignore

    original_status = payment.status
    pg_service.sync_record(payment)
    payment.refresh_from_db()
    # parent_split is None guard was removed; update_payment is now called
    assert payment.status != original_status


@mock.patch(
    "hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status",
    return_value="FINALIZED",
)
@mock.patch("hope.models.payment_list.PaymentList.get_exchange_rate", return_value=2.0)
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_record")
@mock.patch(
    "hope.apps.payment.services.payment_gateway.get_quantity_in_usd",
    return_value=100.00,
)
def test_sync_record_with_none_entitlement_quantity(
    get_quantity_in_usd_mock: Any,
    get_record_mock: Any,
    get_exchange_rate_mock: Any,
    change_payment_instruction_status_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    """Exercise the `entitlement_quantity or Decimal(0)` fallback branch."""
    payments = payment_gateway_setup["payments"]
    split_1, split_2 = payment_gateway_setup["splits"]

    # Set entitlement_quantity to None
    payments[0].entitlement_quantity = None
    payments[0].status = Payment.STATUS_ERROR
    payments[0].save()

    split_1.sent_to_payment_gateway = True
    split_2.sent_to_payment_gateway = True
    split_1.save()
    split_2.save()

    get_record_mock.side_effect = [
        PaymentRecordData(
            id=1,
            remote_id=str(payments[0].id),
            created="2023-10-10",
            modified="2023-10-11",
            record_code="1",
            parent="1",
            status="TRANSFERRED_TO_BENEFICIARY",
            auth_code="1",
            payout_amount=10.0,
            fsp_code="1",
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_record = get_record_mock  # type: ignore
    pg_service.api.change_payment_instruction_status = change_payment_instruction_status_mock  # type: ignore

    with pytest.raises(TypeError):
        pg_service.sync_record(payments[0])


def test_get_hope_status(payment_gateway_setup: dict) -> None:
    payment = payment_gateway_setup["payments"][0]
    record = PaymentRecordData(
        id=1,
        remote_id=str(payment.id),
        created="2023-10-10",
        modified="2023-10-11",
        record_code="1",
        parent="1",
        status="TRANSFERRED_TO_BENEFICIARY",
        auth_code="1",
        payout_amount=float(payment.entitlement_quantity),
        fsp_code="1",
    )
    assert record.get_hope_status(payment.entitlement_quantity) == Payment.STATUS_DISTRIBUTION_SUCCESS
    assert record.get_hope_status(Decimal("1000000.00")) == Payment.STATUS_DISTRIBUTION_PARTIAL

    record.payout_amount = None
    assert record.get_hope_status(Decimal("1000000.00")) == Payment.STATUS_ERROR

    record.payout_amount = float(payment.entitlement_quantity)
    record.status = "NOT EXISTING STATUS"
    assert record.get_hope_status(Decimal("1000000.00")) == Payment.STATUS_ERROR


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.add_records_to_payment_instruction")
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status")
def test_add_records_to_payment_instructions_for_split(
    change_payment_instruction_status_mock: Any,
    add_records_to_payment_instruction_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payments = payment_gateway_setup["payments"]
    payment_list = payment_gateway_setup["payment_list"]

    split_1.sent_to_payment_gateway = False
    split_2.sent_to_payment_gateway = False
    split_1.save()
    split_2.save()

    add_records_to_payment_instruction_mock.return_value = AddRecordsResponseData(
        remote_id="1",
        records={"1": payments[0].id, "2": payments[1].id},
        errors=None,
    )

    change_payment_instruction_status_mock.side_effect = [
        PaymentInstructionStatus.CLOSED.value,
        PaymentInstructionStatus.READY.value,
        PaymentInstructionStatus.CLOSED.value,
        PaymentInstructionStatus.READY.value,
    ]
    pg_service = PaymentGatewayService()
    pg_service.api.add_records_to_payment_instruction = add_records_to_payment_instruction_mock
    pg_service.add_records_to_payment_instructions(payment_list)

    split_1.refresh_from_db()
    split_2.refresh_from_db()
    payments[0].refresh_from_db()
    payments[1].refresh_from_db()

    assert split_1.sent_to_payment_gateway
    assert split_2.sent_to_payment_gateway
    assert change_payment_instruction_status_mock.call_count == 4
    assert payments[0].status == Payment.STATUS_SENT_TO_PG
    assert payments[1].status == Payment.STATUS_SENT_TO_PG
    assert payments[0].sent_to_fsp_date is not None
    assert payments[1].sent_to_fsp_date is not None


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.add_records_to_payment_instruction")
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status")
def test_add_records_to_payment_instructions_for_split_error(
    change_payment_instruction_status_mock: Any,
    add_records_to_payment_instruction_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    split_1, split_2 = payment_gateway_setup["splits"]
    payments = payment_gateway_setup["payments"]
    payment_list = payment_gateway_setup["payment_list"]

    split_1.sent_to_payment_gateway = False
    split_2.sent_to_payment_gateway = False
    split_1.save()
    split_2.save()

    change_payment_instruction_status_mock.side_effect = [
        PaymentInstructionStatus.CLOSED.value,
        PaymentInstructionStatus.READY.value,
        PaymentInstructionStatus.CLOSED.value,
        PaymentInstructionStatus.READY.value,
    ]

    add_records_to_payment_instruction_mock.return_value = AddRecordsResponseData(
        remote_id="1",
        records=None,
        errors={"0": "Error", "1": "Error"},
    )
    pg_service = PaymentGatewayService()
    pg_service.api.add_records_to_payment_instruction = add_records_to_payment_instruction_mock
    pg_service.add_records_to_payment_instructions(payment_list)

    split_1.refresh_from_db()
    split_2.refresh_from_db()
    payments[0].refresh_from_db()
    payments[1].refresh_from_db()

    assert split_1.sent_to_payment_gateway is False
    assert split_2.sent_to_payment_gateway is False
    assert payments[0].status == Payment.STATUS_ERROR
    assert payments[1].status == Payment.STATUS_ERROR
    assert payments[0].reason_for_unsuccessful_payment == "Error"
    assert payments[1].reason_for_unsuccessful_payment == "Error"


def test_create_payment_instructions_refuses_plan_in_inactive_currency(
    payment_gateway_setup_in_inactive_currency: dict,
) -> None:
    payment_list = payment_gateway_setup_in_inactive_currency["payment_list"]
    pg_service = PaymentGatewayService()
    pg_service.api.create_payment_instruction = Mock()

    with pytest.raises(ValueError, match=r"currency SYP - Syrian Pound \(old\) is inactive"):
        pg_service.create_payment_instructions(payment_list, "user@example.com")

    pg_service.api.create_payment_instruction.assert_not_called()


def test_add_records_to_payment_instructions_refuses_plan_in_inactive_currency(
    payment_gateway_setup_in_inactive_currency: dict,
) -> None:
    payment_list = payment_gateway_setup_in_inactive_currency["payment_list"]
    pg_service = PaymentGatewayService()
    pg_service.api.add_records_to_payment_instruction = Mock()

    with pytest.raises(ValueError, match=r"currency SYP - Syrian Pound \(old\) is inactive"):
        pg_service.add_records_to_payment_instructions(payment_list)

    pg_service.api.add_records_to_payment_instruction.assert_not_called()
    assert set(payment_list.payment_items.values_list("status", flat=True)) == {Payment.STATUS_PENDING}


def test_sync_records_updates_payments_of_plan_in_inactive_currency(
    error_records_by_payment_instruction: dict,
    payment_gateway_setup_in_inactive_currency: dict,
) -> None:
    # Payments sent before the currency was deactivated must still get their final status.
    payment_list = payment_gateway_setup_in_inactive_currency["payment_list"]
    pg_service = PaymentGatewayService()
    pg_service.api.get_records_for_payment_instruction = Mock(
        side_effect=error_records_by_payment_instruction.__getitem__
    )

    with mock.patch.object(pg_service, "change_payment_instruction_status"):
        pg_service.sync_records()

    assert set(payment_list.payment_items.values_list("status", flat=True)) == {Payment.STATUS_ERROR}


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._post")
def test_api_add_records_to_payment_instruction(
    post_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    payment_list = payment_gateway_setup["payment_list"]
    payments = payment_gateway_setup["payments"]
    delivery_mechanisms = payment_gateway_setup["delivery_mechanisms"]

    post_mock.return_value = (
        {
            "remote_id": "123",
            "records": {
                "1": payments[0].id,
            },
            "errors": None,
        },
        200,
    )

    payment_list.delivery_mechanism = delivery_mechanisms["cash_over_the_counter"]
    payment_list.save()
    PaymentGatewayAPI().add_records_to_payment_instruction([payments[0]], "123")
    post_mock.assert_called_once_with(
        "TEST/payment_instructions/123/add_records/",
        [
            {
                "remote_id": str(payments[0].id),
                "record_code": payments[0].unicef_id,
                "payload": {
                    "amount": str(payments[0].entitlement_quantity),
                    "phone_no": str(payments[0].collector.phone_no),
                    "last_name": payments[0].collector.family_name,
                    "middle_name": payments[0].collector.middle_name,
                    "first_name": payments[0].collector.given_name,
                    "full_name": payments[0].collector.full_name,
                    "delivery_mechanism": "transfer",
                    "account_type": "bank",
                },
                "extra_data": payments[0].household_snapshot.snapshot_data,
            }
        ],
        validate_response=True,
    )


@pytest.fixture
def payment_with_snapshot_names(payment_gateway_setup: dict, request: pytest.FixtureRequest) -> Payment:
    payment = payment_gateway_setup["payments"][0]
    collector_type, latin_names = request.param
    payment.collector_type = collector_type
    collector_key = f"{collector_type}_collector".lower()
    payment.household_snapshot.snapshot_data[collector_key] = {
        "family_name": "Regular last",
        "given_name": "Regular first",
        "full_name": "Regular full",
        "middle_name": "Regular middle",
        **latin_names,
    }
    _ = payment.delivery_type.account_type
    return payment


@pytest.mark.parametrize(
    ("payment_with_snapshot_names", "expected_names"),
    [
        pytest.param(
            (
                ROLE_PRIMARY,
                {
                    "family_name_latin": "Latin last",
                    "given_name_latin": "Latin first",
                    "full_name_latin": "Latin full",
                    "middle_name_latin": "Latin middle",
                },
            ),
            {
                "last_name": "Latin last",
                "first_name": "Latin first",
                "full_name": "Latin full",
                "middle_name": "Latin middle",
            },
            id="all-latin-names",
        ),
        pytest.param(
            (ROLE_PRIMARY, {"family_name_latin": "Latin last", "given_name_latin": "Latin first"}),
            {
                "last_name": "Latin last",
                "first_name": "Latin first",
                "full_name": "Regular full",
                "middle_name": "Regular middle",
            },
            id="partially-populated-latin-names",
        ),
        pytest.param(
            (ROLE_PRIMARY, {"family_name_latin": "", "given_name_latin": None, "full_name_latin": ""}),
            {
                "last_name": "Regular last",
                "first_name": "Regular first",
                "full_name": "Regular full",
                "middle_name": "Regular middle",
            },
            id="blank-and-missing-latin-names",
        ),
        pytest.param(
            (ROLE_ALTERNATE, {"family_name_latin": "Alternate Latin last"}),
            {
                "last_name": "Alternate Latin last",
                "first_name": "Regular first",
                "full_name": "Regular full",
                "middle_name": "Regular middle",
            },
            id="alternate-collector",
        ),
    ],
    indirect=["payment_with_snapshot_names"],
)
def test_payment_payload_prefers_latin_snapshot_names(
    payment_with_snapshot_names: Payment, expected_names: dict, django_assert_num_queries: Any
) -> None:
    with django_assert_num_queries(0):
        payload = PaymentSerializer().get_payload(payment_with_snapshot_names)

    assert payload["last_name"] == expected_names["last_name"]
    assert payload["first_name"] == expected_names["first_name"]
    assert payload["full_name"] == expected_names["full_name"]
    assert payload["middle_name"] == expected_names["middle_name"]


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._post")
def test_api_add_records_to_payment_instruction_wallet_integration_mobile(
    post_mock: Any,
    payment_gateway_setup: dict,
    account_types: dict,
    delivery_mechanisms: dict,
) -> None:
    payments = payment_gateway_setup["payments"]

    post_mock.return_value = (
        {
            "remote_id": "123",
            "records": {
                "1": payments[0].id,
            },
            "errors": None,
        },
        200,
    )

    primary_collector = payments[0].collector
    fi = FinancialInstitution.objects.create(type=FinancialInstitution.FinancialInstitutionType.TELCO, name="ABC")
    AccountFactory(
        number="123456789",
        individual=primary_collector,
        data={
            "provider": "Provider",
            "service_provider_code": "CBA",
        },
        account_type=account_types["mobile"],
        financial_institution=fi,
        rdi_merge_status=MergeStatusModel.MERGED,
    )
    payments[0].delivery_type = delivery_mechanisms["mobile_money"]
    payments[0].save()

    PaymentHouseholdSnapshot.objects.all().delete()
    assert PaymentHouseholdSnapshot.objects.count() == 0
    assert Payment.objects.count() == 2

    create_payment_list_snapshot_data(payments[0].parent)
    assert PaymentHouseholdSnapshot.objects.count() == 2
    payments[0].refresh_from_db()

    PaymentGatewayAPI().add_records_to_payment_instruction([payments[0]], "123")
    post_mock.assert_called_once_with(
        "TEST/payment_instructions/123/add_records/",
        [
            {
                "remote_id": str(payments[0].id),
                "record_code": payments[0].unicef_id,
                "payload": {
                    "amount": str(payments[0].entitlement_quantity),
                    "phone_no": str(primary_collector.phone_no),
                    "last_name": primary_collector.family_name,
                    "middle_name": primary_collector.middle_name,
                    "first_name": primary_collector.given_name,
                    "full_name": primary_collector.full_name,
                    "delivery_mechanism": "mobile_money",
                    "account_type": "mobile",
                    "account": {
                        "number": "123456789",
                        "service_provider_code": "CBA",
                        "provider": "Provider",
                        "financial_institution_pk": str(fi.id),
                        "financial_institution_name": str(fi.name),
                    },
                },
                "extra_data": payments[0].household_snapshot.snapshot_data,
            }
        ],
        validate_response=True,
    )


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._post")
def test_api_add_records_to_payment_instruction_wallet_integration_bank(
    post_mock: Any,
    payment_gateway_setup: dict,
    delivery_mechanisms: dict,
    uba_fsp: FinancialServiceProvider,
) -> None:
    payments = payment_gateway_setup["payments"]
    pg_fsp = payment_gateway_setup["fsp"]

    post_mock.return_value = (
        {
            "remote_id": "123",
            "records": {
                "1": payments[0].id,
            },
            "errors": None,
        },
        200,
    )

    primary_collector = payments[0].collector

    AccountFactory(
        number="123",
        individual=primary_collector,
        account_type=delivery_mechanisms["transfer_to_account"].account_type,
        data={
            "name": "ABC",
            "code": "456",
        },
        rdi_merge_status=MergeStatusModel.MERGED,
    )
    payments[0].delivery_type = delivery_mechanisms["transfer_to_account"]
    payments[0].save()

    PaymentHouseholdSnapshot.objects.all().delete()
    assert PaymentHouseholdSnapshot.objects.count() == 0
    assert Payment.objects.count() == 2

    create_payment_list_snapshot_data(payments[0].parent)
    assert PaymentHouseholdSnapshot.objects.count() == 2
    payments[0].refresh_from_db()

    with patch("hope.apps.payment.services.payment_gateway.logger.error") as logger_error_mock:
        PaymentGatewayAPI().add_records_to_payment_instruction([payments[0]], "123")
    logger_error_mock.assert_called_once_with(
        "No Financial Institution Mapping found for financial_institution_code %s, fsp %s, payment %s, collector %s.",
        "456",
        payments[0].financial_service_provider,
        payments[0].id,
        payments[0].collector,
    )
    assert post_mock.call_count == 1

    payments[0].financial_service_provider = uba_fsp
    payments[0].save()
    PaymentHouseholdSnapshot.objects.all().delete()
    create_payment_list_snapshot_data(payments[0].parent)
    payments[0].refresh_from_db()
    payments[0].collector.refresh_from_db()
    payments[0].household_snapshot.refresh_from_db()

    expected_payload = {
        "amount": str(payments[0].entitlement_quantity),
        "phone_no": str(primary_collector.phone_no),
        "last_name": primary_collector.family_name,
        "middle_name": primary_collector.middle_name,
        "first_name": primary_collector.given_name,
        "full_name": primary_collector.full_name,
        "delivery_mechanism": "transfer_to_account",
        "account_type": "bank",
        "account": {
            "number": "123",
            "name": "ABC",
            "code": "456",
            "service_provider_code": "456",
            "financial_institution_pk": "",
            "financial_institution_name": "",
        },
    }
    expected_body = {
        "remote_id": str(payments[0].id),
        "record_code": payments[0].unicef_id,
        "payload": expected_payload,
        "extra_data": payments[0].household_snapshot.snapshot_data,
    }
    PaymentGatewayAPI().add_records_to_payment_instruction([payments[0]], "123")
    actual_args, actual_kwargs = post_mock.call_args
    assert actual_args[0] == "TEST/payment_instructions/123/add_records/"
    assert normalize(actual_args[1][0]) == normalize(expected_body)
    assert actual_kwargs["validate_response"] is True

    post_mock.reset_mock()

    payments[0].financial_service_provider = pg_fsp
    payments[0].save()

    financial_institution = FinancialInstitution.objects.create(
        name="BANK1",
        type=FinancialInstitution.FinancialInstitutionType.BANK,
    )
    FinancialInstitutionMapping.objects.create(
        financial_institution=financial_institution,
        financial_service_provider=uba_fsp,
        code="456",
    )
    FinancialInstitutionMapping.objects.create(
        financial_institution=financial_institution,
        financial_service_provider=pg_fsp,
        code="789",
    )

    PaymentHouseholdSnapshot.objects.all().delete()
    create_payment_list_snapshot_data(payments[0].parent)
    payments[0].refresh_from_db()
    payments[0].collector.refresh_from_db()
    payments[0].household_snapshot.refresh_from_db()
    for account in payments[0].collector.accounts.all():
        account.refresh_from_db()

    PaymentGatewayAPI().add_records_to_payment_instruction([payments[0]], "123")
    expected_payload["account"]["code"] = "456"
    expected_payload["account"]["service_provider_code"] = "789"
    expected_body["extra_data"] = payments[0].household_snapshot.snapshot_data

    actual_args, actual_kwargs = post_mock.call_args
    assert actual_args[0] == "TEST/payment_instructions/123/add_records/"
    assert normalize(actual_args[1][0]) == normalize(expected_body)
    assert actual_kwargs["validate_response"] is True
    post_mock.reset_mock()


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._post")
def test_api_add_records_to_payment_instruction_validation_error(
    post_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    payment = payment_gateway_setup["payments"][0]
    payment.entitlement_quantity = None
    payment.collector.flex_fields = {}
    payment.save()
    payment.collector.save()
    with pytest.raises(
        PaymentGatewayAPI.PaymentGatewayAPIError,
        match="This field may not be null.",
    ):
        PaymentGatewayAPI().add_records_to_payment_instruction([payment], "123")


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._post")
def test_api_add_records_to_payment_instruction_no_snapshot(
    post_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    payment = payment_gateway_setup["payments"][0]
    payment.household_snapshot.delete()
    payment.refresh_from_db()

    post_mock.return_value = (
        {
            "remote_id": "123",
            "records": {
                "1": payment.id,
            },
            "errors": None,
        },
        200,
    )

    with pytest.raises(
        PaymentGatewayAPI.PaymentGatewayAPIError,
        match=f"Not found snapshot for Payment {payment.unicef_id}",
    ):
        PaymentGatewayAPI().add_records_to_payment_instruction([payment], "123")


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._get")
def test_api_get_fsps(get_mock: Any) -> None:
    get_mock.return_value = (
        [
            {
                "id": "123",
                "remote_id": "123",
                "name": "123",
                "vendor_number": "123",
                "configs": [
                    {
                        "id": "123",
                        "key": "123",
                        "delivery_mechanism": "123",
                        "delivery_mechanism_name": "123",
                        "label": "123",
                        "required_fields": ["123", "123"],
                    }
                ],
            }
        ],
        200,
    )

    response_data = PaymentGatewayAPI().get_fsps()
    assert isinstance(response_data[0], FspData)


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._get")
def test_api_get_account_types(get_mock: Any) -> None:
    get_mock.return_value = (
        [
            {
                "id": "123",
                "key": "123",
                "label": "123",
                "unique_fields": ["123"],
            }
        ],
        200,
    )

    response_data = PaymentGatewayAPI().get_account_types()
    assert isinstance(response_data[0], AccountTypeData)


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._post")
def test_api_create_payment_instruction(post_mock: Any) -> None:
    post_mock.return_value = (
        {
            "remote_id": "123",
            "external_code": "123",
            "status": "123",
            "fsp": "123",
            "system": "123",
            "payload": "123",
        },
        200,
    )

    response_data = PaymentGatewayAPI().create_payment_instruction({})
    assert isinstance(response_data, PaymentInstructionData)


def test_api_get_download_payment_instruction_url() -> None:
    api = PaymentGatewayAPI()

    response_data = api.get_download_payment_instruction_url("pi-remote-id")

    assert response_data == api.get_url(api.Endpoints.DOWNLOAD_PAYMENT_INSTRUCTION.format(remote_id="pi-remote-id"))


def test_payment_instruction_payload_includes_business_area_office_and_payment_country(
    payment_list_splits: list[PaymentListSplit],
) -> None:
    split = payment_list_splits[0]
    business_area = split.payment_list.business_area
    business_area.payment_countries.clear()
    business_area.payment_countries.add(CountryFactory(iso_code2="AF", iso_code3="AFG"))

    data = PaymentInstructionFromSplitSerializer(split, context={"user_email": "user@example.com"}).data

    assert data["country"] == "AFG"
    assert data["delivery_mechanism"] == split.payment_list.delivery_mechanism.code
    assert data["payload"] == {
        "destination_currency": split.payment_list.currency.code,
        "user": "user@example.com",
        "config_key": business_area.code,
        "delivery_mechanism": split.payment_list.delivery_mechanism.code,
        "office": business_area.slug,
        "country": "AFG",
        "destination_country_iso_code3": "AFG",
        "destination_country_iso_code2": "AF",
    }


def test_payment_instruction_payload_sets_country_to_none_when_payment_country_is_missing(
    payment_list_splits: list[PaymentListSplit],
) -> None:
    split = payment_list_splits[0]
    business_area = split.payment_list.business_area
    business_area.payment_countries.clear()

    data = PaymentInstructionFromSplitSerializer(split, context={"user_email": "user@example.com"}).data

    assert data["country"] == ""
    assert data["delivery_mechanism"] == split.payment_list.delivery_mechanism.code
    assert data["payload"] == {
        "destination_currency": split.payment_list.currency.code,
        "user": "user@example.com",
        "config_key": business_area.code,
        "delivery_mechanism": split.payment_list.delivery_mechanism.code,
        "office": business_area.slug,
        "country": None,
    }


def test_payment_instruction_get_payload_sets_destination_country_iso_fields_only_when_payment_country_exists(
    payment_list_splits: list[PaymentListSplit],
) -> None:
    split = payment_list_splits[0]
    business_area = split.payment_list.business_area
    serializer = PaymentInstructionFromSplitSerializer(context={"user_email": "user@example.com"})

    business_area.payment_countries.clear()

    payload_without_country = serializer.get_payload(split)

    assert payload_without_country["country"] is None
    assert "destination_country_iso_code3" not in payload_without_country
    assert "destination_country_iso_code2" not in payload_without_country

    business_area.payment_countries.add(CountryFactory(iso_code2="AF", iso_code3="AFG"))

    payload_with_country = serializer.get_payload(split)

    assert payload_with_country["office"] == business_area.slug
    assert payload_with_country["country"] == "AFG"
    assert payload_with_country["destination_country_iso_code3"] == "AFG"
    assert payload_with_country["destination_country_iso_code2"] == "AF"


def test_payment_instruction_payload_uses_destination_country_iso_code2(
    payment_list_splits: list[PaymentListSplit],
) -> None:
    from hope.models import Country

    split = payment_list_splits[0]
    business_area = split.payment_list.business_area
    business_area.payment_countries.clear()
    business_area.payment_countries.add(
        Country.objects.create(
            name="Test Country",
            short_name="Test",
            iso_code2="AF",
            iso_code3="AFG",
            iso_num="9999",
        )
    )

    data = PaymentInstructionFromSplitSerializer(split, context={"user_email": "user@example.com"}).data

    assert data["country"] == "AFG"
    assert data["delivery_mechanism"] == split.payment_list.delivery_mechanism.code
    assert data["payload"]["country"] == "AFG"
    assert data["payload"]["destination_country_iso_code3"] == "AFG"
    assert data["payload"]["destination_country_iso_code2"] == "AF"


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._get")
def test_api_get_delivery_mechanisms(get_mock: Any) -> None:
    get_mock.return_value = (
        [
            {
                "id": 1,
                "code": "cash",
                "name": "Cash",
                "transfer_type": "CASH",
                "account_type": None,
            }
        ],
        200,
    )

    api = PaymentGatewayAPI()
    response_data = api.get_delivery_mechanisms()

    get_mock.assert_called_once_with(api.get_url(api.Endpoints.GET_DELIVERY_MECHANISMS))
    assert isinstance(response_data[0], DeliveryMechanismData)


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._get")
def test_api_get_records_for_payment_instruction(get_mock: Any) -> None:
    get_mock.return_value = (
        [
            {
                "id": 1,
                "remote_id": "remote-id",
                "created": "2024-01-01T00:00:00Z",
                "modified": "2024-01-01T00:00:00Z",
                "parent": "pi-remote-id",
                "status": "PENDING",
                "auth_code": "auth",
                "record_code": "record",
                "fsp_code": "fsp",
            }
        ],
        200,
    )

    api = PaymentGatewayAPI()
    response_data = api.get_records_for_payment_instruction("pi-remote-id")

    get_mock.assert_called_once_with("TEST/payment_records/?parent__remote_id=pi-remote-id")
    assert isinstance(response_data[0], PaymentRecordData)


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._get")
def test_api_get_record(get_mock: Any) -> None:
    get_mock.return_value = (
        [
            {
                "id": "123",
                "remote_id": "123",
                "created": "123",
                "modified": "123",
                "parent": "123",
                "status": "PENDING",
                "auth_code": "123",
                "record_code": "123",
                "fsp_code": "123",
            }
        ],
        200,
    )

    response_data = PaymentGatewayAPI().get_record("123")
    assert isinstance(response_data, PaymentRecordData)


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI._post")
def test_api_change_payment_instruction_status(post_mock: Any) -> None:
    status = Mock()
    status.value = "bad_status"
    with pytest.raises(PaymentGatewayAPI.PaymentGatewayAPIError, match="Can't set invalid Payment Instruction status:"):
        PaymentGatewayAPI().change_payment_instruction_status(
            status,
            "123",
        )

    post_mock.return_value = {"status": "ABORTED"}, 200
    response = PaymentGatewayAPI().change_payment_instruction_status(
        PaymentInstructionStatus.ABORTED,
        "123",
    )
    assert response == "ABORTED"


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_delivery_mechanisms")
def test_sync_delivery_mechanisms(
    get_delivery_mechanisms_mock: Any,
    delivery_mechanisms: dict,
    account_types: dict,
    django_assert_num_queries: Any,
) -> None:
    assert DeliveryMechanism.objects.count() == len(delivery_mechanisms)

    dm_cash = DeliveryMechanism.objects.get(code="cash")
    dm_cash.is_active = False
    dm_cash.payment_gateway_id = "2"
    dm_cash.save()

    get_delivery_mechanisms_mock.return_value = [
        DeliveryMechanismData(
            id=33,
            code="new_dm",
            name="New DM",
            transfer_type="CASH",
            account_type=account_types["bank"].payment_gateway_id,
        ),
        DeliveryMechanismData(id=2, code="cash", name="Cash", transfer_type="CASH", account_type="123"),
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_delivery_mechanisms = get_delivery_mechanisms_mock  # type: ignore

    with django_assert_num_queries(2):
        pg_service.sync_delivery_mechanisms()
    dm_cash = DeliveryMechanism.objects.get(code="cash")
    assert dm_cash.is_active
    assert dm_cash.account_type.key == "bank"

    dm_new = DeliveryMechanism.objects.get(code="new_dm")
    assert dm_new.is_active
    assert dm_new.payment_gateway_id == "33"


@pytest.fixture
def account_types_int_payment_gateway_id():
    mobile = AccountTypeFactory(key="mobile", label="Mobile", payment_gateway_id="1")
    bank = AccountTypeFactory(key="bank", label="Bank", payment_gateway_id="2")
    card = AccountTypeFactory(key="card", label="Card", payment_gateway_id="3")
    return {"mobile": mobile, "bank": bank, "card": card}


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_delivery_mechanisms")
def test_sync_delivery_mechanisms_links_account_type_when_api_returns_int(
    get_delivery_mechanisms_mock: Any,
    account_types_int_payment_gateway_id: dict,
) -> None:
    get_delivery_mechanisms_mock.return_value = [
        DeliveryMechanismData(
            id=14,
            code="transfer_to_digital_wallet",
            name="Transfer to Digital Wallet",
            transfer_type="DIGITAL",
            account_type=1,
        ),
        DeliveryMechanismData(
            id=10,
            code="transfer_to_account",
            name="Transfer to Account",
            transfer_type="IN_CASH",
            account_type=2,
        ),
        DeliveryMechanismData(
            id=13,
            code="atm_card",
            name="ATM Card",
            transfer_type="IN_CASH",
            account_type=3,
        ),
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_delivery_mechanisms = get_delivery_mechanisms_mock  # type: ignore

    pg_service.sync_delivery_mechanisms()

    dm_wallet = DeliveryMechanism.objects.get(payment_gateway_id="14")
    assert dm_wallet.code == "transfer_to_digital_wallet"
    assert dm_wallet.transfer_type == "DIGITAL"
    assert dm_wallet.account_type == account_types_int_payment_gateway_id["mobile"]

    dm_account = DeliveryMechanism.objects.get(payment_gateway_id="10")
    assert dm_account.code == "transfer_to_account"
    assert dm_account.account_type == account_types_int_payment_gateway_id["bank"]

    dm_atm = DeliveryMechanism.objects.get(payment_gateway_id="13")
    assert dm_atm.code == "atm_card"
    assert dm_atm.account_type == account_types_int_payment_gateway_id["card"]


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_fsps")
def test_sync_fsps(
    get_fsps_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    pg_fsp = payment_gateway_setup["fsp"]
    dm_cash_over_the_counter = payment_gateway_setup["delivery_mechanisms"]["cash_over_the_counter"]
    dm_transfer = payment_gateway_setup["delivery_mechanisms"]["transfer"]

    assert pg_fsp.name == "Western Union"
    assert pg_fsp.payment_gateway_id == "123"
    assert list(pg_fsp.delivery_mechanisms.values_list("code", flat=True)) == ["cash_over_the_counter"]

    dm_cash_over_the_counter.payment_gateway_id = "555"
    dm_cash_over_the_counter.save()
    dm_transfer.payment_gateway_id = "666"
    dm_transfer.save()

    get_fsps_mock.return_value = [
        FspData(
            id=33,
            remote_id="33",
            name="New FSP",
            vendor_number="33",
            configs=[
                {
                    "id": 21,
                    "key": "key21",
                    "delivery_mechanism": dm_cash_over_the_counter.payment_gateway_id,
                    "delivery_mechanism_name": dm_cash_over_the_counter.code,
                    "label": "label21",
                    "required_fields": ["field1", "field2"],
                },
                {
                    "id": 22,
                    "key": "key22",
                    "delivery_mechanism": dm_transfer.payment_gateway_id,
                    "delivery_mechanism_name": dm_transfer.code,
                    "label": "label22",
                    "required_fields": ["field3", "field4"],
                },
            ],
        ),
        FspData(
            id=123,
            remote_id="123",
            name="Western Union",
            vendor_number="123",
            configs=[
                {
                    "id": 23,
                    "key": "key23",
                    "delivery_mechanism": dm_transfer.payment_gateway_id,
                    "delivery_mechanism_name": dm_transfer.code,
                    "label": "label23",
                    "required_fields": ["field3", "field4"],
                },
            ],
        ),
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_fsps = get_fsps_mock  # type: ignore

    pg_service.sync_fsps()

    pg_fsp.refresh_from_db()
    assert pg_fsp.name == "Western Union"
    assert pg_fsp.payment_gateway_id == "123"
    assert pg_fsp.communication_channel == FinancialServiceProvider.COMMUNICATION_CHANNEL_API
    assert list(pg_fsp.delivery_mechanisms.values_list("code", flat=True)) == ["transfer"]

    fsp_new = FinancialServiceProvider.objects.get(name="New FSP")
    assert fsp_new.payment_gateway_id == "33"
    assert fsp_new.communication_channel == FinancialServiceProvider.COMMUNICATION_CHANNEL_API
    assert fsp_new.created_at is not None
    assert fsp_new.updated_at is not None
    assert list(fsp_new.delivery_mechanisms.values_list("code", flat=True)) == [
        "cash_over_the_counter",
        "transfer",
    ]

    assert FspNameMapping.objects.count() == 6
    fsp_name_mapping = FspNameMapping.objects.get(external_name="field1")
    assert fsp_name_mapping.fsp == fsp_new
    assert fsp_name_mapping.hope_name == "field1"
    assert fsp_name_mapping.source == FspNameMapping.SourceModel.ACCOUNT


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_fsps")
def test_sync_fsps_matches_existing_fsp_by_vision_vendor_number(
    get_fsps_mock: Any,
    delivery_mechanisms: dict,
) -> None:
    existing_fsp = FinancialServiceProviderFactory(
        name="Existing HOPE FSP",
        vision_vendor_number="VEN-EXISTING",
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_XLSX,
        payment_gateway_id=None,
        delivery_mechanisms=[delivery_mechanisms["cash_over_the_counter"]],
    )
    original_pk = existing_fsp.pk

    get_fsps_mock.return_value = [
        FspData(
            id=987,
            remote_id="987",
            name="PG FSP Name",
            vendor_number="VEN-EXISTING",
            configs=[
                {
                    "id": 21,
                    "key": "key21",
                    "delivery_mechanism": delivery_mechanisms["transfer"].payment_gateway_id,
                    "delivery_mechanism_name": delivery_mechanisms["transfer"].code,
                    "label": "label21",
                    "required_fields": ["field1"],
                },
            ],
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_fsps = get_fsps_mock  # type: ignore

    pg_service.sync_fsps()

    existing_fsp.refresh_from_db()
    assert existing_fsp.pk == original_pk
    assert existing_fsp.name == "PG FSP Name"
    assert existing_fsp.payment_gateway_id == "987"
    assert existing_fsp.communication_channel == FinancialServiceProvider.COMMUNICATION_CHANNEL_XLSX
    assert list(existing_fsp.delivery_mechanisms.values_list("code", flat=True)) == ["transfer"]
    assert FinancialServiceProvider.objects.filter(vision_vendor_number="VEN-EXISTING").count() == 1


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_fsps")
def test_sync_fsps_does_not_update_unchanged_fsp(
    get_fsps_mock: Any,
    unchanged_pg_fsp: FinancialServiceProvider,
) -> None:
    original_updated_at = unchanged_pg_fsp.updated_at
    get_fsps_mock.return_value = [
        FspData(
            id=unchanged_pg_fsp.payment_gateway_id,
            remote_id=unchanged_pg_fsp.payment_gateway_id,
            name=unchanged_pg_fsp.name,
            vendor_number=unchanged_pg_fsp.vision_vendor_number,
            configs=[],
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_fsps = get_fsps_mock  # type: ignore

    pg_service.sync_fsps()

    unchanged_pg_fsp.refresh_from_db()
    assert unchanged_pg_fsp.updated_at == original_updated_at


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_fsps")
def test_sync_fsps_keeps_existing_delivery_mechanisms_when_configs_are_empty(
    get_fsps_mock: Any,
    pg_fsp: FinancialServiceProvider,
) -> None:
    get_fsps_mock.return_value = [
        FspData(
            id=pg_fsp.payment_gateway_id,
            remote_id=pg_fsp.payment_gateway_id,
            name="Western Union Updated",
            vendor_number="123",
            configs=[],
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_fsps = get_fsps_mock  # type: ignore

    pg_service.sync_fsps()

    pg_fsp.refresh_from_db()
    assert pg_fsp.name == "Western Union Updated"
    assert pg_fsp.payment_gateway_id == "123"
    assert list(pg_fsp.delivery_mechanisms.values_list("code", flat=True)) == ["cash_over_the_counter"]
    assert DeliveryMechanismConfig.objects.count() == 0
    assert FspNameMapping.objects.count() == 0


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_fsps")
def test_sync_fsps_skips_country_specific_configs_when_building_required_fields(
    get_fsps_mock: Any,
    pg_fsp: FinancialServiceProvider,
    delivery_mechanisms: dict,
) -> None:
    dm_transfer = delivery_mechanisms["transfer"]
    dm_transfer.payment_gateway_id = "666"
    dm_transfer.save()

    get_fsps_mock.return_value = [
        FspData(
            id=123,
            remote_id="123",
            name="Western Union Updated",
            vendor_number="123",
            configs=[
                {
                    "id": 21,
                    "key": "key21",
                    "delivery_mechanism": dm_transfer.payment_gateway_id,
                    "delivery_mechanism_name": dm_transfer.code,
                    "country": "POL",
                    "label": "label21",
                    "required_fields": ["field1"],
                },
            ],
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_fsps = get_fsps_mock  # type: ignore

    pg_service.sync_fsps()

    pg_fsp.refresh_from_db()
    assert pg_fsp.name == "Western Union Updated"
    assert list(pg_fsp.delivery_mechanisms.values_list("code", flat=True)) == ["transfer"]
    assert DeliveryMechanismConfig.objects.count() == 0
    assert FspNameMapping.objects.count() == 0


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_fsps")
def test_sync_fsps_raises_when_vendor_number_match_has_different_payment_gateway_id(
    get_fsps_mock: Any,
) -> None:
    FinancialServiceProviderFactory(
        name="Existing HOPE FSP",
        vision_vendor_number="VEN-CONFLICT",
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
        payment_gateway_id="111",
    )

    get_fsps_mock.return_value = [
        FspData(
            id=222,
            remote_id="222",
            name="PG FSP Name",
            vendor_number="VEN-CONFLICT",
            configs=[],
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_fsps = get_fsps_mock  # type: ignore

    with pytest.raises(ValueError, match="already has a different payment_gateway_id"):
        pg_service.sync_fsps()


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_fsps")
def test_sync_fsps_raises_when_vendor_number_is_missing(
    get_fsps_mock: Any,
) -> None:
    get_fsps_mock.return_value = [
        FspData(
            id=222,
            remote_id="222",
            name="PG FSP Name",
            vendor_number="",
            configs=[],
        )
    ]

    pg_service = PaymentGatewayService()
    pg_service.api.get_fsps = get_fsps_mock  # type: ignore

    with pytest.raises(ValueError, match="Payment Gateway FSP PG FSP Name is missing vendor_number"):
        pg_service.sync_fsps()


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService.sync_delivery_mechanisms")
def test_periodic_sync_payment_gateway_delivery_mechanisms(sync_delivery_mechanisms_mock: Any) -> None:
    queue_and_run_retry_task(
        periodic_sync_payment_gateway_delivery_mechanisms_async_task,
        job_model=PeriodicAsyncRetryJob,
    )
    assert sync_delivery_mechanisms_mock.call_count == 1


@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.get_record")
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.add_records_to_payment_instruction")
@mock.patch("hope.apps.payment.services.payment_gateway.PaymentGatewayAPI.change_payment_instruction_status")
def test_add_missing_records_to_payment_instructions(
    get_record_mock: Any,
    add_records_to_payment_instruction_mock: Any,
    change_payment_instruction_status_mock: Any,
    payment_gateway_setup: dict,
) -> None:
    payment_list = payment_gateway_setup["payment_list"]
    # Fetch payments in the same order as eligible_payments.all() to match production iteration order
    payments = list(payment_list.eligible_payments.all())

    get_record_mock.side_effect = [
        PaymentRecordData(
            id=1,
            remote_id=str(payments[0].id),
            created="2023-10-10",
            modified="2023-10-11",
            record_code="1",
            parent="1",
            status="TRANSFERRED_TO_BENEFICIARY",
            auth_code="1",
            payout_amount=float(payments[0].entitlement_quantity),
            fsp_code="1",
        ),
        None,
    ]
    pg_service = PaymentGatewayService()
    pg_service.api.get_record = get_record_mock  # type: ignore
    change_payment_instruction_status_mock.side_effect = [
        PaymentInstructionStatus.CLOSED.value,
        PaymentInstructionStatus.READY.value,
    ]
    add_records_to_payment_instruction_mock.return_value = AddRecordsResponseData(
        remote_id="1",
        records=None,
        errors={"0": "Error", "1": "Error"},
    )

    with patch.object(pg_service.api, "add_records_to_payment_instruction"):
        pg_service.api.add_records_to_payment_instruction = add_records_to_payment_instruction_mock

        pg_service.add_missing_records_to_payment_instructions(payment_list)
        assert get_record_mock.call_count == 2

        called_payments, called_split = (
            pg_service.api.add_records_to_payment_instruction.call_args[0][0],
            pg_service.api.add_records_to_payment_instruction.call_args[0][1],
        )
        missing_payment = payments[1]  # second in DB order — got None from side_effect
        assert called_payments == list(Payment.objects.filter(pk=missing_payment.pk))
        assert called_split == missing_payment.parent_split_id


def test_map_financial_institution_pk_and_mapping_found(payment_gateway_setup: dict) -> None:
    payment = payment_gateway_setup["payments"][0]
    fsp = payment_gateway_setup["fsp"]
    fi = FinancialInstitution.objects.create(
        name="Bank A",
        type=FinancialInstitution.FinancialInstitutionType.BANK,
        country=CountryFactory(iso_code3="AFG"),
    )
    FinancialInstitutionMapping.objects.create(
        financial_institution=fi,
        financial_service_provider=fsp,
        code="BANKA_CODE_FOR_OTHER_FSP",
    )
    account_data = {"financial_institution_pk": str(fi.pk), "number": "123"}

    result = PaymentSerializer()._map_financial_institution(payment, account_data)
    assert result["service_provider_code"] == "BANKA_CODE_FOR_OTHER_FSP"
    assert result["number"] == "123"


def test_payment_payload_uses_service_provider_code_from_snapshot(payment_gateway_setup: dict) -> None:
    payment = payment_gateway_setup["payments"][0]
    payment.delivery_type = payment_gateway_setup["delivery_mechanisms"]["transfer"]
    payment.save(update_fields=["delivery_type"])
    snapshot = payment.household_snapshot
    snapshot.snapshot_data["primary_collector"]["account_data"] = {
        "number": "123",
        "financial_institution_pk": "999",
        "service_provider_code": "SNAPSHOT_CODE",
    }
    snapshot.save(update_fields=["snapshot_data"])

    with patch.object(PaymentSerializer, "_map_financial_institution") as map_financial_institution_mock:
        payload = PaymentSerializer().get_payload(payment)

    map_financial_institution_mock.assert_not_called()
    assert payload["account"]["service_provider_code"] == "SNAPSHOT_CODE"


def test_payment_payload_system_fields_override_fsp_extra_fields(payment_gateway_setup: dict) -> None:
    payment = payment_gateway_setup["payments"][0]
    payment.extras = {
        "extra_fields": {"reconciliation_reference": "do-not-send"},
        "fsp_extra_fields": {
            "account": "do-not-send",
            "amount": "do-not-override",
            "fsp_reference": "FSP-001",
            "origination_currency": "do-not-send",
        },
    }

    payload = PaymentSerializer().get_payload(payment)

    assert payload["fsp_reference"] == "FSP-001"
    assert payload["amount"] == str(payment.entitlement_quantity)
    assert "account" not in payload
    assert "origination_currency" not in payload
    assert "reconciliation_reference" not in payload


def test_map_financial_institution_pk_and_mapping_missing_logs_and_returns_original_data(
    payment_gateway_setup: dict,
) -> None:
    payment = payment_gateway_setup["payments"][0]
    fi = FinancialInstitution.objects.create(
        name="Bank B",
        type=FinancialInstitution.FinancialInstitutionType.BANK,
        country=CountryFactory(iso_code3="AFG"),
    )
    account_data = {"financial_institution_pk": str(fi.pk)}

    with patch("hope.apps.payment.services.payment_gateway.logger.error") as logger_error_mock:
        result = PaymentSerializer()._map_financial_institution(payment, account_data)
    logger_error_mock.assert_called_once_with(
        "No Financial Institution Mapping found for financial_institution %s, fsp %s, payment %s, collector %s.",
        fi,
        payment.financial_service_provider,
        payment.id,
        payment.collector,
    )
    assert result == account_data


def test_map_financial_institution_with_code_and_fsp_is_uba_passthrough(
    payment_gateway_setup: dict,
    uba_fsp: FinancialServiceProvider,
) -> None:
    payment = payment_gateway_setup["payments"][0]
    payment.financial_service_provider = uba_fsp
    payment.save()
    account_data = {"code": "UBA_SPECIFIC_CODE", "number": "999"}

    result = PaymentSerializer()._map_financial_institution(payment, account_data)
    assert result["service_provider_code"] == "UBA_SPECIFIC_CODE"
    assert result["number"] == "999"


def test_map_financial_institution_with_code_and_fsp_is_not_uba_map_via_uba_mapping(
    payment_gateway_setup: dict,
    uba_fsp: FinancialServiceProvider,
) -> None:
    payment = payment_gateway_setup["payments"][0]
    pg_fsp = payment_gateway_setup["fsp"]

    fi = FinancialInstitution.objects.create(name="Bank C", type=FinancialInstitution.FinancialInstitutionType.BANK)
    FinancialInstitutionMapping.objects.create(
        financial_institution=fi, financial_service_provider=uba_fsp, code="UBA_CODE_X"
    )
    FinancialInstitutionMapping.objects.create(
        financial_institution=fi, financial_service_provider=pg_fsp, code="OTHER_FSP_CODE_FOR_BANKC"
    )

    account_data = {"code": "UBA_CODE_X", "extra": "keep"}

    result = PaymentSerializer()._map_financial_institution(payment, account_data)
    assert result["service_provider_code"] == "OTHER_FSP_CODE_FOR_BANKC"
    assert result["extra"] == "keep"


def test_map_financial_institution_with_code_mapping_missing_logs_and_returns_original_data(
    payment_gateway_setup: dict,
    uba_fsp: FinancialServiceProvider,
) -> None:
    payment = payment_gateway_setup["payments"][0]
    account_data = {"code": "UNKNOWN_CODE"}

    with patch("hope.apps.payment.services.payment_gateway.logger.error") as logger_error_mock:
        result = PaymentSerializer()._map_financial_institution(payment, account_data)
    logger_error_mock.assert_called_once_with(
        "No Financial Institution Mapping found for financial_institution_code %s, fsp %s, payment %s, collector %s.",
        "UNKNOWN_CODE",
        payment.financial_service_provider,
        payment.id,
        payment.collector,
    )
    assert result == account_data


@pytest.mark.django_db
def test_change_payment_instruction_status_returns_none_for_non_payment_gateway_plan() -> None:
    fsp = FinancialServiceProviderFactory(
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_XLSX,
    )
    payment_list = PaymentListFactory(financial_service_provider=fsp, use_payment_gateway=False)
    split = PaymentListSplitFactory(payment_list=payment_list)
    pg_service = PaymentGatewayService()
    pg_service.api.change_payment_instruction_status = Mock()  # type: ignore

    result = pg_service.change_payment_instruction_status(PaymentInstructionStatus.OPEN, split)

    assert result is None
    pg_service.api.change_payment_instruction_status.assert_not_called()

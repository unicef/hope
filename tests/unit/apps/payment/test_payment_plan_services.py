from collections.abc import Generator
from datetime import UTC, timedelta
from decimal import Decimal
import logging
from typing import Any
from unittest import mock
from unittest.mock import patch
import uuid

from aniso8601 import parse_date
from constance.test import override_config
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.timezone import now
from flags.models import FlagState
from freezegun import freeze_time
import pytest
import requests_mock as requests_mock_lib
from rest_framework.exceptions import ValidationError
from viewflow.fsm import TransitionNotAllowed

from extras.test_utils.factories import (
    AccountFactory,
    AccountTypeFactory,
    ApprovalFactory,
    ApprovalProcessFactory,
    AreaFactory,
    AreaTypeFactory,
    BusinessAreaFactory,
    CountryFactory,
    CurrencyFactory,
    DeliveryMechanismFactory,
    FileTempFactory,
    FinancialServiceProviderFactory,
    FollowUpInstructionFactory,
    HouseholdFactory,
    IndividualFactory,
    PartnerFactory,
    PaymentFactory,
    PaymentPlanFactory,
    PaymentPlanGroupFactory,
    PaymentPlanPurposeFactory,
    PaymentPlanSplitFactory,
    ProgramCycleFactory,
    ProgramFactory,
    TargetingCriteriaRuleFactory,
    TargetingIndividualBlockRuleFilterFactory,
    TargetingIndividualRuleFilterBlockFactory,
    UserFactory,
)
from extras.test_utils.factories.steficon import RuleCommitFactory
from hope.apps.account.permissions import Permissions
from hope.apps.household.const import ROLE_PRIMARY
from hope.apps.payment.celery_tasks import (
    prepare_child_payment_plan_async_task,
    prepare_payment_plan_async_task,
)
from hope.apps.payment.flows import PaymentPlanFlow
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.models import (
    AccountType,
    Approval,
    BusinessArea,
    DeliveryMechanism,
    DeliveryMechanismConfig,
    FileTemp,
    FinancialServiceProvider,
    IndividualRoleInHousehold,
    LogEntry,
    Payment,
    PaymentPlan,
    PaymentPlanSplit,
    Program,
    ProgramCycle,
    Role,
    RoleAssignment,
    TargetingIndividualBlockRuleFilter,
    User,
)

pytestmark = pytest.mark.django_db


def test_update_fsp_returns_false_when_not_open(business_area: Any, cycle: ProgramCycle) -> None:
    pp = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED,
    )
    service = PaymentPlanService(payment_plan=pp)
    result = service._update_fsp_and_delivery_mechanism(fsp_id="some-id", delivery_mechanism_code="some-code")
    assert result is False


@pytest.fixture
def business_area() -> Any:
    return BusinessAreaFactory(slug="afghanistan")


@pytest.fixture
def user() -> User:
    return UserFactory()


@pytest.fixture
def dm_transfer_to_account() -> Any:
    return DeliveryMechanismFactory(
        code="transfer_to_account",
        name="Transfer to Account",
        payment_gateway_id="dm-transfer-account",
    )


@pytest.fixture
def dm_transfer_to_digital_wallet() -> Any:
    return DeliveryMechanismFactory(
        code="transfer_to_digital_wallet",
        name="Transfer to Digital Wallet",
        payment_gateway_id="dm-transfer-wallet",
        transfer_type=DeliveryMechanism.TransferType.DIGITAL,
    )


@pytest.fixture
def fsp(
    business_area: BusinessArea, dm_transfer_to_account: Any, dm_transfer_to_digital_wallet: Any
) -> FinancialServiceProvider:
    fsp = FinancialServiceProviderFactory(
        name="Test FSP 1",
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
    )
    fsp.delivery_mechanisms.add(dm_transfer_to_account, dm_transfer_to_digital_wallet)
    fsp.allowed_business_areas.add(business_area)
    return fsp


@pytest.fixture
def account_type_bank() -> AccountType:
    return AccountTypeFactory(key="bank", label="Bank")


@pytest.fixture
def program(business_area: Any) -> Program:
    return ProgramFactory(status=Program.ACTIVE, business_area=business_area, cycle=False)


@pytest.fixture
def cycle(program: Program) -> ProgramCycle:
    return ProgramCycleFactory(status=ProgramCycle.ACTIVE, program=program)


@pytest.fixture
def lock_status_transition_context(
    user: User,
    business_area: BusinessArea,
    cycle: ProgramCycle,
) -> dict[str, Any]:
    purpose = PaymentPlanPurposeFactory()
    cycle.program.payment_plan_purposes.add(purpose)
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.OPEN,
    )
    payment_plan.payment_plan_purposes.add(purpose)
    conflicting_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED,
    )
    conflicting_plan.payment_plan_purposes.add(purpose)
    hard_conflicted_payment = PaymentFactory(
        parent=payment_plan,
        status=Payment.STATUS_PENDING,
        status_date=timezone.now() - timedelta(days=1),
    )
    PaymentFactory(
        parent=conflicting_plan,
        household=hard_conflicted_payment.household,
        status=Payment.STATUS_PENDING,
    )
    valid_payment = PaymentFactory(parent=payment_plan, status=Payment.STATUS_PENDING)
    return {
        "payment_plan": payment_plan,
        "hard_conflicted_payment": hard_conflicted_payment,
        "valid_payment": valid_payment,
        "user": user,
    }


@pytest.fixture
def unlock_status_transition_context(
    user: User,
    business_area: BusinessArea,
    cycle: ProgramCycle,
) -> dict[str, Any]:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED,
    )
    restorable_payment = PaymentFactory(
        parent=payment_plan,
        status=Payment.STATUS_NOT_ELIGIBLE,
        conflicted=True,
    )
    excluded_payment = PaymentFactory(
        parent=payment_plan,
        status=Payment.STATUS_NOT_ELIGIBLE,
        conflicted=True,
        excluded=True,
    )
    invalid_wallet_payment = PaymentFactory(
        parent=payment_plan,
        status=Payment.STATUS_NOT_ELIGIBLE,
        conflicted=True,
        has_valid_wallet=False,
    )
    return {
        "payment_plan": payment_plan,
        "restorable_payment": restorable_payment,
        "excluded_payment": excluded_payment,
        "invalid_wallet_payment": invalid_wallet_payment,
        "user": user,
    }


@pytest.fixture
def invalid_wallet_payment_plan(
    user: User,
    business_area: BusinessArea,
    program: Program,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    account_type_bank: AccountType,
) -> PaymentPlan:
    household = HouseholdFactory(business_area=business_area, program=program, size=1)
    delivery_mechanism = DeliveryMechanismFactory(
        code="bank_transfer_for_invalid_wallet_test",
        account_type=account_type_bank,
    )
    DeliveryMechanismConfig.objects.create(
        fsp=fsp,
        delivery_mechanism=delivery_mechanism,
        required_fields=["number"],
    )
    payment_plan = PaymentPlanFactory(
        created_by=user,
        status=PaymentPlan.Status.DRAFT,
        business_area=business_area,
        program_cycle=cycle,
        delivery_mechanism=delivery_mechanism,
        financial_service_provider=fsp,
    )
    TargetingCriteriaRuleFactory(
        household_ids=household.unicef_id,
        payment_plan=payment_plan,
    )
    return payment_plan


@pytest.fixture
def payment_plan_base(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_LOCKED,
        delivery_mechanism=dm_transfer_to_account,
        financial_service_provider=fsp,
    )


@pytest.fixture
def approver() -> User:
    return UserFactory(
        first_name="Jan", last_name="Kowalski", email="jan.kowalski@example.com", job_title="Stored Title"
    )


@pytest.fixture
def ad_user_lookup(settings: Any) -> Generator[Any, None, None]:
    settings.AZURE_CLIENT_ID = "client-id"
    settings.AZURE_CLIENT_SECRET = "client-secret"
    with requests_mock_lib.Mocker() as adapter:
        adapter.post(settings.AZURE_TOKEN_URL, json={"access_token": "token"})
        yield adapter.get(
            "https://graph.microsoft.com/v1.0/users/", json={"value": [{"jobTitle": "Programme Officer"}]}
        )


@pytest.fixture
def ad_token_failure(settings: Any) -> Generator[requests_mock_lib.Mocker, None, None]:
    settings.AZURE_CLIENT_ID = "client-id"
    settings.AZURE_CLIENT_SECRET = "client-secret"
    with requests_mock_lib.Mocker() as adapter:
        adapter.post(settings.AZURE_TOKEN_URL, status_code=500, text="fail")
        yield adapter


@pytest.fixture
def locked_fsp_payment_plan(approver: User, business_area: Any, cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        created_by=approver,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED_FSP,
    )


@pytest.fixture
def payment_plan_tp_open(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
        delivery_mechanism=dm_transfer_to_account,
        financial_service_provider=fsp,
    )


@pytest.fixture
def acceptance_payment_plan(
    request: pytest.FixtureRequest, approver: User, business_area: Any, cycle: ProgramCycle
) -> PaymentPlan:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=approver,
        business_area=business_area,
        status=request.param,
    )
    ApprovalProcessFactory(payment_plan=payment_plan)
    return payment_plan


@pytest.fixture
def in_approval_payment_plan(approver: User, business_area: Any, cycle: ProgramCycle) -> PaymentPlan:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=approver,
        business_area=business_area,
        status=PaymentPlan.Status.IN_APPROVAL,
    )
    ApprovalProcessFactory(payment_plan=payment_plan)
    return payment_plan


@pytest.fixture
def in_authorization_payment_plan(approver: User, business_area: Any, cycle: ProgramCycle) -> PaymentPlan:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=approver,
        business_area=business_area,
        status=PaymentPlan.Status.IN_AUTHORIZATION,
    )
    ApprovalProcessFactory(payment_plan=payment_plan)
    return payment_plan


@pytest.fixture
def payment_plan_in_status(user: User, business_area: Any, cycle: ProgramCycle, pp_status: str) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=pp_status,
    )


@pytest.fixture
def ready_for_closure_payment_plan(business_area: Any, cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.READY_FOR_CLOSURE,
    )


@pytest.fixture
def group_in_other_cycle(program: Program) -> Any:
    return PaymentPlanGroupFactory(cycle=ProgramCycleFactory(program=program))


def test_delete_tp_open(payment_plan_base: PaymentPlan) -> None:
    payment_plan_base.status = PaymentPlan.Status.TP_OPEN
    payment_plan_base.save()

    pp = PaymentPlanService(payment_plan=payment_plan_base).delete()

    assert pp.is_removed is True
    assert pp.status == PaymentPlan.Status.TP_OPEN


def test_delete_open(payment_plan_base: PaymentPlan) -> None:
    payment_plan_base.status = PaymentPlan.Status.OPEN
    payment_plan_base.save()

    pp = PaymentPlanService(payment_plan=payment_plan_base).delete()

    assert pp.is_removed is False
    assert pp.status == PaymentPlan.Status.DRAFT


def test_delete_locked(payment_plan_base: PaymentPlan) -> None:
    payment_plan_base.status = PaymentPlan.Status.LOCKED
    payment_plan_base.save()

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan=payment_plan_base).delete()

    assert error.value.detail[0] == "Deletion is only allowed when the status is 'Open'"


def test_delete_when_its_one_pp_in_cycle(payment_plan_base: PaymentPlan) -> None:
    payment_plan_base.status = PaymentPlan.Status.OPEN
    payment_plan_base.save()
    assert payment_plan_base.program_cycle.status == ProgramCycle.ACTIVE

    pp = PaymentPlanService(payment_plan=payment_plan_base).delete()

    assert pp.is_removed is False
    assert pp.status == PaymentPlan.Status.DRAFT
    payment_plan_base.program_cycle.refresh_from_db()
    assert payment_plan_base.program_cycle.status == ProgramCycle.DRAFT


def test_delete_when_its_two_pp_in_cycle(user: User, business_area: Any) -> None:
    program = ProgramFactory(status=Program.ACTIVE, business_area=business_area, cycle=False)
    program_cycle = ProgramCycleFactory(status=ProgramCycle.ACTIVE, program=program)
    pp_1 = PaymentPlanFactory(
        status=PaymentPlan.Status.OPEN,
        program_cycle=program_cycle,
        created_by=user,
        business_area=business_area,
    )
    PaymentPlanFactory(
        status=PaymentPlan.Status.OPEN,
        program_cycle=program_cycle,
        created_by=user,
        business_area=business_area,
    )

    assert pp_1.program_cycle.status == ProgramCycle.ACTIVE

    pp_1 = PaymentPlanService(payment_plan=pp_1).delete()

    assert pp_1.is_removed is False
    assert pp_1.status == PaymentPlan.Status.DRAFT
    program_cycle.refresh_from_db()
    assert program_cycle.status == ProgramCycle.ACTIVE


@freeze_time("2020-10-10")
def test_create_validation_errors(user: User, business_area: Any) -> None:
    program = ProgramFactory(
        status=Program.ACTIVE,
        business_area=business_area,
        start_date=timezone.datetime(2019, 10, 12, tzinfo=UTC).date(),
        end_date=timezone.datetime(2099, 12, 10, tzinfo=UTC).date(),
        cycle=False,
    )
    program_cycle = ProgramCycleFactory(
        program=program,
        start_date=timezone.datetime(2021, 10, 10, tzinfo=UTC).date(),
        end_date=timezone.datetime(2021, 12, 10, tzinfo=UTC).date(),
        status=ProgramCycle.ACTIVE,
    )
    household = HouseholdFactory(business_area=business_area, program=program)
    household.size = 1
    household.save(update_fields=["size"])
    create_input_data = {
        "program_cycle_id": str(program_cycle.id),
        "name": "TEST_123",
        "flag_exclude_if_active_adjudication_ticket": False,
        "flag_exclude_if_on_sanction_list": False,
        "rules": [
            {
                "household_filters_blocks": [],
                "household_ids": f"{household.unicef_id}",
                "individual_ids": "",
                "individuals_filters_blocks": [],
            }
        ],
    }

    PaymentPlanFactory(
        program_cycle=program_cycle,
        name="TEST_123",
        created_by=user,
        business_area=business_area,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService.create(
            input_data=create_input_data,
            user=user,
            program=program,
        )
    assert error.value.detail[0] == f"Target Population with name: TEST_123 and program: {program.name} already exists."

    program.status = Program.FINISHED
    program.save()
    program.refresh_from_db()
    with pytest.raises(ValidationError) as error:
        PaymentPlanService.create(
            input_data=create_input_data,
            user=user,
            program=program,
        )
    assert error.value.detail[0] == "Impossible to create Target Population for Programme within not Active status"

    program_cycle.status = ProgramCycle.FINISHED
    program_cycle.save()
    with pytest.raises(ValidationError) as error:
        PaymentPlanService.create(
            input_data=create_input_data,
            user=user,
            program=program,
        )
    assert error.value.detail[0] == "Impossible to create Target Population for Programme Cycle within Finished status"

    program_cycle.status = ProgramCycle.ACTIVE
    program_cycle.save()
    program.status = Program.ACTIVE
    program.save()

    purpose = PaymentPlanPurposeFactory()
    program.payment_plan_purposes.add(purpose)
    create_input_data["name"] = "TEST"
    create_input_data["payment_plan_group_id"] = PaymentPlanGroupFactory(cycle=program_cycle).id
    create_input_data["payment_plan_purposes"] = [purpose]
    pp = PaymentPlanService.create(
        input_data=create_input_data,
        user=user,
        program=program,
    )
    pp.status = PaymentPlan.Status.TP_OPEN
    pp.save()

    currency_usd = CurrencyFactory(code="USD", name="United States Dollar")
    open_input_data = {
        "dispersion_start_date": parse_date("2020-09-10"),
        "dispersion_end_date": parse_date("2020-09-11"),
        "currency": currency_usd,
    }
    with pytest.raises(TransitionNotAllowed) as error:
        PaymentPlanService(payment_plan=pp).open(input_data=open_input_data)
    assert str(error.value) == 'Status_Open :: no transition from "TP_OPEN"'

    pp.status = PaymentPlan.Status.DRAFT
    pp.save()
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan=pp).open(input_data=open_input_data)
    assert (
        error.value.detail[0] == f"Dispersion End Date [{open_input_data['dispersion_end_date']}] cannot be a past date"
    )

    open_input_data["dispersion_end_date"] = parse_date("2020-11-11")
    pp.refresh_from_db()
    assert pp.status == PaymentPlan.Status.DRAFT

    pp = PaymentPlanService(payment_plan=pp).open(input_data=open_input_data)
    pp.refresh_from_db()

    assert pp.status == PaymentPlan.Status.OPEN


@freeze_time("2020-10-10")
@mock.patch("hope.models.payment_plan.PaymentPlan.get_exchange_rate", return_value=2.0)
def test_create(
    get_exchange_rate_mock: Any,
    user: User,
    business_area: Any,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
    account_type_bank: AccountType,
    django_assert_num_queries: Any,
    django_capture_on_commit_callbacks: Any,
) -> None:
    program = ProgramFactory(
        status=Program.ACTIVE,
        business_area=business_area,
        start_date=timezone.datetime(2000, 9, 10, tzinfo=UTC).date(),
        end_date=timezone.datetime(2099, 10, 10, tzinfo=UTC).date(),
    )
    program_cycle = program.cycles.first()
    payment_plan_group = PaymentPlanGroupFactory(cycle=program_cycle)

    hh1 = HouseholdFactory(program=program, business_area=business_area)
    hh2 = HouseholdFactory(program=program, business_area=business_area)
    hoh1 = hh1.head_of_household
    AccountFactory(
        individual=hoh1,
        account_type=account_type_bank,
    )
    AccountFactory(
        individual=hoh1,
        account_type=account_type_bank,
    )
    IndividualFactory.create_batch(
        4,
        household=hh1,
        business_area=business_area,
        program=program,
        registration_data_import=hh1.registration_data_import,
    )

    purpose = PaymentPlanPurposeFactory()
    program.payment_plan_purposes.add(purpose)
    input_data = {
        "business_area_slug": "afghanistan",
        "name": "paymentPlanName",
        "program_cycle_id": program_cycle.id,
        "payment_plan_group_id": payment_plan_group.id,
        "flag_exclude_if_active_adjudication_ticket": False,
        "flag_exclude_if_on_sanction_list": False,
        "rules": [
            {
                "household_filters_blocks": [],
                "household_ids": f"{hh1.unicef_id}, {hh2.unicef_id}",
                "individual_ids": "",
                "individuals_filters_blocks": [],
            }
        ],
        "fsp_id": fsp.id,
        "delivery_mechanism_code": dm_transfer_to_account.code,
        "payment_plan_purposes": [purpose],
    }

    with mock.patch("hope.apps.payment.services.payment_plan_services.transaction") as mock_transaction:
        with django_assert_num_queries(26):
            pp = PaymentPlanService.create(
                input_data=input_data,
                user=user,
                program=program,
            )
        assert mock_transaction.on_commit.call_count == 1

    assert pp.status == PaymentPlan.Status.TP_OPEN
    assert pp.total_households_count == 0
    assert pp.total_individuals_count == 0
    assert pp.payment_items.count() == 0

    with django_capture_on_commit_callbacks(execute=True):
        prepare_payment_plan_async_task(pp)

    pp.refresh_from_db()
    assert pp.status == PaymentPlan.Status.TP_OPEN
    assert pp.build_status == PaymentPlan.BuildStatus.BUILD_STATUS_OK
    assert pp.total_households_count == 2
    assert pp.total_individuals_count == 6
    assert pp.payment_items.count() == 2


@pytest.fixture
def draft_payment_plan(payment_plan_base: PaymentPlan) -> PaymentPlan:
    payment_plan_base.status = PaymentPlan.Status.DRAFT
    payment_plan_base.exchange_rate = None
    payment_plan_base.save(update_fields=["status", "exchange_rate"])
    return payment_plan_base


@pytest.fixture
def unore_unavailable(request: pytest.FixtureRequest, settings: Any) -> Generator[requests_mock_lib.Mocker, None, None]:
    settings.USE_DUMMY_EXCHANGE_RATES = False
    settings.EXCHANGE_RATES_API_KEY = "TEST_API_KEY"
    settings.EXCHANGE_RATE_CACHE_EXPIRY = 60 * 60 * 24
    with requests_mock_lib.Mocker() as adapter:
        adapter.get(settings.EXCHANGE_RATES_API_URL, status_code=request.param)
        yield adapter


@freeze_time("2026-10-05")
@pytest.mark.parametrize(
    ("unore_unavailable", "expected_log_level"),
    [
        pytest.param(500, "WARNING", id="unore_server_error"),
        pytest.param(400, "ERROR", id="hope_bad_request"),
    ],
    indirect=["unore_unavailable"],
)
def test_open_arrange_unore_unavailable_and_cache_empty_act_open_assert_payment_plan_opened_without_exchange_rate(
    draft_payment_plan: PaymentPlan,
    unore_unavailable: requests_mock_lib.Mocker,
    expected_log_level: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    open_input_data = {
        "dispersion_start_date": parse_date("2026-10-05"),
        "dispersion_end_date": parse_date("2026-10-31"),
        "currency": CurrencyFactory(code="SDG", name="Sudanese pound"),
    }

    with caplog.at_level(logging.WARNING, logger="hope.apps.payment.services.payment_plan_services"):
        PaymentPlanService(payment_plan=draft_payment_plan).open(input_data=open_input_data)

    draft_payment_plan.refresh_from_db()
    assert unore_unavailable.called is True
    assert draft_payment_plan.status == PaymentPlan.Status.OPEN
    assert draft_payment_plan.exchange_rate is None
    assert caplog.records[-1].name == "hope.apps.payment.services.payment_plan_services"
    assert caplog.records[-1].levelname == expected_log_level


def test_create_raises_when_payment_plan_group_belongs_to_different_cycle(user: User, business_area: Any) -> None:
    program = ProgramFactory(status=Program.ACTIVE, business_area=business_area)
    program_cycle = ProgramCycleFactory(program=program)
    other_cycle = ProgramCycleFactory(program=program)
    group_from_other_cycle = PaymentPlanGroupFactory(cycle=other_cycle)

    input_data = {
        "business_area_slug": business_area.slug,
        "name": "Test TP",
        "program_cycle_id": program_cycle.id,
        "payment_plan_group_id": group_from_other_cycle.id,
        "flag_exclude_if_active_adjudication_ticket": False,
        "flag_exclude_if_on_sanction_list": False,
        "rules": [],
    }

    with pytest.raises(ValidationError) as error:
        PaymentPlanService.create(input_data=input_data, user=user, program=program)
    assert error.value.detail[0] == "Payment Plan Group does not exist in the given Programme Cycle."


def test_create_raises_when_payment_plan_group_does_not_exist(user: User, business_area: Any) -> None:
    program = ProgramFactory(status=Program.ACTIVE, business_area=business_area)
    program_cycle = ProgramCycleFactory(program=program)

    input_data = {
        "business_area_slug": business_area.slug,
        "name": "Test TP",
        "program_cycle_id": program_cycle.id,
        "payment_plan_group_id": uuid.uuid4(),
        "flag_exclude_if_active_adjudication_ticket": False,
        "flag_exclude_if_on_sanction_list": False,
        "rules": [],
    }

    with pytest.raises(ValidationError) as error:
        PaymentPlanService.create(input_data=input_data, user=user, program=program)
    assert error.value.detail[0] == "Payment Plan Group does not exist in the given Programme Cycle."


@freeze_time("2020-10-10")
@mock.patch("hope.models.payment_plan.PaymentPlan.get_exchange_rate", return_value=2.0)
def test_update_validation_errors(get_exchange_rate_mock: Any, payment_plan_base: PaymentPlan) -> None:
    payment_plan_base.status = PaymentPlan.Status.LOCKED
    payment_plan_base.save()

    input_data = {
        "dispersion_start_date": parse_date("2020-09-10"),
        "dispersion_end_date": parse_date("2020-09-11"),
        "currency": CurrencyFactory(code="USD", name="United States Dollar"),
    }

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan=payment_plan_base).update(input_data=input_data)
    assert error.value.detail[0] == "Not Allow edit Payment Plan within status LOCKED"

    payment_plan_base.status = PaymentPlan.Status.OPEN
    payment_plan_base.save()

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan=payment_plan_base).update(input_data=input_data)
    assert error.value.detail[0] == f"Dispersion End Date [{input_data['dispersion_end_date']}] cannot be a past date"


@freeze_time("2023-10-10")
@mock.patch("hope.models.payment_plan.PaymentPlan.get_exchange_rate", return_value=2.0)
def test_create_follow_up_pp(
    get_exchange_rate_mock: Any,
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    django_assert_num_queries: Any,
    django_capture_on_commit_callbacks: Any,
) -> None:
    pp = PaymentPlanFactory(
        total_households_count=1,
        created_by=user,
        business_area=business_area,
        program_cycle=cycle,
        name="Test Payment Plan",
    )
    program = pp.program_cycle.program
    purpose = pp.payment_plan_purposes.first()
    payments = []
    for _ in range(5):
        hh = HouseholdFactory(program=program, business_area=business_area)
        IndividualFactory.create_batch(
            2,
            household=hh,
            business_area=business_area,
            program=program,
            registration_data_import=hh.registration_data_import,
        )
        payment = PaymentFactory(
            parent=pp,
            household=hh,
            status=Payment.STATUS_DISTRIBUTION_SUCCESS,
        )
        payments.append(payment)

    dispersion_start_date = pp.dispersion_start_date + timedelta(days=1)
    dispersion_end_date = pp.dispersion_end_date + timedelta(days=1)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(pp).create_follow_up(user, dispersion_start_date, dispersion_end_date)
    assert error.value.detail[0] == "Cannot create a follow-up for a payment plan with no unsuccessful payments"

    for payment, status in zip(payments[:4], Payment.FAILED_STATUSES, strict=True):
        payment.status = status
        payment.save()

    payments[4].household.withdrawn = True
    payments[4].household.save()

    p_error = payments[0]
    p_not_distributed = payments[1]
    p_force_failed = payments[2]
    p_manually_cancelled = payments[3]

    with django_assert_num_queries(11):
        follow_up_pp = PaymentPlanService(pp).create_follow_up(user, dispersion_start_date, dispersion_end_date)

    follow_up_pp.refresh_from_db()
    assert follow_up_pp.status == PaymentPlan.Status.OPEN
    assert follow_up_pp.program == pp.program
    assert follow_up_pp.program_cycle == pp.program_cycle
    assert follow_up_pp.business_area == pp.business_area
    assert follow_up_pp.created_by == user
    assert follow_up_pp.currency == pp.currency
    assert follow_up_pp.dispersion_start_date == dispersion_start_date
    assert follow_up_pp.dispersion_end_date == dispersion_end_date
    assert follow_up_pp.program_cycle.start_date == pp.program_cycle.start_date
    assert follow_up_pp.program_cycle.end_date == pp.program_cycle.end_date
    assert follow_up_pp.total_households_count == 0
    assert follow_up_pp.total_individuals_count == 0
    assert follow_up_pp.payment_items.count() == 0
    assert follow_up_pp.payment_plan_group == pp.payment_plan_group
    assert list(follow_up_pp.payment_plan_purposes.values_list("pk", flat=True)) == [purpose.pk]

    assert pp.child_plans.count() == 1

    with django_capture_on_commit_callbacks(execute=True):
        prepare_child_payment_plan_async_task(follow_up_pp)
    follow_up_pp.refresh_from_db()

    assert follow_up_pp.status == PaymentPlan.Status.OPEN
    assert follow_up_pp.build_status == PaymentPlan.BuildStatus.BUILD_STATUS_OK

    assert follow_up_pp.payment_items.count() == 4
    assert {
        p_error.id,
        p_not_distributed.id,
        p_force_failed.id,
        p_manually_cancelled.id,
    } == set(follow_up_pp.payment_items.values_list("source_payment_id", flat=True))

    follow_up_payment = follow_up_pp.payment_items.first()
    assert follow_up_payment.status == Payment.STATUS_PENDING
    assert follow_up_payment.parent == follow_up_pp
    assert follow_up_payment.source_payment is not None
    assert follow_up_payment.is_follow_up is True
    assert follow_up_payment.business_area == follow_up_payment.source_payment.business_area
    assert follow_up_payment.household == follow_up_payment.source_payment.household
    assert follow_up_payment.head_of_household == follow_up_payment.source_payment.head_of_household
    assert follow_up_payment.collector == follow_up_payment.source_payment.collector
    assert follow_up_payment.currency == follow_up_payment.source_payment.currency

    follow_up_payment.excluded = True
    follow_up_payment.save()

    with django_assert_num_queries(11):
        follow_up_pp_2 = PaymentPlanService(pp).create_follow_up(user, dispersion_start_date, dispersion_end_date)

    assert pp.child_plans.count() == 2

    with django_assert_num_queries(66):
        with django_capture_on_commit_callbacks(execute=True):
            prepare_child_payment_plan_async_task(follow_up_pp_2)

    assert follow_up_pp_2.payment_items.count() == 1
    assert {follow_up_payment.source_payment.id} == set(
        follow_up_pp_2.payment_items.values_list("source_payment_id", flat=True)
    )


def test_create_follow_up_pp_from_follow_up_validation(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.FINISHED,
        plan_type=PaymentPlan.PlanType.FOLLOW_UP,
    )
    dispersion_start_date = payment_plan.dispersion_start_date + timedelta(days=1)
    dispersion_end_date = payment_plan.dispersion_end_date + timedelta(days=1)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).create_follow_up(user, dispersion_start_date, dispersion_end_date)

    assert error.value.detail[0] == "Cannot create a follow-up of a follow-up Payment Plan"


@pytest.mark.parametrize(
    ("plan_type", "method_name", "expected_kwargs"),
    [
        (PaymentPlan.PlanType.FOLLOW_UP, "create_follow_up", {}),
        (PaymentPlan.PlanType.TOP_UP, "create_top_up", {"fixed_amount": None, "amounts": None}),
        (PaymentPlan.PlanType.TOP_UP_AMENDMENT, "create_top_up_amendment", {"fixed_amount": None, "amounts": None}),
    ],
)
def test_create_child_plan_arrange_supported_type_act_dispatch_assert_expected_service_method_called(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    plan_type: str,
    method_name: str,
    expected_kwargs: dict,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
    )
    expected_child_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        plan_type=plan_type,
    )
    dispersion_start_date = payment_plan.dispersion_start_date + timedelta(days=1)
    dispersion_end_date = payment_plan.dispersion_end_date + timedelta(days=1)

    with mock.patch.object(PaymentPlanService, method_name, return_value=expected_child_plan) as service_method:
        result = PaymentPlanService(payment_plan).create_child_plan(
            plan_type=plan_type,
            user=user,
            dispersion_start_date=dispersion_start_date,
            dispersion_end_date=dispersion_end_date,
        )

    assert result == expected_child_plan
    service_method.assert_called_once_with(user, dispersion_start_date, dispersion_end_date, **expected_kwargs)


def test_create_child_plan_arrange_unsupported_type_act_dispatch_assert_validation_error(
    user: User, business_area: Any, cycle: ProgramCycle
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
    )
    dispersion_start_date = payment_plan.dispersion_start_date + timedelta(days=1)
    dispersion_end_date = payment_plan.dispersion_end_date + timedelta(days=1)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).create_child_plan(
            plan_type=PaymentPlan.PlanType.REGULAR,
            user=user,
            dispersion_start_date=dispersion_start_date,
            dispersion_end_date=dispersion_end_date,
        )

    assert str(error.value.detail[0]) == "Unsupported child payment plan type: REGULAR"


@pytest.mark.parametrize(
    ("plan_type", "method_name", "expected_kwargs"),
    [
        (PaymentPlan.PlanType.FOLLOW_UP, "create_follow_up_payments", {}),
        (PaymentPlan.PlanType.TOP_UP, "create_funded_child_payments", {"amounts": None, "fixed_amount": None}),
        (
            PaymentPlan.PlanType.TOP_UP_AMENDMENT,
            "create_funded_child_payments",
            {"amounts": None, "fixed_amount": None},
        ),
    ],
)
def test_create_child_plan_payments_arrange_supported_type_act_dispatch_assert_expected_service_method_called(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    plan_type: str,
    method_name: str,
    expected_kwargs: dict,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        plan_type=plan_type,
    )

    with mock.patch.object(PaymentPlanService, method_name) as service_method:
        PaymentPlanService(payment_plan).create_child_plan_payments()

    service_method.assert_called_once_with(**expected_kwargs)


def test_create_child_plan_payments_arrange_unsupported_type_act_dispatch_assert_validation_error(
    user: User, business_area: Any, cycle: ProgramCycle
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        plan_type=PaymentPlan.PlanType.REGULAR,
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).create_child_plan_payments()

    assert str(error.value.detail[0]) == "Unsupported child payment plan type: REGULAR"


def test_update_follow_up_dates_and_not_currency(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.OPEN,
        plan_type=PaymentPlan.PlanType.FOLLOW_UP,
        currency=CurrencyFactory(code="PLN", name="Polish Zloty"),
    )
    dispersion_start_date = payment_plan.dispersion_start_date + timedelta(days=1)
    dispersion_end_date = payment_plan.dispersion_end_date + timedelta(days=1)
    payment_plan = PaymentPlanService(payment_plan).update(
        {
            "dispersion_start_date": dispersion_start_date,
            "dispersion_end_date": dispersion_end_date,
            "currency": CurrencyFactory(code="UAH", name="Ukrainian Hryvnia"),
        }
    )
    assert payment_plan.currency.code == "PLN"
    assert payment_plan.dispersion_start_date == dispersion_start_date
    assert payment_plan.dispersion_end_date == dispersion_end_date


@freeze_time("2023-10-10")
@mock.patch("hope.models.payment_plan.PaymentPlan.get_exchange_rate", return_value=2.0)
@patch("hope.models.payment_plan_split.PaymentPlanSplit.MIN_NO_OF_PAYMENTS_IN_CHUNK")
def test_split(
    min_no_of_payments_in_chunk_mock: Any,
    get_exchange_rate_mock: Any,
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    django_assert_num_queries: Any,
) -> None:
    min_no_of_payments_in_chunk_mock.__get__ = mock.Mock(return_value=2)

    pp = PaymentPlanFactory(created_by=user, business_area=business_area, program_cycle=cycle)

    with pytest.raises(ValidationError, match="No payments to split"):
        PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.BY_COLLECTOR)

    payments = []
    collector = IndividualFactory(household=None, business_area=business_area, program=cycle.program)
    for _ in range(3):
        hh = HouseholdFactory(business_area=business_area, program=cycle.program)
        IndividualFactory.create_batch(
            2,
            household=hh,
            business_area=business_area,
            program=cycle.program,
            registration_data_import=hh.registration_data_import,
        )
        payment = PaymentFactory(
            parent=pp,
            household=hh,
            status=Payment.STATUS_DISTRIBUTION_SUCCESS,
            collector=collector,
        )
        payments.append(payment)

    country = CountryFactory()
    admin_type_1 = AreaTypeFactory(country=country, area_level=1)
    admin_type_2 = AreaTypeFactory(country=country, area_level=2, parent=admin_type_1)
    area2 = AreaFactory(parent=None, p_code="AF01", area_type=admin_type_2)
    for _ in range(4):
        collector = IndividualFactory(household=None, business_area=business_area, program=cycle.program)
        hh = HouseholdFactory(admin2=area2, business_area=business_area, program=cycle.program)
        IndividualFactory.create_batch(
            2,
            household=hh,
            business_area=business_area,
            program=cycle.program,
            registration_data_import=hh.registration_data_import,
        )
        payment = PaymentFactory(
            parent=pp,
            household=hh,
            status=Payment.STATUS_DISTRIBUTION_SUCCESS,
            collector=collector,
        )
        payments.append(payment)

    for _ in range(5):
        collector = IndividualFactory(household=None, business_area=business_area, program=cycle.program)
        hh = HouseholdFactory(business_area=business_area, program=cycle.program)
        IndividualFactory.create_batch(
            2,
            household=hh,
            business_area=business_area,
            program=cycle.program,
            registration_data_import=hh.registration_data_import,
        )
        payment = PaymentFactory(
            parent=pp,
            household=hh,
            status=Payment.STATUS_DISTRIBUTION_SUCCESS,
            collector=collector,
        )
        payments.append(payment)

    with pytest.raises(ValidationError, match="Payments Number is required for split by records"):
        PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.BY_RECORDS, chunks_no=None)

    with pytest.raises(ValidationError, match="Payment Parts number should be between 2 and total number of payments"):
        PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.BY_RECORDS, chunks_no=669)

    with mock.patch("hope.apps.payment.services.payment_plan_services.PaymentPlanSplit.MAX_CHUNKS") as max_chunks_patch:
        max_chunks_patch.__get__ = mock.Mock(return_value=2)
        with pytest.raises(ValidationError, match="Too many Payment Parts to split: 6, maximum is 2"):
            PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.BY_RECORDS, chunks_no=2)

    with django_assert_num_queries(26):
        PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.BY_COLLECTOR)
    unique_collectors_count = pp.eligible_payments.values_list("collector", flat=True).distinct().count()
    assert unique_collectors_count == 10
    pp_splits = pp.splits.all().order_by("order")

    assert pp_splits.count() == unique_collectors_count
    assert pp_splits[0].split_type == PaymentPlanSplit.SplitType.BY_COLLECTOR
    split_payment_counts = sorted([s.split_payment_items.count() for s in pp_splits], reverse=True)
    assert split_payment_counts == [3, 1, 1, 1, 1, 1, 1, 1, 1, 1]

    with django_assert_num_queries(16):
        PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.BY_RECORDS, chunks_no=5)
    pp_splits = pp.splits.all().order_by("order")
    assert pp_splits.count() == 3
    assert pp_splits[0].split_type == PaymentPlanSplit.SplitType.BY_RECORDS
    assert pp_splits[0].split_payment_items.count() == 5
    assert pp_splits[1].split_payment_items.count() == 5
    assert pp_splits[2].split_payment_items.count() == 2

    with django_assert_num_queries(14):
        PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.BY_ADMIN_AREA2)
    unique_admin2_count = pp.eligible_payments.values_list("household__admin2", flat=True).distinct().count()
    assert unique_admin2_count == 2
    pp_splits = pp.splits.all().order_by("order")
    assert pp.splits.count() == unique_admin2_count
    assert pp_splits[0].split_type == PaymentPlanSplit.SplitType.BY_ADMIN_AREA2
    assert pp_splits[0].split_payment_items.count() == 4
    assert pp_splits[1].split_payment_items.count() == 8

    PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.NO_SPLIT)
    pp_splits = pp.splits.all().order_by("order")
    assert pp.splits.count() == 1
    assert pp_splits[0].split_type == PaymentPlanSplit.SplitType.NO_SPLIT
    assert pp_splits[0].split_payment_items.count() == 12


@freeze_time("2023-10-10")
@mock.patch("hope.models.payment_plan.PaymentPlan.get_exchange_rate", return_value=2.0)
def test_send_to_payment_gateway(
    get_exchange_rate_mock: Any,
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    dm_transfer_to_account: Any,
    django_capture_on_commit_callbacks: Any,
) -> None:
    pg_fsp = FinancialServiceProviderFactory(
        name="Western Union",
        communication_channel=FinancialServiceProvider.COMMUNICATION_CHANNEL_API,
        payment_gateway_id="123",
    )
    pg_fsp.delivery_mechanisms.add(dm_transfer_to_account)
    pp = PaymentPlanFactory(
        status=PaymentPlan.Status.ACCEPTED,
        created_by=user,
        business_area=business_area,
        program_cycle=cycle,
        financial_service_provider=pg_fsp,
        delivery_mechanism=dm_transfer_to_account,
    )
    flow = PaymentPlanFlow(pp)
    flow.background_action_status_send_to_payment_gateway()
    pp.save()

    with pytest.raises(ValidationError, match="Sending in progress"):
        PaymentPlanService(pp).send_to_payment_gateway()

    flow.background_action_status_none()
    pp.save()

    split = PaymentPlanSplitFactory(payment_plan=pp, sent_to_payment_gateway=True)

    with pytest.raises(ValidationError, match="Already sent to Payment Gateway"):
        PaymentPlanService(pp).send_to_payment_gateway()

    split.sent_to_payment_gateway = False
    split.save()
    with mock.patch("hope.apps.payment.services.payment_plan_services.send_to_payment_gateway_async_task") as mock_task:
        pps = PaymentPlanService(pp)
        pps.user = mock.MagicMock(pk="123")
        with django_capture_on_commit_callbacks(execute=True):
            pps.send_to_payment_gateway()
        mock_task.assert_called_once_with(pp, str(pps.user.pk))

    pp.refresh_from_db(fields=["background_action_status"])
    assert pp.background_action_status == PaymentPlan.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY


@freeze_time("2020-10-10")
def test_create_with_program_cycle_validation_error(user: User, business_area: Any) -> None:
    program = ProgramFactory(
        status=Program.ACTIVE,
        business_area=business_area,
        start_date=timezone.datetime(2000, 9, 10, tzinfo=UTC).date(),
        end_date=timezone.datetime(2099, 10, 10, tzinfo=UTC).date(),
        cycle=False,
    )
    cycle = ProgramCycleFactory(
        program=program,
        start_date=timezone.datetime(2021, 10, 10, tzinfo=UTC).date(),
        end_date=timezone.datetime(2021, 12, 10, tzinfo=UTC).date(),
        status=ProgramCycle.ACTIVE,
    )
    purpose = PaymentPlanPurposeFactory()
    program.payment_plan_purposes.add(purpose)
    input_data = {
        "business_area_slug": "afghanistan",
        "dispersion_start_date": parse_date("2020-11-11"),
        "dispersion_end_date": parse_date("2020-11-20"),
        "currency": "USD",
        "name": "TestName123",
        "program_cycle_id": str(cycle.id),
        "flag_exclude_if_active_adjudication_ticket": False,
        "flag_exclude_if_on_sanction_list": False,
        "rules": [
            {
                "household_filters_blocks": [],
                "household_ids": "",
                "individual_ids": "",
                "individuals_filters_blocks": [
                    {
                        "individual_block_filters": [
                            {
                                "comparison_method": "RANGE",
                                "arguments": [1, 99],
                                "field_name": "age_at_registration",
                                "flex_field_classification": "NOT_FLEX_FIELD",
                            },
                        ],
                    }
                ],
            }
        ],
        "payment_plan_purposes": [purpose],
    }

    cycle.status = ProgramCycle.FINISHED
    cycle.save()
    with pytest.raises(ValidationError) as error:
        PaymentPlanService.create(
            input_data=input_data,
            user=user,
            program=program,
        )
    assert error.value.detail[0] == "Impossible to create Target Population for Programme Cycle within Finished status"

    cycle.status = ProgramCycle.DRAFT
    cycle.end_date = None
    cycle.save()
    input_data["payment_plan_group_id"] = PaymentPlanGroupFactory(cycle=cycle).id
    PaymentPlanService.create(
        input_data=input_data,
        user=user,
        program=program,
    )
    cycle.refresh_from_db()
    assert cycle.status == ProgramCycle.DRAFT


@freeze_time("2022-12-12")
@mock.patch("hope.models.payment_plan.PaymentPlan.get_exchange_rate", return_value=2.0)
def test_full_rebuild(
    get_exchange_rate_mock: Any,
    user: User,
    business_area: Any,
    django_assert_num_queries: Any,
    django_capture_on_commit_callbacks: Any,
) -> None:
    program = ProgramFactory(
        status=Program.ACTIVE,
        business_area=business_area,
        start_date=timezone.datetime(2000, 9, 10, tzinfo=UTC).date(),
        end_date=timezone.datetime(2099, 10, 10, tzinfo=UTC).date(),
    )
    program_cycle = program.cycles.first()
    payment_plan_group = PaymentPlanGroupFactory(cycle=program_cycle)

    hh1 = HouseholdFactory(program=program, business_area=business_area)
    hh2 = HouseholdFactory(program=program, business_area=business_area)
    IndividualFactory.create_batch(
        4,
        household=hh1,
        business_area=business_area,
        program=program,
        registration_data_import=hh1.registration_data_import,
    )

    purpose = PaymentPlanPurposeFactory()
    program.payment_plan_purposes.add(purpose)
    input_data = {
        "business_area_slug": "afghanistan",
        "name": "paymentPlanName",
        "program_cycle_id": program_cycle.id,
        "payment_plan_group_id": payment_plan_group.id,
        "flag_exclude_if_active_adjudication_ticket": False,
        "flag_exclude_if_on_sanction_list": False,
        "rules": [
            {
                "household_filters_blocks": [],
                "household_ids": f"{hh1.unicef_id}, {hh2.unicef_id}",
                "individual_ids": "",
                "individuals_filters_blocks": [],
            }
        ],
        "payment_plan_purposes": [purpose],
    }
    with mock.patch("hope.apps.payment.services.payment_plan_services.transaction") as mock_transaction:
        with django_assert_num_queries(18):
            pp = PaymentPlanService.create(
                input_data=input_data,
                user=user,
                program=program,
            )
        assert mock_transaction.on_commit.call_count == 1

    assert pp.status == PaymentPlan.Status.TP_OPEN
    assert pp.total_households_count == 0
    assert pp.total_individuals_count == 0
    assert pp.payment_items.count() == 0

    with django_capture_on_commit_callbacks(execute=True):
        prepare_payment_plan_async_task(pp)

    pp.refresh_from_db()
    assert pp.status == PaymentPlan.Status.TP_OPEN
    assert pp.build_status == PaymentPlan.BuildStatus.BUILD_STATUS_OK
    assert pp.payment_items.count() == 2

    old_payment_ids = list(pp.payment_items.values_list("id", flat=True))
    old_payment_unicef_ids = list(pp.payment_items.values_list("unicef_id", flat=True))

    pp_service = PaymentPlanService(payment_plan=pp)
    pp_service.full_rebuild()

    pp.refresh_from_db()
    assert Payment.all_objects.filter(parent=pp).count() == 2

    new_payment_ids = list(pp.payment_items.values_list("id", flat=True))
    new_payment_unicef_ids = list(pp.payment_items.values_list("unicef_id", flat=True))

    for payment_id in new_payment_ids:
        assert payment_id not in old_payment_ids

    for payment_unicef_id in new_payment_unicef_ids:
        assert payment_unicef_id not in old_payment_unicef_ids


def test_get_approval_type_by_action_value_error(payment_plan_base: PaymentPlan) -> None:
    with pytest.raises(ValueError, match="Action cannot be None"):
        PaymentPlanService(payment_plan=payment_plan_base).get_approval_type_by_action()


def test_validate_action_not_implemented(payment_plan_base: PaymentPlan, user: User) -> None:
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan_base).execute_update_status_action(
            input_data={"action": "INVALID_ACTION"}, user=user
        )
    actions = [
        "TP_LOCK",
        "TP_UNLOCK",
        "TP_REBUILD",
        "DRAFT",
        "LOCK",
        "LOCK_FSP",
        "UNLOCK",
        "UNLOCK_FSP",
        "SEND_FOR_APPROVAL",
        "APPROVE",
        "AUTHORIZE",
        "REVIEW",
        "REJECT",
        "SEND_TO_PAYMENT_GATEWAY",
    ]
    assert error.value.detail[0] == f"Not Implemented Action: INVALID_ACTION. List of possible actions: {actions}"


def test_tp_lock_invalid_pp_status(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.DRAFT,
        build_status=PaymentPlan.BuildStatus.BUILD_STATUS_OK,
    )
    with pytest.raises(TransitionNotAllowed) as error:
        PaymentPlanService(payment_plan).tp_lock()
    assert str(error.value) == 'Status_Tp_Lock :: no transition from "DRAFT"'


def test_tp_lock_invalid_build_status(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
        build_status=PaymentPlan.BuildStatus.BUILD_STATUS_BUILDING,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).tp_lock()
    assert error.value.detail[0] == "Can only be locked when Build Status OK"


def test_tp_unlock(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.DRAFT,
    )
    with pytest.raises(TransitionNotAllowed) as error:
        PaymentPlanService(payment_plan).tp_unlock()
    assert str(error.value) == 'Status_Tp_Open :: no transition from "DRAFT"'

    payment_plan.status = PaymentPlan.Status.TP_LOCKED
    payment_plan.save()
    PaymentPlanService(payment_plan).tp_unlock()

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.TP_OPEN
    assert payment_plan.build_status == PaymentPlan.BuildStatus.BUILD_STATUS_PENDING


def test_tp_rebuild(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.DRAFT,
        build_status=PaymentPlan.BuildStatus.BUILD_STATUS_FAILED,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).tp_rebuild()
    assert error.value.detail[0] == "Can only Rebuild Population for Locked or Open Population status"

    payment_plan.status = PaymentPlan.Status.TP_LOCKED
    payment_plan.save()
    PaymentPlanService(payment_plan).tp_rebuild()

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.TP_LOCKED
    assert payment_plan.build_status == PaymentPlan.BuildStatus.BUILD_STATUS_PENDING


def test_draft_with_invalid_pp_status(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_LOCKED,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).draft()
    assert "Can only promote to Payment Plan if DM/FSP is chosen." in str(error.value)

    payment_plan.status = PaymentPlan.Status.DRAFT
    payment_plan.financial_service_provider = fsp
    payment_plan.save()

    with pytest.raises(TransitionNotAllowed) as error:
        PaymentPlanService(payment_plan).draft()
    assert str(error.value) == 'Status_Draft :: no transition from "DRAFT"'


def test_lock_if_no_valid_payments(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.OPEN,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).lock()
    assert error.value.detail[0] == "At least one valid Payment should exist in order to Lock the Payment Plan"


def test_lock_marks_pending_hard_conflict_not_eligible(
    lock_status_transition_context: dict[str, Any],
) -> None:
    hard_conflicted_payment = lock_status_transition_context["hard_conflicted_payment"]
    previous_status_date = hard_conflicted_payment.status_date

    PaymentPlanService(lock_status_transition_context["payment_plan"]).execute_update_status_action(
        {"action": PaymentPlan.Action.LOCK.value},
        lock_status_transition_context["user"],
    )

    hard_conflicted_payment.refresh_from_db()
    lock_status_transition_context["valid_payment"].refresh_from_db()
    assert hard_conflicted_payment.conflicted is True
    assert hard_conflicted_payment.status == Payment.STATUS_NOT_ELIGIBLE
    assert hard_conflicted_payment.status_date > previous_status_date
    payment_log = LogEntry.objects.get(object_id=hard_conflicted_payment.pk)
    assert payment_log.changes["status_date"] == {
        "from": str(previous_status_date),
        "to": str(hard_conflicted_payment.status_date),
    }
    assert lock_status_transition_context["valid_payment"].status == Payment.STATUS_PENDING


def test_unlock_only_restores_not_eligible_payment_without_remaining_cause(
    unlock_status_transition_context: dict[str, Any],
) -> None:
    previous_status_date = unlock_status_transition_context["restorable_payment"].status_date

    PaymentPlanService(unlock_status_transition_context["payment_plan"]).execute_update_status_action(
        {"action": PaymentPlan.Action.UNLOCK.value},
        unlock_status_transition_context["user"],
    )

    restorable_payment = unlock_status_transition_context["restorable_payment"]
    excluded_payment = unlock_status_transition_context["excluded_payment"]
    invalid_wallet_payment = unlock_status_transition_context["invalid_wallet_payment"]
    restorable_payment.refresh_from_db()
    excluded_payment.refresh_from_db()
    invalid_wallet_payment.refresh_from_db()
    assert restorable_payment.conflicted is False
    assert restorable_payment.status == Payment.STATUS_PENDING
    payment_log = LogEntry.objects.get(object_id=restorable_payment.pk)
    assert payment_log.changes["status_date"] == {
        "from": str(previous_status_date),
        "to": str(restorable_payment.status_date),
    }
    assert excluded_payment.conflicted is False
    assert excluded_payment.status == Payment.STATUS_NOT_ELIGIBLE
    assert invalid_wallet_payment.conflicted is False
    assert invalid_wallet_payment.status == Payment.STATUS_NOT_ELIGIBLE


def test_update_pp_validation_errors(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).update({"exclusion_reason": "ABC"})
    assert error.value.detail[0] == f"Not Allow edit targeting criteria within status {payment_plan.status}"

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).update({"vulnerability_score_min": "test_data"})
    assert (
        error.value.detail[0]
        == "You can only set vulnerability_score_min and vulnerability_score_max on Locked Population status"
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).update({"currency": "test_data"})
    assert error.value.detail[0] == f"Not Allow edit Payment Plan within status {payment_plan.status}"

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).update({"name": "test_data"})
    assert error.value.detail[0] == "Name can be changed only within Open status"

    payment_plan.status = PaymentPlan.Status.TP_OPEN
    payment_plan.save()
    PaymentPlanFactory(
        name="test_data",
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.DRAFT,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).update({"name": "test_data"})
    assert error.value.detail[0] == f"Name 'test_data' and program '{cycle.program.name}' already exists."

    finished_cycle = ProgramCycleFactory(program=cycle.program, status=ProgramCycle.FINISHED)
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).update({"program_cycle_id": str(finished_cycle.id)})
    assert error.value.detail[0] == "Not possible to assign Finished Program Cycle"


def test_rebuild_payment_plan_population(
    user: User, business_area: Any, cycle: ProgramCycle, django_capture_on_commit_callbacks: Any
) -> None:
    pp = PaymentPlanFactory(
        name="test_data",
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
    )

    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService.rebuild_payment_plan_population(
            rebuild_list=False,
            should_update_money_stats=True,
            vulnerability_filter=False,
            payment_plan=pp,
        )
        PaymentPlanService.rebuild_payment_plan_population(
            rebuild_list=True,
            should_update_money_stats=False,
            vulnerability_filter=False,
            payment_plan=pp,
        )
        PaymentPlanService.rebuild_payment_plan_population(
            rebuild_list=False,
            should_update_money_stats=False,
            vulnerability_filter=True,
            payment_plan=pp,
        )

    pp.refresh_from_db(fields=("build_status",))
    assert pp.build_status == PaymentPlan.BuildStatus.BUILD_STATUS_OK


@patch("hope.apps.payment.services.payment_plan_services.payment_plan_rebuild_stats_async_task")
@patch("hope.apps.payment.services.payment_plan_services.payment_plan_full_rebuild_async_task")
def test_rebuild_payment_plan_population_full_rebuild_with_money_stats_queues_both_tasks(
    mock_full_rebuild: mock.Mock,
    mock_rebuild_stats: mock.Mock,
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
) -> None:
    pp = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
    )

    PaymentPlanService.rebuild_payment_plan_population(
        rebuild_list=True,
        should_update_money_stats=True,
        vulnerability_filter=False,
        payment_plan=pp,
    )

    mock_full_rebuild.assert_called_once_with(pp)
    mock_rebuild_stats.assert_called_once_with(pp)


@patch("hope.apps.payment.celery_tasks.payment_plan_apply_steficon_hh_selection_async_task")
@patch("hope.apps.payment.services.payment_plan_services.payment_plan_full_rebuild_async_task")
def test_rebuild_payment_plan_population_full_rebuild_with_steficon_targeting_queues_steficon(
    mock_full_rebuild: mock.Mock,
    mock_apply_steficon: mock.Mock,
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
) -> None:
    pp = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
        steficon_rule_targeting=RuleCommitFactory(),
    )

    PaymentPlanService.rebuild_payment_plan_population(
        rebuild_list=True,
        should_update_money_stats=False,
        vulnerability_filter=True,
        payment_plan=pp,
    )

    mock_full_rebuild.assert_called_once_with(pp)
    mock_apply_steficon.assert_called_once_with(pp, str(pp.steficon_rule_targeting.rule_id), None)


def test_lock_fsp_validation(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED,
    )
    payment = PaymentFactory(
        parent=payment_plan,
        program=cycle.program,
        business_area_id=payment_plan.business_area_id,
        status=Payment.STATUS_PENDING,
        financial_service_provider=None,
        entitlement_quantity=None,
        entitlement_quantity_usd=None,
        delivered_quantity=None,
        delivered_quantity_usd=None,
    )

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).lock_fsp()
    assert error.value.detail[0] == "Payment Plan doesn't have FSP / DeliveryMechanism assigned."

    payment_plan.financial_service_provider = fsp
    payment_plan.delivery_mechanism = dm_transfer_to_account
    payment.save()

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).lock_fsp()
    assert error.value.detail[0] == "All Payments must have entitlement quantity set."

    payment.entitlement_quantity = 100
    payment.save()

    PaymentPlanService(payment_plan).lock_fsp()
    payment.refresh_from_db()
    assert payment.financial_service_provider == fsp


def test_lock_fsp_rejects_running_rule_engine(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED,
        financial_service_provider=fsp,
        delivery_mechanism=dm_transfer_to_account,
        background_action_status=PaymentPlan.BackgroundActionStatus.RULE_ENGINE_RUN,
    )

    with pytest.raises(ValidationError, match="Another background action is already in progress."):
        PaymentPlanService(payment_plan).lock_fsp()
    payment_plan.refresh_from_db(fields=("status",))
    assert payment_plan.status == PaymentPlan.Status.LOCKED


def test_unlock_fsp(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED_FSP,
    )

    PaymentPlanService(payment_plan).unlock_fsp()

    payment_plan.refresh_from_db(fields=("status",))
    assert payment_plan.status == PaymentPlan.Status.LOCKED


@pytest.fixture
def payment_plan_importing_fsp_extra_fields(user: User, business_area: Any, cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED_FSP,
        background_action_status=PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS,
    )


@pytest.fixture
def payment_plan_with_fsp_extra_fields_import_error(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.LOCKED_FSP,
        background_action_status=PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR,
    )


def test_unlock_fsp_rejects_active_fsp_extra_fields_import(
    payment_plan_importing_fsp_extra_fields: PaymentPlan,
) -> None:
    with pytest.raises(ValidationError, match="Another background action is already in progress."):
        PaymentPlanService(payment_plan_importing_fsp_extra_fields).unlock_fsp()


def test_send_for_approval_rejects_active_fsp_extra_fields_import(
    payment_plan_importing_fsp_extra_fields: PaymentPlan,
) -> None:
    with pytest.raises(ValidationError, match="Another background action is already in progress."):
        PaymentPlanService(payment_plan_importing_fsp_extra_fields).send_for_approval()


def test_unlock_fsp_allows_retryable_background_error(
    payment_plan_with_fsp_extra_fields_import_error: PaymentPlan,
) -> None:
    PaymentPlanService(payment_plan_with_fsp_extra_fields_import_error).unlock_fsp()

    assert payment_plan_with_fsp_extra_fields_import_error.status == PaymentPlan.Status.LOCKED
    assert payment_plan_with_fsp_extra_fields_import_error.background_action_status is None


def test_send_for_approval_allows_retryable_background_error(
    payment_plan_with_fsp_extra_fields_import_error: PaymentPlan,
    user: User,
    mocker: Any,
) -> None:
    notification_task = mocker.patch(
        "hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task"
    )

    PaymentPlanService(payment_plan_with_fsp_extra_fields_import_error).execute_update_status_action(
        {"action": PaymentPlan.Action.SEND_FOR_APPROVAL},
        user,
    )

    assert payment_plan_with_fsp_extra_fields_import_error.status == PaymentPlan.Status.IN_APPROVAL
    assert payment_plan_with_fsp_extra_fields_import_error.background_action_status is None
    notification_task.assert_called_once()


def test_update_pp_program_cycle(payment_plan_tp_open: PaymentPlan, program: Program) -> None:
    new_cycle = ProgramCycleFactory(program=program, title="New Cycle ABC")
    new_group = PaymentPlanGroupFactory(cycle=new_cycle)

    PaymentPlanService(payment_plan_tp_open).update(
        {"program_cycle_id": new_cycle.id, "payment_plan_group_id": new_group.id}
    )

    payment_plan_tp_open.refresh_from_db()
    assert payment_plan_tp_open.program_cycle.title == "New Cycle ABC"
    assert payment_plan_tp_open.payment_plan_group == new_group


def test_edit_cycle_requires_group_from_new_cycle(payment_plan_tp_open: PaymentPlan, program: Program) -> None:
    new_cycle = ProgramCycleFactory(program=program)
    new_group = PaymentPlanGroupFactory(cycle=new_cycle)

    PaymentPlanService(payment_plan_tp_open).update(
        {"program_cycle_id": new_cycle.id, "payment_plan_group_id": new_group.id}
    )

    payment_plan_tp_open.refresh_from_db()
    assert payment_plan_tp_open.program_cycle == new_cycle
    assert payment_plan_tp_open.payment_plan_group == new_group


def test_edit_cycle_rejects_group_from_old_cycle(payment_plan_tp_open: PaymentPlan, program: Program) -> None:
    old_group = payment_plan_tp_open.payment_plan_group
    new_cycle = ProgramCycleFactory(program=program)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan_tp_open).update(
            {"program_cycle_id": new_cycle.id, "payment_plan_group_id": old_group.id}
        )
    assert error.value.detail[0] == "Payment Plan Group does not exist in the given Programme Cycle."


def test_edit_cycle_rejects_missing_group(payment_plan_tp_open: PaymentPlan, program: Program) -> None:
    new_cycle = ProgramCycleFactory(program=program)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan_tp_open).update({"program_cycle_id": new_cycle.id})
    assert error.value.detail[0] == "Payment Plan Group is required when changing Programme Cycle."


@pytest.mark.parametrize(
    "pp_status",
    [
        pytest.param(PaymentPlan.Status.TP_LOCKED, id="tp-locked"),
        pytest.param(PaymentPlan.Status.OPEN, id="open"),
        pytest.param(PaymentPlan.Status.ACCEPTED, id="accepted"),
    ],
)
def test_edit_cycle_outside_tp_open_raises_and_keeps_cycle(
    pp_status: str,
    payment_plan_in_status: PaymentPlan,
    group_in_other_cycle: Any,
    cycle: ProgramCycle,
) -> None:
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan_in_status).update(
            {"program_cycle_id": group_in_other_cycle.cycle_id, "payment_plan_group_id": group_in_other_cycle.id}
        )

    assert error.value.detail[0] == "Programme Cycle can be changed only within Open status"
    payment_plan_in_status.refresh_from_db()
    assert payment_plan_in_status.program_cycle == cycle


def test_update_pp_vulnerability_score(payment_plan_base: PaymentPlan) -> None:
    PaymentPlanService(payment_plan_base).update(
        {
            "vulnerability_score_min": "11.229222",
            "vulnerability_score_max": "77.889777",
        }
    )
    payment_plan_base.refresh_from_db(fields=("vulnerability_score_min", "vulnerability_score_max"))
    assert payment_plan_base.vulnerability_score_min == Decimal("11.229")
    assert payment_plan_base.vulnerability_score_max == Decimal("77.890")


def test_update_pp_exclude_ids(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
    )
    PaymentPlanService(payment_plan).update({"excluded_ids": "IND-123", "exclusion_reason": "Test text"})
    payment_plan.refresh_from_db(fields=("excluded_ids", "exclusion_reason"))
    assert payment_plan.excluded_ids == "IND-123"
    assert payment_plan.exclusion_reason == "Test text"


def test_update_pp_currency(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    dm_transfer_to_account: Any,
    fsp: FinancialServiceProvider,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.OPEN,
        currency=CurrencyFactory(code="AMD", name="Armenian Dram"),
        delivery_mechanism=dm_transfer_to_account,
        financial_service_provider=fsp,
    )
    PaymentPlanService(payment_plan).update({"currency": CurrencyFactory(code="PLN", name="Polish Zloty")})
    payment_plan.refresh_from_db()
    assert payment_plan.currency.code == "PLN"


def test_update_pp_currency_validation(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    dm_transfer_to_digital_wallet: Any,
    fsp: FinancialServiceProvider,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.OPEN,
        currency=CurrencyFactory(code="USDC", name="USD Coin", is_crypto=True),
        delivery_mechanism=dm_transfer_to_digital_wallet,
        financial_service_provider=fsp,
    )
    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).update({"currency": CurrencyFactory(code="PLN", name="Polish Zloty")})
    assert (
        error.value.detail[0] == "For delivery mechanism Transfer to Digital Wallet only currency USDC can be assigned."
    )


def test_update_dispersion_end_date(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.OPEN,
        currency=CurrencyFactory(code="AMD", name="Armenian Dram"),
    )
    new_end_date = timezone.now().date() + timedelta(days=3)
    PaymentPlanService(payment_plan).update({"dispersion_end_date": new_end_date})
    payment_plan.refresh_from_db()
    assert payment_plan.dispersion_end_date == new_end_date


def test_update_pp_dm_fsp(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
    dm_transfer_to_digital_wallet: Any,
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        created_by=user,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
        currency=CurrencyFactory(code="AMD", name="Armenian Dram"),
        delivery_mechanism=None,
        financial_service_provider=None,
    )
    PaymentPlanService(payment_plan).update(
        {
            "fsp_id": str(fsp.id),
            "delivery_mechanism_code": dm_transfer_to_account.code,
        }
    )
    payment_plan.refresh_from_db()
    assert payment_plan.delivery_mechanism == dm_transfer_to_account
    assert payment_plan.financial_service_provider == fsp

    payment_plan.status = PaymentPlan.Status.OPEN
    payment_plan.save()

    PaymentPlanService(payment_plan).update(
        {
            "fsp_id": fsp.id,
            "delivery_mechanism_code": dm_transfer_to_digital_wallet.code,
        }
    )
    payment_plan.refresh_from_db()
    assert payment_plan.delivery_mechanism == dm_transfer_to_account
    assert payment_plan.financial_service_provider == fsp

    PaymentPlanService(payment_plan).update(
        {
            "fsp_id": None,
            "delivery_mechanism_code": None,
        }
    )
    payment_plan.refresh_from_db()
    assert payment_plan.delivery_mechanism == dm_transfer_to_account
    assert payment_plan.financial_service_provider == fsp


def test_export_xlsx(payment_plan_base: PaymentPlan, user: User, django_capture_on_commit_callbacks: Any) -> None:
    payment_plan_base.status = PaymentPlan.Status.LOCKED
    payment_plan_base.save()
    assert FileTemp.objects.all().count() == 0

    with django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(payment_plan_base).export_xlsx(str(user.pk))

    assert FileTemp.objects.all().count() == 1
    assert FileTemp.objects.first().object_id == str(payment_plan_base.pk)


def test_create_payments_integrity_error_handling(
    user: User,
    business_area: Any,
    program: Program,
    cycle: ProgramCycle,
    fsp: FinancialServiceProvider,
    dm_transfer_to_account: Any,
) -> None:
    household = HouseholdFactory(business_area=business_area, program=program)
    household.size = 1
    household.save(update_fields=["size"])
    payment_plan = PaymentPlanFactory(
        created_by=user,
        status=PaymentPlan.Status.DRAFT,
        business_area=business_area,
        program_cycle=cycle,
        delivery_mechanism=dm_transfer_to_account,
        financial_service_provider=fsp,
    )
    TargetingCriteriaRuleFactory(
        household_ids=f"{household.unicef_id}", payment_plan=payment_plan, alternative_collectors_ids="HH-1"
    )

    PaymentFactory(
        parent=payment_plan,
        program=program,
        business_area_id=payment_plan.business_area_id,
        status=Payment.STATUS_PENDING,
        household=household,
        collector=household.head_of_household,
    )

    hh_qs = program.households_with_payments_in_program
    assert hh_qs.count() == 1
    assert hh_qs.first().unicef_id == household.unicef_id

    with transaction.atomic():
        with pytest.raises(ValidationError, match="Duplicated Households in provided Targeting List") as error:
            PaymentPlanService.create_payments(payment_plan)
        assert isinstance(error.value.__cause__, IntegrityError)
        assert 'duplicate key value violates unique constraint "payment_plan_and_household"' in str(
            error.value.__cause__
        )

    with transaction.atomic():
        IndividualRoleInHousehold.objects.filter(household=household, role=ROLE_PRIMARY).delete()

        with pytest.raises(ValidationError) as error:
            PaymentPlanService.create_payments(payment_plan)
        assert f"Couldn't find a PRIMARY collector in {household.unicef_id}" in str(error.value)


def test_create_payments_marks_invalid_wallet_not_eligible(
    invalid_wallet_payment_plan: PaymentPlan,
) -> None:
    PaymentPlanService.create_payments(invalid_wallet_payment_plan)

    payment = invalid_wallet_payment_plan.payment_items.get()
    assert payment.has_valid_wallet is False
    assert payment.status == Payment.STATUS_NOT_ELIGIBLE


def test_create_payments_sets_plan_currency(invalid_wallet_payment_plan: PaymentPlan) -> None:
    invalid_wallet_payment_plan.currency = CurrencyFactory(code="AFN", name="Afghan afghani")
    invalid_wallet_payment_plan.save(update_fields=["currency"])

    PaymentPlanService.create_payments(invalid_wallet_payment_plan)

    payment = invalid_wallet_payment_plan.payment_items.get()
    assert payment.currency.code == "AFN"


def test_acceptance_process_validation_error(payment_plan_base: PaymentPlan) -> None:
    payment_plan_base.status = PaymentPlan.Status.OPEN
    payment_plan_base.save()

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan=payment_plan_base).acceptance_process()

    assert f"Approval Process object not found for PaymentPlan {payment_plan_base.id}" in str(error.value)


def test_update_rules_tp_open(payment_plan_base: PaymentPlan) -> None:
    payment_plan_base.status = PaymentPlan.Status.TP_OPEN
    payment_plan_base.save()
    input_data = {
        "rules": [
            {
                "individual_ids": "",
                "household_ids": "",
                "households_filters_blocks": [],
                "individuals_filters_blocks": [
                    {
                        "individual_block_filters": [
                            {
                                "comparison_method": "RANGE",
                                "arguments": [10, 20],
                                "field_name": "age",
                                "flex_field_classification": "NOT_FLEX_FIELD",
                            }
                        ]
                    }
                ],
            }
        ],
        "flag_exclude_if_on_sanction_list": True,
        "flag_exclude_if_active_adjudication_ticket": False,
    }
    PaymentPlanService(payment_plan_base).update(input_data)
    payment_plan_base.refresh_from_db()
    assert payment_plan_base.rules.count() == 1
    assert payment_plan_base.flag_exclude_if_on_sanction_list
    assert not payment_plan_base.flag_exclude_if_active_adjudication_ticket


@pytest.fixture
def tp_open_with_exclusion_flags(payment_plan_base: PaymentPlan) -> PaymentPlan:
    payment_plan_base.status = PaymentPlan.Status.TP_OPEN
    payment_plan_base.flag_exclude_if_on_sanction_list = True
    payment_plan_base.flag_exclude_if_active_adjudication_ticket = True
    payment_plan_base.save()
    return payment_plan_base


def test_update_rules_without_flags_keeps_exclusion_flags(tp_open_with_exclusion_flags: PaymentPlan) -> None:
    input_data = {
        "rules": [
            {
                "individual_ids": "",
                "household_ids": "",
                "households_filters_blocks": [
                    {
                        "comparison_method": "RANGE",
                        "arguments": [1, 11],
                        "field_name": "size",
                        "flex_field_classification": "NOT_FLEX_FIELD",
                    }
                ],
                "individuals_filters_blocks": [],
            }
        ],
    }

    PaymentPlanService(tp_open_with_exclusion_flags).update(input_data)

    tp_open_with_exclusion_flags.refresh_from_db()
    assert tp_open_with_exclusion_flags.flag_exclude_if_on_sanction_list is True
    assert tp_open_with_exclusion_flags.flag_exclude_if_active_adjudication_ticket is True


def test_send_reconciliation_overdue_emails() -> None:
    pp = PaymentPlanFactory(
        dispersion_start_date=now() - timedelta(days=10),
        dispersion_end_date=now(),
        status=PaymentPlan.Status.ACCEPTED,
    )
    pp.refresh_from_db()
    program = pp.program
    program.reconciliation_window_in_days = 10
    program.send_reconciliation_window_expiry_notifications = True
    program.save()

    PaymentFactory(parent=pp, status=Payment.STATUS_PENDING, delivered_quantity=None)
    assert pp.has_payments_reconciliation_overdue is True

    with mock.patch(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_reconciliation_overdue_email_async_task"
    ) as mock_task:
        PaymentPlanService.send_reconciliation_overdue_emails()
        mock_task.assert_called_once_with(pp)


def test_send_reconciliation_overdue_emails_skips_payment_plans_without_overdue_reconciliation() -> None:
    pp = PaymentPlanFactory(
        dispersion_start_date=now() - timedelta(days=10),
        dispersion_end_date=now(),
        status=PaymentPlan.Status.ACCEPTED,
    )
    pp.refresh_from_db()
    program = pp.program
    program.reconciliation_window_in_days = 10
    program.send_reconciliation_window_expiry_notifications = True
    program.save()

    PaymentFactory(parent=pp, status=Payment.STATUS_DISTRIBUTION_SUCCESS, delivered_quantity=1)
    assert pp.has_payments_reconciliation_overdue is False

    with mock.patch(
        "hope.apps.payment.services.payment_plan_services.send_payment_plan_reconciliation_overdue_email_async_task"
    ) as mock_task:
        PaymentPlanService.send_reconciliation_overdue_emails()
        mock_task.assert_not_called()


def test_send_reconciliation_overdue_email(business_area: Any) -> None:
    partner_unicef = PartnerFactory(name="UNICEF")
    partner_unicef_hq = PartnerFactory(name="UNICEF HQ", parent=partner_unicef)
    user = UserFactory(partner=partner_unicef_hq)
    role, _ = Role.objects.update_or_create(
        name="RECEIVE_PP_OVERDUE_EMAIL", defaults={"permissions": [Permissions.RECEIVE_PP_OVERDUE_EMAIL.value]}
    )
    RoleAssignment.objects.create(
        user=user,
        role=role,
        business_area=business_area,
    )

    program = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    cycle = ProgramCycleFactory(program=program)
    pp = PaymentPlanFactory(
        dispersion_start_date=now() - timedelta(days=10),
        dispersion_end_date=now(),
        status=PaymentPlan.Status.ACCEPTED,
        program_cycle=cycle,
    )
    pp.refresh_from_db()
    program = pp.program
    program.reconciliation_window_in_days = 10
    program.send_reconciliation_window_expiry_notifications = True
    program.save()

    with mock.patch.object(User, "email_user") as mock_email_user:
        with mock.patch("hope.apps.payment.services.payment_plan_services.render_to_string") as mock_render_to_string:
            PaymentPlanService(pp).send_reconciliation_overdue_email_for_pp()
            mock_email_user.assert_called_once()
            assert mock_render_to_string.call_count == 2
            _args, kwargs = mock_render_to_string.call_args
            context = kwargs["context"]
            assert context["message"] == (
                f"Please be informed that Payment Plan: {pp.unicef_id} has exceeded its"
                f" reconciliation window of {pp.program.reconciliation_window_in_days} days."
                " Please take the necessary steps to complete the reconciliation process timely."
            )
            assert context["title"] == f"Payment Plan {pp.unicef_id} Reconciliation Overdue"


def test_get_collector() -> None:
    household_dict = {
        "unicef_id": "ID_1",
        "use_alt_collector": True,
        # no Alt Collector
    }
    with pytest.raises(ValidationError) as error:
        PaymentPlanService._get_collector(household_dict)
    assert error.value.detail[0] == "Couldn't find a ALTERNATE collector in ID_1"

    household_dict = {
        "unicef_id": "ID_2",
        "use_alt_collector": False,
        # no Pr Collector
    }
    with pytest.raises(ValidationError) as error:
        PaymentPlanService._get_collector(household_dict)
    assert error.value.detail[0] == "Couldn't find a PRIMARY collector in ID_2"

    collector = IndividualFactory()
    household_dict = {
        "unicef_id": "ID_2",
        "use_alt_collector": False,
        "pr_collector": collector.id,
    }
    collcector_result, collcector_type = PaymentPlanService._get_collector(household_dict)
    assert collcector_result == collector
    assert collcector_type == "PRIMARY"


def test_send_reconciliation_overdue_email_recipients(business_area: Any) -> None:
    partner_unicef = PartnerFactory(name="UNICEF")
    partner_unicef_hq = PartnerFactory(name="UNICEF HQ", parent=partner_unicef)
    role, _ = Role.objects.update_or_create(
        name="RECEIVE_PP_OVERDUE_EMAIL", defaults={"permissions": [Permissions.RECEIVE_PP_OVERDUE_EMAIL.value]}
    )

    program = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    cycle = ProgramCycleFactory(program=program)
    pp = PaymentPlanFactory(
        dispersion_start_date=now() - timedelta(days=10),
        dispersion_end_date=now(),
        status=PaymentPlan.Status.ACCEPTED,
        program_cycle=cycle,
    )
    pp.refresh_from_db()
    program = pp.program
    program.reconciliation_window_in_days = 10
    program.send_reconciliation_window_expiry_notifications = True
    program.save()

    different_program = ProgramFactory(business_area=business_area)

    user_with_perm_in_program = UserFactory(partner=partner_unicef_hq)
    RoleAssignment.objects.create(
        user=user_with_perm_in_program, role=role, business_area=business_area, program=program
    )

    user_with_perm_ba_wide = UserFactory(partner=partner_unicef_hq)
    RoleAssignment.objects.create(user=user_with_perm_ba_wide, role=role, business_area=business_area, program=None)

    superuser_with_perm = UserFactory(partner=partner_unicef_hq, is_superuser=True)
    RoleAssignment.objects.create(user=superuser_with_perm, role=role, business_area=business_area, program=program)

    user_with_perm_in_different_program = UserFactory(partner=partner_unicef_hq)
    RoleAssignment.objects.create(
        user=user_with_perm_in_different_program, role=role, business_area=business_area, program=different_program
    )

    with mock.patch.object(User, "email_user", autospec=True) as mock_email_user:
        PaymentPlanService(pp).send_reconciliation_overdue_email_for_pp()

        assert mock_email_user.call_count == 2
        emailed_users = {call.args[0] for call in mock_email_user.call_args_list}
        assert user_with_perm_in_program in emailed_users
        assert user_with_perm_ba_wide in emailed_users
        assert superuser_with_perm not in emailed_users
        assert user_with_perm_in_different_program not in emailed_users


@override_config(NOTIFY_INTERNAL_USERS=True)
def test_send_reconciliation_overdue_email_recipients_include_internal_users(business_area: Any) -> None:
    partner_unicef = PartnerFactory(name="UNICEF")
    partner_unicef_hq = PartnerFactory(name="UNICEF HQ", parent=partner_unicef)
    role, _ = Role.objects.update_or_create(
        name="RECEIVE_PP_OVERDUE_EMAIL", defaults={"permissions": [Permissions.RECEIVE_PP_OVERDUE_EMAIL.value]}
    )

    program = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    cycle = ProgramCycleFactory(program=program)
    pp = PaymentPlanFactory(
        dispersion_start_date=now() - timedelta(days=10),
        dispersion_end_date=now(),
        status=PaymentPlan.Status.ACCEPTED,
        program_cycle=cycle,
    )
    pp.refresh_from_db()
    program = pp.program
    program.reconciliation_window_in_days = 10
    program.send_reconciliation_window_expiry_notifications = True
    program.save()

    superuser_with_perm = UserFactory(partner=partner_unicef_hq, is_superuser=True)
    RoleAssignment.objects.create(user=superuser_with_perm, role=role, business_area=business_area, program=program)

    with mock.patch.object(User, "email_user", autospec=True) as mock_email_user:
        PaymentPlanService(pp).send_reconciliation_overdue_email_for_pp()

        assert mock_email_user.call_count == 1
        assert mock_email_user.call_args_list[0].args[0] == superuser_with_perm


@pytest.fixture
def locked_payment_plan():
    return PaymentPlanFactory(
        program_cycle=ProgramCycleFactory(),
        status=PaymentPlan.Status.LOCKED,
    )


@pytest.fixture
def locked_payment_plan_with_payments(locked_payment_plan):
    for _ in range(PaymentPlanSplit.MIN_NO_OF_PAYMENTS_IN_CHUNK + 1):
        PaymentFactory(parent=locked_payment_plan)
    return locked_payment_plan


@patch("hope.apps.payment.services.payment_plan_services.config")
def test_validate_acceptance_raises_type_error_when_required_number_is_none(mock_config, locked_payment_plan):
    mock_config.PM_ACCEPTANCE_PROCESS_USER_HAVE_MULTIPLE_APPROVALS = True
    service = PaymentPlanService(payment_plan=locked_payment_plan)
    service.action = PaymentPlan.Action.APPROVE.value
    approval_process = mock.MagicMock()

    with patch.object(service, "get_required_number_by_approval_type", return_value=None):
        with pytest.raises(TypeError):
            service.validate_acceptance_process_approval_count(approval_process)


def test_check_payment_plan_and_update_status_raises_type_error_when_required_number_is_none(locked_payment_plan):
    service = PaymentPlanService(payment_plan=locked_payment_plan)
    service.action = PaymentPlan.Action.APPROVE.value
    approval_process = mock.MagicMock()

    with patch.object(service, "get_required_number_by_approval_type", return_value=None):
        with pytest.raises(TypeError):
            service.check_payment_plan_and_update_status(approval_process)


@patch("hope.apps.payment.services.payment_plan_services.config")
def test_validate_acceptance_does_not_raise_when_count_below_required(mock_config, locked_payment_plan):
    mock_config.PM_ACCEPTANCE_PROCESS_USER_HAVE_MULTIPLE_APPROVALS = True
    service = PaymentPlanService(payment_plan=locked_payment_plan)
    service.action = PaymentPlan.Action.APPROVE.value
    approval_process = mock.MagicMock()
    approval_process.approvals.filter.return_value.count.return_value = 0

    with patch.object(service, "get_required_number_by_approval_type", return_value=5):
        service.validate_acceptance_process_approval_count(approval_process)


@patch("hope.apps.payment.services.payment_plan_services.config")
def test_validate_acceptance_raises_when_count_meets_required(mock_config, locked_payment_plan):
    mock_config.PM_ACCEPTANCE_PROCESS_USER_HAVE_MULTIPLE_APPROVALS = True
    service = PaymentPlanService(payment_plan=locked_payment_plan)
    service.action = PaymentPlan.Action.APPROVE.value
    approval_process = mock.MagicMock()
    approval_process.approvals.filter.return_value.count.return_value = 5

    with patch.object(service, "get_required_number_by_approval_type", return_value=5):
        with pytest.raises(ValidationError, match="Can't create new approval"):
            service.validate_acceptance_process_approval_count(approval_process)


def test_check_payment_plan_and_update_status_does_not_change_when_count_below_required(locked_payment_plan):
    service = PaymentPlanService(payment_plan=locked_payment_plan)
    service.action = PaymentPlan.Action.APPROVE.value
    approval_process = mock.MagicMock()
    approval_process.approvals.filter.return_value.count.return_value = 0

    with patch.object(service, "get_required_number_by_approval_type", return_value=5):
        service.check_payment_plan_and_update_status(approval_process)


@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
@patch("hope.apps.payment.services.payment_plan_services.PaymentPlanFlow")
def test_check_payment_plan_and_update_status_triggers_when_count_meets_required(
    mock_flow_cls, mock_notify, locked_payment_plan
):
    service = PaymentPlanService(payment_plan=locked_payment_plan)
    service.action = PaymentPlan.Action.APPROVE.value
    service.user = mock.MagicMock()
    approval_process = mock.MagicMock()
    approval_process.approvals.filter.return_value.count.return_value = 5

    with patch.object(service, "get_required_number_by_approval_type", return_value=5):
        service.check_payment_plan_and_update_status(approval_process)

    mock_flow_cls.return_value.status_approve.assert_called_once()


@pytest.fixture
def vision_authorization_context():
    business_area = BusinessAreaFactory(vision_integration_active=True)
    payment_plan = PaymentPlanFactory(
        business_area=business_area,
        program_cycle__program__business_area=business_area,
        status=PaymentPlan.Status.IN_AUTHORIZATION,
    )
    approval_process = ApprovalProcessFactory(
        payment_plan=payment_plan,
        authorization_number_required=1,
    )
    ApprovalFactory(
        approval_process=approval_process,
        type="AUTHORIZATION",
        created_by=payment_plan.created_by,
    )
    return payment_plan, approval_process


@patch("hope.contrib.vision.tasks.send_payment_plan_to_vision_async_task")
@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
def test_authorization_queues_vision_send_after_commit(
    mock_notification,
    mock_send_to_vision,
    vision_authorization_context,
    django_capture_on_commit_callbacks,
) -> None:
    FlagState.objects.get_or_create(
        name="VISION_INTEGRATION_ACTIVE",
        condition="boolean",
        value="True",
    )
    payment_plan, approval_process = vision_authorization_context
    service = PaymentPlanService(payment_plan)
    service.action = PaymentPlan.Action.AUTHORIZE.value
    service.user = payment_plan.created_by

    with django_capture_on_commit_callbacks(execute=True):
        service.check_payment_plan_and_update_status(approval_process)

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.IN_REVIEW
    mock_send_to_vision.assert_called_once_with(payment_plan, str(payment_plan.created_by_id))


@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
def test_ready_for_closure_sends_notification(
    mock_notify, user: User, business_area: Any, cycle: ProgramCycle, django_assert_num_queries: Any
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.FINISHED,
    )

    with django_assert_num_queries(12):
        PaymentPlanService(payment_plan).ready_for_closure(user=user)

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.READY_FOR_CLOSURE
    mock_notify.assert_called_once_with(
        payment_plan,
        PaymentPlan.Action.MARK_READY_FOR_CLOSURE.value,
        str(user.pk),
        mock.ANY,
    )


@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
def test_ready_for_closure_suppresses_notification_when_notify_false(
    mock_notify, user: User, business_area: Any, cycle: ProgramCycle
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.FINISHED,
    )

    PaymentPlanService(payment_plan).ready_for_closure(user, notify=False)

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.READY_FOR_CLOSURE
    mock_notify.assert_not_called()


@patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")
def test_send_back_to_finished_sends_notification(
    mock_notify, user: User, business_area: Any, cycle: ProgramCycle, django_assert_num_queries: Any
) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.READY_FOR_CLOSURE,
    )

    with django_assert_num_queries(12):
        PaymentPlanService(payment_plan).send_back_to_finished(user=user)

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.FINISHED
    mock_notify.assert_called_once_with(
        payment_plan,
        PaymentPlan.Action.SEND_BACK_TO_FINISHED.value,
        str(user.pk),
        mock.ANY,
    )


def test_ready_for_closure_rejects_stale_status(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.FINISHED,
    )
    PaymentPlan.objects.filter(pk=payment_plan.pk).update(status=PaymentPlan.Status.READY_FOR_CLOSURE)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).ready_for_closure(user=user)

    assert "Mark as Ready for Closure is possible only within Status FINISHED" in str(error.value)


def test_send_back_to_finished_rejects_stale_status(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.READY_FOR_CLOSURE,
    )
    PaymentPlan.objects.filter(pk=payment_plan.pk).update(status=PaymentPlan.Status.FINISHED)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).send_back_to_finished(user=user)

    assert "Send Back is possible only within Status READY_FOR_CLOSURE" in str(error.value)


@pytest.fixture
def ready_for_closure_sent_to_vision_payment_plan(business_area: Any, cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.READY_FOR_CLOSURE,
        internal_data={"vision": {"sent": True, "vision_id": "V12345"}},
    )


@pytest.fixture
def ready_for_closure_unsent_payment_plan(business_area: Any, cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.READY_FOR_CLOSURE,
    )


@patch("hope.contrib.vision.tasks.notify_payment_plan_closure_to_vision_async_task")
def test_close_queues_vision_closure_notification_when_sent_to_vision(
    mock_notify_vision_closure,
    user: User,
    ready_for_closure_sent_to_vision_payment_plan: PaymentPlan,
    django_capture_on_commit_callbacks,
    django_assert_num_queries: Any,
) -> None:
    payment_plan = ready_for_closure_sent_to_vision_payment_plan

    with django_assert_num_queries(14), django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(payment_plan).close(closure_comment="Comment", user_id=str(user.pk))

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.CLOSED
    mock_notify_vision_closure.assert_called_once_with(payment_plan, str(user.pk))


@patch("hope.contrib.vision.tasks.notify_payment_plan_closure_to_vision_async_task")
def test_close_does_not_queue_vision_closure_notification_when_not_sent_to_vision(
    mock_notify_vision_closure,
    user: User,
    ready_for_closure_unsent_payment_plan: PaymentPlan,
    django_capture_on_commit_callbacks,
    django_assert_num_queries: Any,
) -> None:
    payment_plan = ready_for_closure_unsent_payment_plan

    with django_assert_num_queries(14), django_capture_on_commit_callbacks(execute=True):
        PaymentPlanService(payment_plan).close(closure_comment="Comment", user_id=str(user.pk))

    payment_plan.refresh_from_db()
    assert payment_plan.status == PaymentPlan.Status.CLOSED
    mock_notify_vision_closure.assert_not_called()


def test_close_rejects_stale_status(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.READY_FOR_CLOSURE,
    )
    PaymentPlan.objects.filter(pk=payment_plan.pk).update(status=PaymentPlan.Status.CLOSED)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).close(closure_comment="Comment", user_id=str(user.pk))

    assert "Close Payment Plan is possible only within Status READY_FOR_CLOSURE" in str(error.value)


def test_close_arrange_ad_title_act_close_assert_closer_name_and_ad_title_stored(
    ready_for_closure_payment_plan: PaymentPlan,
    approver: User,
    ad_user_lookup: Any,
) -> None:
    PaymentPlanService(ready_for_closure_payment_plan).close(closure_comment="Comment", user_id=str(approver.pk))

    payment_plan = PaymentPlan.objects.get(pk=ready_for_closure_payment_plan.pk)
    assert payment_plan.status == PaymentPlan.Status.CLOSED
    assert payment_plan.closed_by == approver
    assert payment_plan.closed_by_name == "Jan Kowalski"
    assert payment_plan.closed_by_job_title == "Programme Officer"
    assert payment_plan.closed_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


def test_close_arrange_ad_unavailable_act_close_assert_plan_closed_with_stored_title(
    ready_for_closure_payment_plan: PaymentPlan,
    approver: User,
    ad_token_failure: requests_mock_lib.Mocker,
) -> None:
    PaymentPlanService(ready_for_closure_payment_plan).close(closure_comment="Comment", user_id=str(approver.pk))

    payment_plan = PaymentPlan.objects.get(pk=ready_for_closure_payment_plan.pk)
    assert payment_plan.status == PaymentPlan.Status.CLOSED
    assert payment_plan.closed_by_name == "Jan Kowalski"
    assert payment_plan.closed_by_job_title == "Stored Title"
    assert payment_plan.closed_by_job_title_source == "USER_RECORD"


def test_acceptance_process_rejects_stale_status(user: User, business_area: Any, cycle: ProgramCycle) -> None:
    payment_plan = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.IN_APPROVAL,
    )
    ApprovalProcessFactory(payment_plan=payment_plan)
    PaymentPlan.objects.filter(pk=payment_plan.pk).update(status=PaymentPlan.Status.IN_AUTHORIZATION)

    with pytest.raises(ValidationError) as error:
        PaymentPlanService(payment_plan).execute_update_status_action(
            input_data={"action": PaymentPlan.Action.APPROVE.value, "comment": ""}, user=user
        )

    assert "Not possible to create APPROVE for Payment Plan within status IN_AUTHORIZATION" in str(error.value)


def test_build_payments_chunks_with_chunks_no_none_returns_single_chunk(locked_payment_plan_with_payments):
    service = PaymentPlanService(payment_plan=locked_payment_plan_with_payments)
    payments = locked_payment_plan_with_payments.eligible_payments.all()
    payments_count = payments.count()

    with patch.object(service, "_validate_split_by_record"):
        result = service._build_payments_chunks(
            split_type=PaymentPlanSplit.SplitType.BY_RECORDS,
            chunks_no=None,
            payments=payments,
            payments_count=payments_count,
        )
    assert len(result) == 1


def test_set_program_cycle_same_cycle_returns_early(business_area: Any, cycle: ProgramCycle) -> None:
    pp = PaymentPlanFactory(
        program_cycle=cycle,
        business_area=business_area,
        status=PaymentPlan.Status.TP_OPEN,
    )
    service = PaymentPlanService(payment_plan=pp)
    service._set_program_cycle({"program_cycle_id": str(cycle.pk)})
    pp.refresh_from_db()
    assert pp.program_cycle == cycle


def test_execute_update_status_action_raises_when_instruction_managed(
    payment_plan_base: PaymentPlan,
    user: User,
) -> None:
    instruction = FollowUpInstructionFactory(
        business_area=payment_plan_base.business_area,
        program=payment_plan_base.program,
        created_by=user,
    )
    payment_plan_base.follow_up_instruction = instruction
    payment_plan_base.save(update_fields=["follow_up_instruction"])

    with pytest.raises(ValidationError, match="This Payment Plan is managed by a Follow Up Instruction."):
        PaymentPlanService(payment_plan_base).execute_update_status_action(input_data={"action": "LOCK"}, user=user)


def test_copy_target_criteria_copies_individual_block_filters(
    business_area: Any,
    cycle: ProgramCycle,
) -> None:
    source_pp = PaymentPlanFactory(program_cycle=cycle, business_area=business_area)
    target_pp = PaymentPlanFactory(program_cycle=cycle, business_area=business_area)
    rule = TargetingCriteriaRuleFactory(payment_plan=source_pp)
    ind_block = TargetingIndividualRuleFilterBlockFactory(targeting_criteria_rule=rule)
    TargetingIndividualBlockRuleFilterFactory(individuals_filters_block=ind_block)

    PaymentPlanService.copy_target_criteria(source_pp, target_pp)

    target_rule = target_pp.rules.get()
    target_block = target_rule.individuals_filters_blocks.get()
    assert TargetingIndividualBlockRuleFilter.objects.filter(individuals_filters_block=target_block).count() == 1


def test_set_group_for_open_pp_returns_early_when_cycle_is_changing(
    user: User,
    business_area: Any,
    program: Program,
) -> None:
    cycle_a = ProgramCycleFactory(status=ProgramCycle.ACTIVE, program=program)
    cycle_b = ProgramCycleFactory(status=ProgramCycle.ACTIVE, program=program)
    pp = PaymentPlanFactory(
        created_by=user,
        business_area=business_area,
        program_cycle=cycle_a,
        status=PaymentPlan.Status.TP_OPEN,
    )
    group_in_b = PaymentPlanGroupFactory(cycle=cycle_b)
    service = PaymentPlanService(pp)

    service._set_group_for_open_pp({"payment_plan_group_id": str(group_in_b.id), "program_cycle_id": cycle_b.id})

    assert pp.payment_plan_group != group_in_b


def test_split_removes_existing_export_file_delivery(
    user: User,
    business_area: Any,
    cycle: ProgramCycle,
) -> None:
    pp = PaymentPlanFactory(
        created_by=user,
        business_area=business_area,
        program_cycle=cycle,
        status=PaymentPlan.Status.ACCEPTED,
    )
    household = HouseholdFactory(business_area=business_area, program=cycle.program)
    PaymentFactory(parent=pp, household=household, status=Payment.STATUS_DISTRIBUTION_SUCCESS)
    file_temp = FileTempFactory(
        object_id=pp.pk,
        content_type=ContentType.objects.get_for_model(pp),
        created_by=user,
        file=ContentFile(b"data", "delivery.xlsx"),
    )
    pp.export_file_delivery = file_temp
    pp.save(update_fields=["export_file_delivery"])

    PaymentPlanService(pp).split(PaymentPlanSplit.SplitType.NO_SPLIT)

    pp.refresh_from_db()
    assert pp.export_file_delivery is None


def test_send_for_approval_arrange_ad_title_act_send_assert_sender_name_and_ad_title_stored(
    locked_fsp_payment_plan: PaymentPlan,
    approver: User,
    ad_user_lookup: Any,
    mocker: Any,
) -> None:
    mocker.patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")

    PaymentPlanService(locked_fsp_payment_plan).execute_update_status_action(
        {"action": PaymentPlan.Action.SEND_FOR_APPROVAL.value}, approver
    )

    approval_process = locked_fsp_payment_plan.approval_process.first()
    assert approval_process.sent_for_approval_by == approver
    assert approval_process.sent_for_approval_by_name == "Jan Kowalski"
    assert approval_process.sent_for_approval_by_job_title == "Programme Officer"
    assert approval_process.sent_for_approval_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


@pytest.mark.parametrize(
    ("acceptance_payment_plan", "action", "approval_type"),
    [
        pytest.param(PaymentPlan.Status.IN_APPROVAL, PaymentPlan.Action.APPROVE.value, Approval.APPROVAL, id="approve"),
        pytest.param(
            PaymentPlan.Status.IN_AUTHORIZATION,
            PaymentPlan.Action.AUTHORIZE.value,
            Approval.AUTHORIZATION,
            id="authorize",
        ),
        pytest.param(
            PaymentPlan.Status.IN_REVIEW, PaymentPlan.Action.REVIEW.value, Approval.FINANCE_RELEASE, id="release"
        ),
        pytest.param(PaymentPlan.Status.IN_APPROVAL, PaymentPlan.Action.REJECT.value, Approval.REJECT, id="reject"),
    ],
    indirect=["acceptance_payment_plan"],
)
def test_acceptance_process_arrange_ad_title_act_decide_assert_approval_stores_name_and_ad_title(
    acceptance_payment_plan: PaymentPlan,
    approver: User,
    ad_user_lookup: Any,
    action: str,
    approval_type: str,
    mocker: Any,
) -> None:
    mocker.patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")

    PaymentPlanService(acceptance_payment_plan).execute_update_status_action(
        {"action": action, "comment": ""}, approver
    )

    approval = acceptance_payment_plan.approval_process.first().approvals.get(type=approval_type)
    assert approval.created_by == approver
    assert approval.created_by_name == "Jan Kowalski"
    assert approval.created_by_job_title == "Programme Officer"
    assert approval.created_by_job_title_source == "AD"


def test_acceptance_process_arrange_last_approval_act_approve_assert_authorization_sender_stored_once(
    in_approval_payment_plan: PaymentPlan,
    approver: User,
    ad_user_lookup: Any,
    mocker: Any,
) -> None:
    mocker.patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")

    payment_plan = PaymentPlanService(in_approval_payment_plan).execute_update_status_action(
        {"action": PaymentPlan.Action.APPROVE.value, "comment": ""}, approver
    )

    approval_process = payment_plan.approval_process.first()
    assert payment_plan.status == PaymentPlan.Status.IN_AUTHORIZATION
    assert approval_process.sent_for_authorization_by == approver
    assert approval_process.sent_for_authorization_by_name == "Jan Kowalski"
    assert approval_process.sent_for_authorization_by_job_title == "Programme Officer"
    assert approval_process.sent_for_authorization_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


def test_acceptance_process_arrange_last_authorization_act_authorize_assert_release_sender_stored_once(
    in_authorization_payment_plan: PaymentPlan,
    approver: User,
    ad_user_lookup: Any,
    mocker: Any,
) -> None:
    mocker.patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")

    payment_plan = PaymentPlanService(in_authorization_payment_plan).execute_update_status_action(
        {"action": PaymentPlan.Action.AUTHORIZE.value, "comment": ""}, approver
    )

    approval_process = payment_plan.approval_process.first()
    assert payment_plan.status == PaymentPlan.Status.IN_REVIEW
    assert approval_process.sent_for_finance_release_by == approver
    assert approval_process.sent_for_finance_release_by_name == "Jan Kowalski"
    assert approval_process.sent_for_finance_release_by_job_title == "Programme Officer"
    assert approval_process.sent_for_finance_release_by_job_title_source == "AD"
    assert ad_user_lookup.call_count == 1


def test_acceptance_process_arrange_ad_unavailable_act_approve_assert_approval_succeeds_with_stored_title(
    in_approval_payment_plan: PaymentPlan,
    approver: User,
    ad_token_failure: requests_mock_lib.Mocker,
    mocker: Any,
) -> None:
    mocker.patch("hope.apps.payment.services.payment_plan_services.send_payment_notification_emails_async_task")

    payment_plan = PaymentPlanService(in_approval_payment_plan).execute_update_status_action(
        {"action": PaymentPlan.Action.APPROVE.value, "comment": ""}, approver
    )

    approval_process = payment_plan.approval_process.first()
    approval = approval_process.approvals.get(type=Approval.APPROVAL)
    assert payment_plan.status == PaymentPlan.Status.IN_AUTHORIZATION
    assert approval.created_by_name == "Jan Kowalski"
    assert approval.created_by_job_title == "Stored Title"
    assert approval.created_by_job_title_source == "USER_RECORD"
    assert approval_process.sent_for_authorization_by_job_title == "Stored Title"
    assert approval_process.sent_for_authorization_by_job_title_source == "USER_RECORD"

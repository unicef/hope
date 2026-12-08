import datetime as dt
from decimal import Decimal
from tempfile import NamedTemporaryFile
from typing import Any
from unittest.mock import Mock, PropertyMock, patch

from celery.exceptions import Retry
from constance.test import override_config
from django.contrib.admin.options import get_content_type_for_model
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.utils import timezone
from flags.models import FlagState
import pytest
from rest_framework.exceptions import ValidationError

from extras.test_utils.factories import (
    CurrencyFactory,
    DeliveryMechanismFactory,
    FileTempFactory,
    FinancialServiceProviderFactory,
    FinancialServiceProviderXlsxTemplateFactory,
    FollowUpInstructionFactory,
    FspXlsxTemplatePerDeliveryMechanismFactory,
    HouseholdFactory,
    IndividualFactory,
    PaymentFactory,
    PaymentHouseholdSnapshotFactory,
    PaymentListFactory,
    PaymentPlanFactory,
    PaymentVerificationPlanFactory,
    RuleCommitFactory,
    RuleFactory,
    UserFactory,
    WesternUnionPaymentListReportFactory,
)
from hope.apps.core.celery_tasks import async_retry_job_task
from hope.apps.household.const import ROLE_PRIMARY
from hope.apps.payment.celery_tasks import (
    create_payment_list_xlsx_async_task,
    create_payment_list_xlsx_async_task_action,
    create_payment_verification_plan_xlsx_async_task,
    create_payment_verification_plan_xlsx_async_task_action,
    export_payment_plan_delivery_xlsx_async_task,
    export_payment_plan_delivery_xlsx_async_task_action,
    export_pdf_follow_up_instruction_summary_async_task,
    export_pdf_follow_up_instruction_summary_async_task_action,
    export_pdf_payment_plan_summary_async_task,
    export_pdf_payment_plan_summary_async_task_action,
    get_sync_run_rapid_pro_async_task,
    get_sync_run_rapid_pro_async_task_action,
    import_payment_list_from_xlsx_async_task,
    import_payment_plan_delivery_from_xlsx_async_task,
    import_payment_plan_delivery_from_xlsx_async_task_action,
    import_payment_plan_fsp_extra_fields_from_xlsx_async_task,
    import_payment_plan_fsp_extra_fields_from_xlsx_async_task_action,
    mark_owner_exchange_rate_recalculation_error,
    mark_payment_list_rebuild_error,
    notify_payment_plan_reconciliation_import_failure,
    payment_list_apply_engine_rule_async_task,
    payment_list_apply_engine_rule_async_task_action,
    payment_list_apply_steficon_hh_selection_async_task,
    payment_list_apply_steficon_hh_selection_async_task_action,
    payment_list_exclude_beneficiaries_async_task,
    payment_list_full_rebuild_async_task,
    payment_list_rebuild_stats_async_task,
    payment_list_refresh_payees_async_task,
    payment_list_set_entitlement_flat_amount_async_task,
    periodic_send_payment_list_reconciliation_overdue_emails_async_task,
    periodic_sync_payment_gateway_account_types_async_task,
    periodic_sync_payment_gateway_account_types_async_task_action,
    periodic_sync_payment_gateway_delivery_mechanisms_async_task,
    periodic_sync_payment_gateway_delivery_mechanisms_async_task_action,
    periodic_sync_payment_gateway_fsp_async_task,
    periodic_sync_payment_gateway_fsp_async_task_action,
    periodic_sync_payment_gateway_records_async_task,
    periodic_sync_payment_gateway_records_async_task_action,
    periodic_sync_payment_list_invoices_western_union_ftp_async_task,
    periodic_sync_payment_list_invoices_western_union_ftp_async_task_action,
    prepare_child_payment_list_async_task,
    prepare_payment_list_async_task,
    recalculate_owner_exchange_rate_async_task,
    remove_old_cash_plan_payment_verification_xlsx_async_task,
    remove_old_cash_plan_payment_verification_xlsx_async_task_action,
    remove_old_payment_list_xlsx_async_task,
    remove_old_payment_list_xlsx_async_task_action,
    send_follow_up_instruction_notification_emails_async_task,
    send_follow_up_instruction_notification_emails_async_task_action,
    send_payment_list_reconciliation_overdue_email_async_task,
    send_payment_plan_delivery_xlsx_password_async_task_action,
    send_to_payment_gateway_async_task,
    send_to_payment_gateway_async_task_action,
    send_western_union_report_email_notifications_async_task,
)
from hope.apps.payment.services import western_union_reports_service
from hope.apps.payment.services.payment_list_services import PaymentListService
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.apps.payment.utils import generate_cache_key
from hope.models import (
    AsyncJob,
    AsyncJobModel,
    AsyncRetryJob,
    FileTemp,
    IndividualRoleInHousehold,
    LogEntry,
    Payment,
    PaymentList,
    PaymentPlan,
    PaymentVerificationPlan,
    PeriodicAsyncRetryJob,
    Rule,
    User,
)

pytestmark = pytest.mark.django_db


def queue_and_run_retry_task(
    task: object,
    *args: object,
    job_model: type[AsyncRetryJob] | type[PeriodicAsyncRetryJob] = AsyncRetryJob,
    **kwargs: object,
) -> object:
    queue_path = (
        "hope.apps.payment.celery_tasks.PeriodicAsyncRetryJob.queue"
        if job_model is PeriodicAsyncRetryJob
        else "hope.apps.payment.celery_tasks.AsyncRetryJob.queue"
    )
    with patch(queue_path, autospec=True):
        task(*args, **kwargs)
    job = job_model.objects.latest("pk")
    return async_retry_job_task.run(job._meta.label_lower, job.pk, job.version)


@pytest.fixture
def user():
    return UserFactory()


@pytest.fixture
def payment_list():
    return PaymentListFactory()


@pytest.fixture
def owner_with_two_payment_lists():
    group = PaymentPlanFactory(
        currency=CurrencyFactory(code="PLN", name="Polish Zloty"),
        exchange_rate=Decimal("1.00000000"),
        exchange_rate_last_changed_on=dt.date(2020, 1, 1),
    )
    first = PaymentListFactory(status=PaymentList.Status.ACCEPTED, payment_plan=group, program_cycle=group.cycle)
    second = PaymentListFactory(status=PaymentList.Status.ACCEPTED, payment_plan=group, program_cycle=group.cycle)
    first_payment = PaymentFactory(
        parent=first,
        entitlement_quantity=Decimal("100.00"),
        delivered_quantity=Decimal("20.00"),
        delivered_quantity_usd=Decimal("9.00"),
    )
    second_payment = PaymentFactory(parent=second, entitlement_quantity=Decimal("80.00"))
    return group, first_payment, second_payment


@pytest.fixture
def delivery_mechanism_cash():
    return DeliveryMechanismFactory(code="cash", name="Cash")


@pytest.fixture
def financial_service_provider(delivery_mechanism_cash):
    return FinancialServiceProviderFactory(
        delivery_mechanisms=[delivery_mechanism_cash],
    )


@pytest.fixture
def aborted_regular_plan(delivery_mechanism_cash, financial_service_provider):
    return PaymentListFactory(
        status=PaymentList.Status.ABORTED,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_OK,
        currency=CurrencyFactory(code="AFN"),
        delivery_mechanism=delivery_mechanism_cash,
        financial_service_provider=financial_service_provider,
        total_entitled_quantity=Decimal("100.00"),
    )


@pytest.fixture
def rebuilding_regular_plan():
    return PaymentListFactory(
        status=PaymentList.Status.ABORTED,
        background_action_status=PaymentList.BackgroundActionStatus.REBUILDING,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )


@pytest.fixture
def rebuild_error_regular_plan():
    return PaymentListFactory(
        status=PaymentList.Status.ABORTED,
        background_action_status=PaymentList.BackgroundActionStatus.REBUILD_ERROR,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_FAILED,
    )


@pytest.fixture
def entitled_payment(aborted_regular_plan):
    household = HouseholdFactory(business_area=aborted_regular_plan.business_area, program=aborted_regular_plan.program)
    payment = PaymentFactory(
        parent=aborted_regular_plan,
        household=household,
        collector=household.head_of_household,
        head_of_household=household.head_of_household,
        currency=aborted_regular_plan.currency,
        status=Payment.STATUS_NOT_ELIGIBLE,
        conflicted=True,
        entitlement_quantity=Decimal("100.00"),
        entitlement_quantity_usd=Decimal("100.00"),
        entitlement_date=timezone.now(),
    )
    PaymentHouseholdSnapshotFactory(payment=payment, snapshot_data={"stale": True})
    return payment


@pytest.fixture
def score_removed_payment(aborted_regular_plan):
    return PaymentFactory(
        parent=aborted_regular_plan,
        currency=aborted_regular_plan.currency,
        vulnerability_score=Decimal("1.000"),
        is_removed=True,
    )


@pytest.fixture
def excluded_payment(aborted_regular_plan):
    return PaymentFactory(
        parent=aborted_regular_plan,
        currency=aborted_regular_plan.currency,
        status=Payment.STATUS_NOT_ELIGIBLE,
        excluded=True,
    )


@pytest.fixture
def new_primary_collector(entitled_payment):
    household = entitled_payment.household
    individual = IndividualFactory(
        household=household,
        business_area=household.business_area,
        program=household.program,
        registration_data_import=household.registration_data_import,
    )
    IndividualRoleInHousehold.objects.filter(household=household, role=ROLE_PRIMARY).update(individual=individual)
    return individual


@pytest.fixture
def aborted_child_plan_payment(plan_type):
    payment_list = PaymentListFactory(
        plan_type=plan_type,
        status=PaymentList.Status.ABORTED,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_OK,
    )
    return PaymentFactory(parent=payment_list, entitlement_quantity=Decimal("25.00"))


@pytest.fixture
def aborted_child_plan_conflicted_payment(plan_type):
    payment_list = PaymentListFactory(
        plan_type=plan_type,
        status=PaymentList.Status.ABORTED,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_OK,
        total_households_count=0,
    )
    return PaymentFactory(parent=payment_list, conflicted=True, status=Payment.STATUS_NOT_ELIGIBLE)


@pytest.fixture
def western_union_report(payment_list):
    return WesternUnionPaymentListReportFactory(payment_list=payment_list)


@pytest.fixture
def group_with_accepted_plan_and_import_file(payment_plan_with_accepted_plan, user):
    group = payment_plan_with_accepted_plan
    import_file = FileTempFactory(
        object_id=str(group.pk),
        content_type=get_content_type_for_model(group),
        created_by=user,
    )
    group.delivery_import_file = import_file
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
    group.save(update_fields=["delivery_import_file", "background_action_status"])
    return group


@pytest.fixture
def fsp_extra_fields_import_task_context(user):
    payment_plan = PaymentPlanFactory(
        status=PaymentPlan.Status.LOCKED,
        background_action_status=PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS,
    )
    file_temp = FileTempFactory(
        object_id=payment_plan.pk,
        content_type=get_content_type_for_model(payment_plan),
        created_by=user,
    )
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.import_payment_plan_fsp_extra_fields_from_xlsx_async_task_action",
        config={
            "payment_plan_id": str(payment_plan.pk),
            "file_temp_id": str(file_temp.pk),
            "user_id": str(user.pk),
        },
    )
    return {
        "payment_plan": payment_plan,
        "file_temp": file_temp,
        "job": job,
        "user": user,
    }


@pytest.fixture
def group_with_two_plans_and_three_payments():
    group = PaymentPlanFactory()
    plan_one = PaymentListFactory(status=PaymentList.Status.LOCKED, payment_plan=group, program_cycle=group.cycle)
    plan_two = PaymentListFactory(status=PaymentList.Status.LOCKED, payment_plan=group, program_cycle=group.cycle)
    payment_list_one_first = PaymentFactory(parent=plan_one)
    PaymentHouseholdSnapshotFactory(
        payment=payment_list_one_first,
        snapshot_data={"primary_collector": {"unicef_id": "IND-PLAN1-A"}},
    )
    payment_list_one_second = PaymentFactory(parent=plan_one)
    PaymentHouseholdSnapshotFactory(
        payment=payment_list_one_second,
        snapshot_data={"primary_collector": {"unicef_id": "IND-PLAN1-B"}},
    )
    payment_list_two_first = PaymentFactory(parent=plan_two)
    PaymentHouseholdSnapshotFactory(
        payment=payment_list_two_first,
        snapshot_data={"primary_collector": {"unicef_id": "IND-PLAN2-A"}},
    )
    return {
        "group": group,
        "payments": [payment_list_one_first, payment_list_one_second, payment_list_two_first],
    }


@pytest.fixture
def payment_plan_with_accepted_plan():
    group = PaymentPlanFactory()
    fsp = FinancialServiceProviderFactory()
    delivery_mechanism = DeliveryMechanismFactory()
    FspXlsxTemplatePerDeliveryMechanismFactory(
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
    )
    PaymentListFactory(
        status=PaymentList.Status.ACCEPTED,
        payment_plan=group,
        program_cycle=group.cycle,
        financial_service_provider=fsp,
        delivery_mechanism=delivery_mechanism,
    )
    return group


@pytest.mark.parametrize(
    ("task", "job_model", "args_builder", "expected_job_name"),
    [
        (
            import_payment_list_from_xlsx_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list,),
            "import_payment_list_from_xlsx_async_task",
        ),
        (
            payment_list_set_entitlement_flat_amount_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list,),
            "payment_list_set_entitlement_flat_amount_async_task",
        ),
        (
            payment_list_apply_engine_rule_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list, rule),
            "payment_list_apply_engine_rule_async_task",
        ),
        (
            prepare_child_payment_list_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list,),
            "prepare_child_payment_list_async_task",
        ),
        (
            payment_list_exclude_beneficiaries_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list, [], ""),
            "payment_list_exclude_beneficiaries_async_task",
        ),
        (
            payment_list_apply_steficon_hh_selection_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list, str(rule.pk)),
            "payment_list_apply_steficon_hh_selection_async_task",
        ),
        (
            payment_list_rebuild_stats_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list,),
            "payment_list_rebuild_stats_async_task",
        ),
        (
            payment_list_full_rebuild_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list, False),
            "payment_list_full_rebuild_async_task",
        ),
        (
            send_payment_list_reconciliation_overdue_email_async_task,
            AsyncRetryJob,
            lambda payment_list, user, rule: (payment_list,),
            "send_payment_list_reconciliation_overdue_email_async_task",
        ),
    ],
)
def test_payment_list_async_job_factories_attach_jobs_to_payment_list(
    task: Any,
    job_model: type[AsyncJob] | type[AsyncRetryJob],
    args_builder: Any,
    expected_job_name: str,
    django_capture_on_commit_callbacks,
) -> None:
    payment_list = PaymentListFactory()
    user = UserFactory()
    rule = RuleFactory()

    with patch.object(AsyncJob, "queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            task(*args_builder(payment_list, user, rule))

    job = job_model.objects.latest("pk")
    assert job.content_object == payment_list
    assert job.object_id == str(payment_list.pk)
    assert job.job_name == expected_job_name
    mock_queue.assert_called_once()


@patch("hope.apps.payment.celery_tasks.logger")
def test_prepare_payment_list_task_wrong_pp_status(mock_logger: Mock) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_LOCKED,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )
    payment_list.refresh_from_db()
    queue_and_run_retry_task(prepare_payment_list_async_task, payment_list)
    mock_logger.info.assert_called_with("The Payment List must have the status TP_OPEN.")


@patch("hope.apps.payment.celery_tasks.logger")
def test_prepare_payment_list_task_already_running(mock_logger: Mock) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_OPEN,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )
    payment_list.refresh_from_db()
    pp_id_str = str(payment_list.pk)
    cache_key = generate_cache_key(
        {
            "task_name": "prepare_payment_list_async_task",
            "payment_list_id": str(payment_list.id),
        }
    )
    cache.set(cache_key, True, timeout=300)
    queue_and_run_retry_task(prepare_payment_list_async_task, payment_list)
    mock_logger.info.assert_called_with(
        f"Task prepare_payment_list_async_task with payment_list_id {pp_id_str} already running."
    )


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.create_payments")
@patch("hope.apps.payment.celery_tasks.logger")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
def test_prepare_payment_list_task_exception_handling(
    mock_retry: Mock, mock_logger: Mock, mock_create_payments: Mock
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_OPEN,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )
    payment_list.refresh_from_db()
    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_PENDING

    mock_create_payments.side_effect = Exception("test")
    mock_retry.side_effect = Retry("retry")
    with pytest.raises(Retry):
        queue_and_run_retry_task(prepare_payment_list_async_task, payment_list=payment_list)

    payment_list.refresh_from_db()

    mock_logger.exception.assert_called_once_with("Prepare Payment List Error")
    mock_retry.assert_called_once_with(exc=mock_create_payments.side_effect)

    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_FAILED


@patch("hope.models.payment_list.PaymentList.update_money_fields")
@patch("hope.models.payment_list.PaymentList.update_population_count_fields")
def test_payment_list_rebuild_stats(
    mock_update_population_count_fields: Mock,
    mock_update_money_fields: Mock,
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_STEFICON_WAIT,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )
    PaymentFactory(parent=payment_list)

    queue_and_run_retry_task(payment_list_rebuild_stats_async_task, payment_list)

    payment_list.refresh_from_db(fields=["build_status", "built_at"])
    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_OK
    assert payment_list.built_at is not None
    mock_update_population_count_fields.assert_called_once()
    mock_update_money_fields.assert_called_once()


@patch("hope.models.payment_list.PaymentList.update_population_count_fields")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
def test_payment_list_rebuild_stats_exception_handling(
    mock_retry: Mock, mock_update_population_count_fields: Mock
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_STEFICON_WAIT,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )
    PaymentFactory(parent=payment_list)
    mock_update_population_count_fields.side_effect = Exception("test")
    mock_retry.side_effect = Retry("retry")
    with pytest.raises(Retry):
        queue_and_run_retry_task(payment_list_rebuild_stats_async_task, payment_list)

    mock_retry.assert_called_once()


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.full_rebuild")
def test_payment_list_full_rebuild(
    mock_full_rebuild: Mock,
    financial_service_provider,
    delivery_mechanism_cash,
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_OPEN,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_FAILED,
        financial_service_provider=financial_service_provider,
        delivery_mechanism=delivery_mechanism_cash,
    )
    PaymentFactory(
        parent=payment_list,
        financial_service_provider=financial_service_provider,
        delivery_type=delivery_mechanism_cash,
    )
    queue_and_run_retry_task(payment_list_full_rebuild_async_task, payment_list)

    payment_list.refresh_from_db(fields=["build_status", "built_at"])
    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_OK
    assert payment_list.built_at is not None
    mock_full_rebuild.assert_called_once()


def test_reactivate_abort_marks_regular_plan_rebuilding(
    aborted_regular_plan: PaymentList,
    user: User,
    django_capture_on_commit_callbacks: Any,
) -> None:
    with (
        patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True),
        django_capture_on_commit_callbacks(execute=True),
    ):
        PaymentListService(aborted_regular_plan).reactivate_abort(user_id=str(user.pk))

    aborted_regular_plan.refresh_from_db()
    job = AsyncRetryJob.objects.latest("pk")
    assert aborted_regular_plan.status == PaymentList.Status.ABORTED
    assert aborted_regular_plan.background_action_status == PaymentList.BackgroundActionStatus.REBUILDING
    assert aborted_regular_plan.build_status == PaymentList.BuildStatus.BUILD_STATUS_PENDING
    assert job.action == "hope.apps.payment.celery_tasks.payment_list_refresh_payees_async_task_action"
    assert job.config == {
        "payment_list_id": str(aborted_regular_plan.id),
        "user_id": str(user.pk),
        "on_failure_action": "hope.apps.payment.celery_tasks.mark_payment_list_rebuild_error",
    }


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
def test_refresh_payees_task_opens_rebuilt_plan(
    mock_refresh_payees: Mock,
    rebuilding_regular_plan: PaymentList,
) -> None:
    queue_and_run_retry_task(payment_list_refresh_payees_async_task, rebuilding_regular_plan)

    rebuilding_regular_plan.refresh_from_db()
    assert rebuilding_regular_plan.status == PaymentList.Status.OPEN
    assert rebuilding_regular_plan.build_status == PaymentList.BuildStatus.BUILD_STATUS_OK
    assert rebuilding_regular_plan.background_action_status is None
    mock_refresh_payees.assert_called_once()


@pytest.mark.enable_activity_log
@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
def test_refresh_payees_task_logs_reactivation(
    mock_refresh_payees: Mock,
    rebuilding_regular_plan: PaymentList,
    user: User,
) -> None:
    queue_and_run_retry_task(payment_list_refresh_payees_async_task, rebuilding_regular_plan, str(user.pk))

    log = LogEntry.objects.get(object_id=rebuilding_regular_plan.pk)
    assert log.action == LogEntry.UPDATE
    assert log.user == user
    assert log.changes["status"] == {"from": "ABORTED", "to": "OPEN"}
    assert log.changes["background_action_status"] == {"from": "REBUILDING", "to": None}
    assert list(log.programs.values_list("pk", flat=True)) == [rebuilding_regular_plan.program.pk]


@pytest.fixture
def rebuilding_group_plan() -> PaymentList:
    group = PaymentPlanFactory(
        status=PaymentPlan.Status.ABORTED,
        background_action_status=PaymentPlan.BackgroundActionStatus.REBUILDING,
    )
    return PaymentListFactory(
        program_cycle=group.cycle,
        payment_plan=group,
        status=PaymentList.Status.ABORTED,
        background_action_status=PaymentList.BackgroundActionStatus.REBUILDING,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )


@pytest.fixture
def second_rebuilding_group_plan(rebuilding_group_plan: PaymentList) -> PaymentList:
    return PaymentListFactory(
        program_cycle=rebuilding_group_plan.program_cycle,
        payment_plan=rebuilding_group_plan.payment_plan,
        status=PaymentList.Status.ABORTED,
        background_action_status=PaymentList.BackgroundActionStatus.REBUILDING,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_PENDING,
    )


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
def test_refresh_payees_task_opens_group_after_its_last_plan(
    mock_refresh_payees: Mock,
    rebuilding_group_plan: PaymentList,
) -> None:
    queue_and_run_retry_task(payment_list_refresh_payees_async_task, rebuilding_group_plan)

    group = rebuilding_group_plan.payment_plan
    group.refresh_from_db()
    assert group.status == PaymentPlan.Status.OPEN
    assert group.background_action_status is None


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
def test_refresh_payees_task_keeps_group_rebuilding_while_another_plan_is_aborted(
    mock_refresh_payees: Mock,
    rebuilding_group_plan: PaymentList,
    second_rebuilding_group_plan: PaymentList,
) -> None:
    queue_and_run_retry_task(payment_list_refresh_payees_async_task, rebuilding_group_plan)

    group = rebuilding_group_plan.payment_plan
    group.refresh_from_db()
    rebuilding_group_plan.refresh_from_db()
    assert rebuilding_group_plan.status == PaymentList.Status.OPEN
    assert group.status == PaymentPlan.Status.ABORTED
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.REBUILDING


def test_mark_payment_list_rebuild_error_marks_its_group(rebuilding_group_plan: PaymentList) -> None:
    job = AsyncRetryJob(config={"payment_list_id": str(rebuilding_group_plan.id), "user_id": None})

    mark_payment_list_rebuild_error(job, Exception("refresh failed"))

    group = rebuilding_group_plan.payment_plan
    group.refresh_from_db()
    rebuilding_group_plan.refresh_from_db()
    assert rebuilding_group_plan.background_action_status == PaymentList.BackgroundActionStatus.REBUILD_ERROR
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.REBUILD_ERROR


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
def test_refresh_payees_task_skips_plan_that_is_no_longer_aborted(
    mock_refresh_payees: Mock,
    rebuilding_regular_plan: PaymentList,
) -> None:
    rebuilding_regular_plan.status = PaymentList.Status.OPEN
    rebuilding_regular_plan.background_action_status = None
    rebuilding_regular_plan.build_status = PaymentList.BuildStatus.BUILD_STATUS_OK
    rebuilding_regular_plan.save()

    queue_and_run_retry_task(payment_list_refresh_payees_async_task, rebuilding_regular_plan)

    rebuilding_regular_plan.refresh_from_db()
    assert rebuilding_regular_plan.status == PaymentList.Status.OPEN
    assert rebuilding_regular_plan.build_status == PaymentList.BuildStatus.BUILD_STATUS_OK
    mock_refresh_payees.assert_not_called()


def test_reactivate_abort_rejected_while_rebuilding(rebuilding_regular_plan: PaymentList) -> None:
    with pytest.raises(ValidationError, match="Another background action is already in progress."):
        PaymentListService(rebuilding_regular_plan).reactivate_abort()

    rebuilding_regular_plan.refresh_from_db()
    assert rebuilding_regular_plan.status == PaymentList.Status.ABORTED
    assert rebuilding_regular_plan.background_action_status == PaymentList.BackgroundActionStatus.REBUILDING
    assert not AsyncRetryJob.objects.exists()


def test_reactivate_abort_from_rebuild_error_queues_rebuild_again(
    rebuild_error_regular_plan: PaymentList,
    django_capture_on_commit_callbacks: Any,
) -> None:
    with (
        patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True),
        django_capture_on_commit_callbacks(execute=True),
    ):
        PaymentListService(rebuild_error_regular_plan).reactivate_abort()

    rebuild_error_regular_plan.refresh_from_db()
    assert rebuild_error_regular_plan.status == PaymentList.Status.ABORTED
    assert rebuild_error_regular_plan.background_action_status == PaymentList.BackgroundActionStatus.REBUILDING
    assert rebuild_error_regular_plan.build_status == PaymentList.BuildStatus.BUILD_STATUS_PENDING
    assert AsyncRetryJob.objects.count() == 1


def test_refresh_payees_keeps_payments_and_clears_entitlements(
    aborted_regular_plan: PaymentList,
    entitled_payment: Payment,
    score_removed_payment: Payment,
) -> None:
    payment_list = aborted_regular_plan
    stale_snapshot_pk = entitled_payment.household_snapshot.pk

    PaymentListService(payment_list).reactivate_abort()
    queue_and_run_retry_task(payment_list_refresh_payees_async_task, payment_list)

    payment_list.refresh_from_db()
    entitled_payment.refresh_from_db()
    score_removed_payment.refresh_from_db()
    assert payment_list.status == PaymentList.Status.OPEN
    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_OK
    assert payment_list.background_action_status is None
    assert payment_list.total_entitled_quantity == Decimal("0.00")
    assert set(Payment.all_objects.filter(parent=payment_list).values_list("pk", flat=True)) == {
        entitled_payment.pk,
        score_removed_payment.pk,
    }
    assert entitled_payment.entitlement_quantity is None
    assert entitled_payment.entitlement_quantity_usd is None
    assert entitled_payment.entitlement_date is None
    assert entitled_payment.conflicted is False
    assert entitled_payment.status == Payment.STATUS_PENDING
    assert entitled_payment.currency.code == "AFN"
    assert entitled_payment.household_snapshot.pk != stale_snapshot_pk
    assert "stale" not in entitled_payment.household_snapshot.snapshot_data
    assert score_removed_payment.is_removed is True
    assert score_removed_payment.vulnerability_score == Decimal("1.000")


def test_refresh_payees_resolves_current_collector(
    aborted_regular_plan: PaymentList,
    entitled_payment: Payment,
    new_primary_collector: Any,
) -> None:
    PaymentListService(aborted_regular_plan).reactivate_abort()
    queue_and_run_retry_task(payment_list_refresh_payees_async_task, aborted_regular_plan)

    entitled_payment.refresh_from_db()
    assert entitled_payment.collector == new_primary_collector
    assert entitled_payment.collector_type == ROLE_PRIMARY


def test_refresh_payees_keeps_excluded_payment_not_eligible(
    aborted_regular_plan: PaymentList,
    excluded_payment: Payment,
) -> None:
    PaymentListService(aborted_regular_plan).reactivate_abort()
    queue_and_run_retry_task(payment_list_refresh_payees_async_task, aborted_regular_plan)

    excluded_payment.refresh_from_db()
    assert excluded_payment.status == Payment.STATUS_NOT_ELIGIBLE
    assert excluded_payment.excluded is True
    assert excluded_payment.has_valid_wallet is True


@pytest.mark.parametrize(
    "plan_type",
    [
        pytest.param(PaymentList.PlanType.FOLLOW_UP, id="follow-up"),
        pytest.param(PaymentList.PlanType.TOP_UP, id="top-up"),
        pytest.param(PaymentList.PlanType.TOP_UP_AMENDMENT, id="top-up-amendment"),
    ],
)
def test_reactivate_abort_of_child_plan_keeps_its_payments(
    plan_type: str,
    aborted_child_plan_payment: Payment,
    django_capture_on_commit_callbacks: Any,
) -> None:
    payment_list = aborted_child_plan_payment.parent

    with django_capture_on_commit_callbacks(execute=True):
        PaymentListService(payment_list).reactivate_abort()

    payment_list.refresh_from_db(fields=["status", "build_status"])
    assert payment_list.status == PaymentList.Status.OPEN
    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_OK
    assert list(Payment.all_objects.filter(parent=payment_list).values_list("pk", "entitlement_quantity")) == [
        (aborted_child_plan_payment.pk, Decimal("25.00"))
    ]


@pytest.mark.parametrize(
    "plan_type",
    [
        pytest.param(PaymentList.PlanType.FOLLOW_UP, id="follow-up"),
        pytest.param(PaymentList.PlanType.TOP_UP, id="top-up"),
        pytest.param(PaymentList.PlanType.TOP_UP_AMENDMENT, id="top-up-amendment"),
    ],
)
def test_reactivate_abort_of_child_plan_clears_lock_conflicts(
    plan_type: str,
    aborted_child_plan_conflicted_payment: Payment,
) -> None:
    payment_list = aborted_child_plan_conflicted_payment.parent

    PaymentListService(payment_list).reactivate_abort()

    payment_list.refresh_from_db()
    aborted_child_plan_conflicted_payment.refresh_from_db()
    assert aborted_child_plan_conflicted_payment.conflicted is False
    assert aborted_child_plan_conflicted_payment.status == Payment.STATUS_PENDING
    assert payment_list.total_households_count == 1


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
def test_payment_list_refresh_payees_marks_failed(
    mock_retry: Mock,
    mock_refresh_payees: Mock,
    rebuilding_regular_plan: PaymentList,
) -> None:
    mock_refresh_payees.side_effect = Exception("test")
    mock_retry.side_effect = Retry("retry")
    with pytest.raises(Retry):
        queue_and_run_retry_task(payment_list_refresh_payees_async_task, rebuilding_regular_plan)

    rebuilding_regular_plan.refresh_from_db()
    assert rebuilding_regular_plan.status == PaymentList.Status.ABORTED
    assert rebuilding_regular_plan.build_status == PaymentList.BuildStatus.BUILD_STATUS_FAILED
    assert rebuilding_regular_plan.background_action_status == PaymentList.BackgroundActionStatus.REBUILDING


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
def test_payment_list_refresh_payees_marks_rebuild_error_when_retries_exhausted(
    mock_refresh_payees: Mock,
    rebuilding_regular_plan: PaymentList,
) -> None:
    mock_refresh_payees.side_effect = Exception("test")
    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        payment_list_refresh_payees_async_task(rebuilding_regular_plan)
    job = AsyncRetryJob.objects.latest("pk")

    with pytest.raises(Exception, match="test"):
        async_retry_job_task.apply((job._meta.label_lower, job.pk, job.version)).get()

    rebuilding_regular_plan.refresh_from_db()
    assert rebuilding_regular_plan.status == PaymentList.Status.ABORTED
    assert rebuilding_regular_plan.build_status == PaymentList.BuildStatus.BUILD_STATUS_FAILED
    assert rebuilding_regular_plan.background_action_status == PaymentList.BackgroundActionStatus.REBUILD_ERROR


@pytest.mark.enable_activity_log
@patch("hope.apps.payment.services.payment_list_services.PaymentListService.refresh_payees")
def test_payment_list_refresh_payees_logs_rebuild_error(
    mock_refresh_payees: Mock,
    rebuilding_regular_plan: PaymentList,
    user: User,
) -> None:
    mock_refresh_payees.side_effect = Exception("test")
    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        payment_list_refresh_payees_async_task(rebuilding_regular_plan, str(user.pk))
    job = AsyncRetryJob.objects.latest("pk")

    with pytest.raises(Exception, match="test"):
        async_retry_job_task.apply((job._meta.label_lower, job.pk, job.version)).get()

    log = LogEntry.objects.get(object_id=rebuilding_regular_plan.pk)
    assert log.action == LogEntry.UPDATE
    assert log.user == user
    assert log.changes == {"background_action_status": {"from": "REBUILDING", "to": "REBUILD_ERROR"}}


@patch("hope.models.payment_list.PaymentList.update_money_fields")
@patch("hope.apps.payment.services.payment_list_services.PaymentListService.full_rebuild")
def test_payment_list_full_rebuild_updates_money_fields_when_requested(
    mock_full_rebuild: Mock,
    mock_update_money_fields: Mock,
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_OPEN,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_FAILED,
    )
    PaymentFactory(parent=payment_list)

    queue_and_run_retry_task(payment_list_full_rebuild_async_task, payment_list, True)

    mock_full_rebuild.assert_called_once()
    mock_update_money_fields.assert_called_once()


@patch("hope.apps.payment.services.payment_list_services.PaymentListService.full_rebuild")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
def test_payment_list_full_rebuild_retry_exception_handling(mock_retry: Mock, mock_full_rebuild: Mock) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_LOCKED,
        build_status=PaymentList.BuildStatus.BUILD_STATUS_OK,
    )
    PaymentFactory(parent=payment_list)
    mock_full_rebuild.side_effect = Exception("test")
    mock_retry.side_effect = Retry("retry")
    with pytest.raises(Retry):
        queue_and_run_retry_task(payment_list_full_rebuild_async_task, payment_list)

    mock_retry.assert_called_once()
    payment_list.refresh_from_db()
    assert payment_list.build_status == PaymentList.BuildStatus.BUILD_STATUS_FAILED


@patch("hope.apps.payment.xlsx.xlsx_payment_list_export_service.XlsxPaymentListExportService.save_xlsx_file")
def test_create_payment_list_xlsx_action_marks_error_on_exception(
    mock_save_xlsx_file: Mock,
    user,
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        background_action_status=PaymentList.BackgroundActionStatus.XLSX_EXPORTING,
    )
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.create_payment_list_xlsx_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "user_id": str(user.pk)},
    )
    mock_save_xlsx_file.side_effect = Exception("xlsx failed")

    with pytest.raises(Exception, match="xlsx failed"):
        create_payment_list_xlsx_async_task_action(job)

    payment_list.refresh_from_db(fields=["background_action_status"])
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.XLSX_EXPORT_ERROR


@patch("hope.apps.payment.celery_tasks.send_email_notification")
@patch("hope.apps.payment.xlsx.xlsx_verification_export_service.XlsxVerificationExportService.save_xlsx_file")
def test_create_payment_verification_plan_xlsx_action_saves_file_and_sends_email(
    mock_save_xlsx_file: Mock,
    mock_send_email: Mock,
    user,
) -> None:
    payment_verification_plan = PaymentVerificationPlanFactory(
        verification_channel=PaymentVerificationPlan.VERIFICATION_CHANNEL_XLSX
    )
    payment_verification_plan.business_area.enable_email_notification = True
    payment_verification_plan.business_area.save(update_fields=["enable_email_notification"])
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.create_payment_verification_plan_xlsx_async_task_action",
        config={"payment_verification_plan_id": str(payment_verification_plan.pk), "user_id": str(user.pk)},
    )

    create_payment_verification_plan_xlsx_async_task_action(job)

    payment_verification_plan.refresh_from_db(fields=["xlsx_file_exporting"])
    assert payment_verification_plan.xlsx_file_exporting is False
    mock_save_xlsx_file.assert_called_once_with(user)
    mock_send_email.assert_called_once()


@patch("hope.apps.payment.celery_tasks.send_email_notification")
@patch("hope.apps.payment.xlsx.xlsx_verification_export_service.XlsxVerificationExportService.save_xlsx_file")
def test_create_payment_verification_plan_xlsx_action_skips_save_when_file_exists_and_email_is_disabled(
    mock_save_xlsx_file: Mock,
    mock_send_email: Mock,
    user,
) -> None:
    payment_verification_plan = PaymentVerificationPlanFactory(
        verification_channel=PaymentVerificationPlan.VERIFICATION_CHANNEL_XLSX
    )
    payment_verification_plan.business_area.enable_email_notification = False
    payment_verification_plan.business_area.save(update_fields=["enable_email_notification"])
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.create_payment_verification_plan_xlsx_async_task_action",
        config={"payment_verification_plan_id": str(payment_verification_plan.pk), "user_id": str(user.pk)},
    )

    with patch.object(
        PaymentVerificationPlan,
        "has_xlsx_payment_verification_plan_file",
        new_callable=PropertyMock,
        return_value=True,
    ):
        create_payment_verification_plan_xlsx_async_task_action(job)

    payment_verification_plan.refresh_from_db(fields=["xlsx_file_exporting"])
    assert payment_verification_plan.xlsx_file_exporting is False
    mock_save_xlsx_file.assert_not_called()
    mock_send_email.assert_not_called()


@patch("hope.apps.payment.celery_tasks.send_email_notification_on_commit")
@patch("hope.apps.payment.xlsx.xlsx_payment_list_export_service.XlsxPaymentListExportService.save_xlsx_file")
def test_create_payment_list_xlsx_action_sends_email_when_enabled(
    mock_save_xlsx_file: Mock,
    mock_send_email_on_commit: Mock,
    payment_list: PaymentList,
    user,
) -> None:
    payment_list.business_area.enable_email_notification = True
    payment_list.business_area.save(update_fields=["enable_email_notification"])
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.create_payment_list_xlsx_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "user_id": str(user.pk)},
    )

    create_payment_list_xlsx_async_task_action(job)

    mock_save_xlsx_file.assert_called_once_with(user)
    mock_send_email_on_commit.assert_called_once()


@patch("hope.apps.payment.celery_tasks.send_email_notification_on_commit")
@patch("hope.apps.payment.xlsx.xlsx_payment_list_export_service.XlsxPaymentListExportService.save_xlsx_file")
def test_create_payment_list_xlsx_action_skips_email_when_disabled(
    mock_save_xlsx_file: Mock,
    mock_send_email_on_commit: Mock,
    payment_list: PaymentList,
    user,
) -> None:
    payment_list.business_area.enable_email_notification = False
    payment_list.business_area.save(update_fields=["enable_email_notification"])
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.create_payment_list_xlsx_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "user_id": str(user.pk)},
    )

    create_payment_list_xlsx_async_task_action(job)

    mock_save_xlsx_file.assert_called_once_with(user)
    mock_send_email_on_commit.assert_not_called()


def test_get_sync_run_rapid_pro_task_queues_retry_job(django_capture_on_commit_callbacks) -> None:
    with patch("hope.apps.payment.celery_tasks.PeriodicAsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            get_sync_run_rapid_pro_async_task()

    job = PeriodicAsyncRetryJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert job.action == "hope.apps.payment.celery_tasks.get_sync_run_rapid_pro_async_task_action"
    assert job.config == {}
    assert job.group_key == "payment"
    assert job.description == "Sync RapidPro verification runs"
    mock_queue.assert_called_once()


@patch("hope.apps.payment.celery_tasks.CheckRapidProVerificationTask.execute")
def test_get_sync_run_rapid_pro_task_action_executes_check(mock_execute: Mock) -> None:
    get_sync_run_rapid_pro_async_task_action()

    mock_execute.assert_called_once()


@patch("hope.models.payment_list.PaymentList.update_money_fields")
@patch("hope.apps.payment.celery_tasks.get_owner_unore_exchange_rate")
def test_owner_rate_recalculation_updates_rate_change_date(
    mock_get_exchange_rate: Mock,
    mock_update_money_fields: Mock,
) -> None:
    original_last_changed_on = dt.date(2020, 1, 1)
    group = PaymentPlanFactory(exchange_rate=Decimal("0.1"), exchange_rate_last_changed_on=original_last_changed_on)
    payment_list = PaymentListFactory(
        status=PaymentList.Status.ACCEPTED,
        program_cycle=group.cycle,
        payment_plan=group,
    )
    payment_list.refresh_from_db()
    assert payment_list.exchange_rate == Decimal("0.10000000")
    payment = PaymentFactory(parent=payment_list, entitlement_quantity=100)

    mock_get_exchange_rate.return_value = 1.25

    queue_and_run_retry_task(recalculate_owner_exchange_rate_async_task, owner=payment_list.payment_plan)
    payment_list.refresh_from_db()
    group.refresh_from_db()
    assert payment_list.exchange_rate == 1.25
    assert group.exchange_rate_last_changed_on == timezone.now().date()

    payment.refresh_from_db()
    assert payment.entitlement_quantity_usd == Decimal("80.00")

    mock_update_money_fields.assert_called_once()


@patch("hope.apps.payment.celery_tasks.get_owner_unore_exchange_rate", return_value=2.0)
def test_release_recalculates_all_plans_using_one_owner_rate(
    mock_unore_rate: Mock, owner_with_two_payment_lists
) -> None:
    group, first_payment, second_payment = owner_with_two_payment_lists
    first_currency_id = first_payment.currency_id

    queue_and_run_retry_task(recalculate_owner_exchange_rate_async_task, owner=group)

    group.refresh_from_db()
    first_payment.refresh_from_db()
    second_payment.refresh_from_db()
    assert group.exchange_rate == Decimal("2.00000000")
    assert group.exchange_rate_last_changed_on == timezone.now().date()
    assert group.background_action_status is None
    assert first_payment.entitlement_quantity_usd == Decimal("50.00")
    assert second_payment.entitlement_quantity_usd == Decimal("40.00")
    assert first_payment.delivered_quantity_usd == Decimal("10.00")
    assert first_payment.currency_id == first_currency_id
    mock_unore_rate.assert_called_once()


def test_stored_owner_rate_recalculates_delivered_usd(owner_with_two_payment_lists) -> None:
    group, first_payment, _ = owner_with_two_payment_lists

    queue_and_run_retry_task(
        recalculate_owner_exchange_rate_async_task,
        owner=group,
        fetch_unore_rate=False,
    )

    first_payment.refresh_from_db()
    group.refresh_from_db()
    assert first_payment.entitlement_quantity_usd == Decimal("100.00")
    assert first_payment.delivered_quantity_usd == Decimal("20.00")
    assert group.exchange_rate_last_changed_on == dt.date(2020, 1, 1)


@pytest.mark.parametrize("unore_rate", [1.0, 1.000000004])
@patch("hope.apps.payment.celery_tasks.get_owner_unore_exchange_rate")
def test_dispersion_date_refresh_keeps_change_date_when_rate_is_unchanged(
    mock_unore_rate: Mock, owner_with_two_payment_lists, unore_rate: float
) -> None:
    group, first_payment, _ = owner_with_two_payment_lists
    original_last_changed_on = group.exchange_rate_last_changed_on
    PaymentPlanService(group).assign_dispersion_dates(dt.date(2099, 2, 1), dt.date(2099, 2, 28))
    group.save(update_fields=["dispersion_start_date", "dispersion_end_date"])
    mock_unore_rate.return_value = unore_rate

    queue_and_run_retry_task(recalculate_owner_exchange_rate_async_task, owner=group)

    group.refresh_from_db()
    first_payment.refresh_from_db()
    assert group.exchange_rate == Decimal("1.00000000")
    assert group.exchange_rate_last_changed_on == original_last_changed_on
    assert first_payment.entitlement_quantity_usd == Decimal("100.00")
    mock_unore_rate.assert_called_once()


@pytest.fixture
def queued_owner_rate_job(owner_with_two_payment_lists) -> AsyncRetryJob:
    group, _, _ = owner_with_two_payment_lists
    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        recalculate_owner_exchange_rate_async_task(group)
    return AsyncRetryJob.objects.latest("pk")


@patch("hope.apps.payment.celery_tasks.get_owner_unore_exchange_rate", return_value=None)
def test_missing_unore_rate_marks_owner_error(
    mock_unore_rate: Mock, owner_with_two_payment_lists, queued_owner_rate_job: AsyncRetryJob
) -> None:
    group, first_payment, _ = owner_with_two_payment_lists

    with pytest.raises(ValueError, match="positive exchange rate"):
        async_retry_job_task.apply(
            (queued_owner_rate_job._meta.label_lower, queued_owner_rate_job.pk, queued_owner_rate_job.version)
        ).get()

    group.refresh_from_db()
    first_payment.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR
    assert first_payment.entitlement_quantity_usd is None
    assert mock_unore_rate.call_count == 4


@patch("hope.models.async_job.AsyncRetryJob.queue")
def test_owner_rate_recalculation_marks_owner_busy_before_queue(
    mock_queue: Mock, owner_with_two_payment_lists, django_capture_on_commit_callbacks
) -> None:
    group, _, _ = owner_with_two_payment_lists

    with django_capture_on_commit_callbacks(execute=True):
        recalculate_owner_exchange_rate_async_task(group)

    group.refresh_from_db()
    job = AsyncRetryJob.objects.latest("pk")
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.RECALCULATING
    assert job.config["on_failure_action"] == (
        "hope.apps.payment.celery_tasks.mark_owner_exchange_rate_recalculation_error"
    )
    mock_queue.assert_called_once()


@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
def test_owner_rate_recalculation_keeps_owner_busy_while_retrying(mock_retry: Mock, payment_list) -> None:
    mock_retry.side_effect = Retry("retry")
    with patch("hope.apps.payment.celery_tasks.get_owner_unore_exchange_rate", side_effect=Exception("test")):
        with pytest.raises(Retry):
            queue_and_run_retry_task(recalculate_owner_exchange_rate_async_task, owner=payment_list.payment_plan)

    mock_retry.assert_called_once()
    payment_list.payment_plan.refresh_from_db()
    assert payment_list.payment_plan.background_action_status == PaymentPlan.BackgroundActionStatus.RECALCULATING


@pytest.fixture
def queued_instruction_rate_job(follow_up_instruction) -> AsyncRetryJob:
    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        recalculate_owner_exchange_rate_async_task(follow_up_instruction)
    return AsyncRetryJob.objects.latest("pk")


def test_owner_rate_recalculation_failure_marks_instruction_after_retries(
    follow_up_instruction, queued_instruction_rate_job: AsyncRetryJob
) -> None:
    mark_owner_exchange_rate_recalculation_error(queued_instruction_rate_job, TimeoutError("UNORE timeout"))

    follow_up_instruction.refresh_from_db()
    assert (
        follow_up_instruction.background_action_status
        == follow_up_instruction.BackgroundActionStatus.RECALCULATING_ERROR
    )


@pytest.fixture
def superseded_group_rate_job(queued_owner_rate_job: AsyncRetryJob, owner_with_two_payment_lists) -> AsyncRetryJob:
    group, _, _ = owner_with_two_payment_lists
    group.background_action_status = None
    group.save(update_fields=["background_action_status", "updated_at"])
    return queued_owner_rate_job


def test_owner_rate_recalculation_failure_does_not_change_superseded_owner(
    owner_with_two_payment_lists, superseded_group_rate_job: AsyncRetryJob
) -> None:
    group, _, _ = owner_with_two_payment_lists

    mark_owner_exchange_rate_recalculation_error(superseded_group_rate_job, TimeoutError("UNORE timeout"))

    group.refresh_from_db()
    assert group.background_action_status is None


@patch("hope.apps.payment.services.payment_list_services.PaymentListService")
def test_periodic_send_payment_list_reconciliation_overdue_emails(
    mock_service_cls: Mock,
) -> None:
    queue_and_run_retry_task(
        periodic_send_payment_list_reconciliation_overdue_emails_async_task,
        job_model=PeriodicAsyncRetryJob,
    )
    mock_service_cls.send_reconciliation_overdue_emails.assert_called_once()


@patch("hope.apps.payment.celery_tasks.logger")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
@patch("hope.apps.payment.services.payment_list_services.PaymentListService.send_reconciliation_overdue_emails")
def test_periodic_send_payment_list_reconciliation_overdue_emails_retries_on_exception(
    mock_send_reconciliation: Mock,
    mock_retry: Mock,
    mock_logger: Mock,
) -> None:
    error = Exception("test")
    mock_send_reconciliation.side_effect = error
    mock_retry.side_effect = Retry("retry")

    with pytest.raises(Retry):
        queue_and_run_retry_task(
            periodic_send_payment_list_reconciliation_overdue_emails_async_task,
            job_model=PeriodicAsyncRetryJob,
        )

    mock_logger.exception.assert_not_called()
    mock_retry.assert_called_once_with(exc=error)


@patch("hope.apps.payment.services.payment_list_services.PaymentListService")
def test_send_payment_list_reconciliation_overdue_email(mock_service_cls: Mock, payment_list: PaymentList) -> None:
    mock_service = mock_service_cls.return_value
    queue_and_run_retry_task(send_payment_list_reconciliation_overdue_email_async_task, payment_list)
    mock_service.send_reconciliation_overdue_email_for_pp.assert_called_once()


@patch("hope.apps.payment.celery_tasks.logger")
def test_payment_list_apply_engine_rule_failure_if_rule_commit_not_released(mock_logger: Mock) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        background_action_status=PaymentList.BackgroundActionStatus.RULE_ENGINE_RUN,
    )
    rule = RuleFactory(name="test_rule", type=Rule.TYPE_PAYMENT_LIST)
    rule_commit = RuleCommitFactory(definition="result.value=Decimal('500')", rule=rule, is_release=False)

    assert rule_commit.is_release is False
    queue_and_run_retry_task(payment_list_apply_engine_rule_async_task, payment_list, rule)

    mock_logger.error.assert_called_once_with("PaymentList Run Engine Rule Error no RuleCommit")

    payment_list.refresh_from_db(fields=["background_action_status"])
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.RULE_ENGINE_ERROR

    rule_commit.is_release = True
    rule_commit.save()
    rule_commit.refresh_from_db(fields=["is_release"])

    assert rule_commit.is_release is True
    queue_and_run_retry_task(payment_list_apply_engine_rule_async_task, payment_list, rule)

    payment_list.refresh_from_db(fields=["background_action_status", "steficon_rule_id"])
    assert str(payment_list.steficon_rule_id) == str(rule_commit.id)
    assert payment_list.background_action_status is None


@patch("hope.apps.payment.celery_tasks.get_quantity_in_usd", return_value=Decimal("250.00"))
def test_payment_list_apply_engine_rule_action_updates_payments_and_entitlement_date(
    mock_get_quantity_in_usd: Mock,
) -> None:
    group = PaymentPlanFactory(
        currency=CurrencyFactory(code="PLN", name="Polish Zloty"), exchange_rate=Decimal("2.00000000")
    )
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        program_cycle=group.cycle,
        payment_plan=group,
        background_action_status=PaymentList.BackgroundActionStatus.RULE_ENGINE_RUN,
    )
    payment = PaymentFactory(parent=payment_list, entitlement_quantity=Decimal(0))
    rule = RuleFactory(name="test_rule", type=Rule.TYPE_PAYMENT_LIST)
    rule_commit = RuleCommitFactory(definition="result.value=Decimal('500')", rule=rule, is_release=True)
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.payment_list_apply_engine_rule_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "engine_rule_id": str(rule.pk)},
    )

    payment_list_apply_engine_rule_async_task_action(job)

    payment.refresh_from_db()
    payment_list.refresh_from_db(fields=["background_action_status", "steficon_rule_id", "steficon_applied_date"])
    assert payment.entitlement_quantity == Decimal(500)
    assert payment.entitlement_quantity_usd == Decimal("250.00")
    assert payment.entitlement_date is not None
    assert payment_list.steficon_applied_date is not None
    assert payment_list.background_action_status is None
    assert str(payment_list.steficon_rule_id) == str(rule_commit.id)
    mock_get_quantity_in_usd.assert_called_once()


@pytest.fixture
def first_entitlement_rule_job(db: Any) -> tuple[PaymentPlan, Payment, AsyncRetryJob]:
    group = PaymentPlanFactory(currency=CurrencyFactory(code="PLN", name="Polish Zloty"))
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        program_cycle=group.cycle,
        payment_plan=group,
        background_action_status=PaymentList.BackgroundActionStatus.RULE_ENGINE_RUN,
    )
    payment = PaymentFactory(parent=payment_list, entitlement_quantity=None)
    rule = RuleFactory(name="rate_rule", type=Rule.TYPE_PAYMENT_LIST)
    RuleCommitFactory(
        definition="result.value=context['payment_list'].exchange_rate * Decimal('500')", rule=rule, is_release=True
    )
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.payment_list_apply_engine_rule_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "engine_rule_id": str(rule.pk)},
    )
    return group, payment, job


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=2.0)
def test_first_entitlement_rule_can_use_applied_exchange_rate(
    mock_unore_rate: Mock, first_entitlement_rule_job: tuple[PaymentPlan, Payment, AsyncRetryJob]
) -> None:
    group, payment, job = first_entitlement_rule_job

    payment_list_apply_engine_rule_async_task_action(job)

    group.refresh_from_db()
    payment.refresh_from_db()
    assert group.exchange_rate == Decimal("2.00000000")
    assert payment.entitlement_quantity == Decimal("1000.00")
    assert payment.entitlement_quantity_usd == Decimal("500.00")
    mock_unore_rate.assert_called_once()


@patch("hope.apps.payment.utils.get_owner_unore_exchange_rate", return_value=1.0)
@patch("hope.apps.payment.celery_tasks.logger")
@patch("hope.models.rule.RuleCommit.execute", side_effect=Exception("rule failure"))
def test_payment_list_apply_engine_rule_action_sets_error_status_on_exception(
    mock_execute: Mock,
    mock_logger: Mock,
    mock_unore_rate: Mock,
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        background_action_status=PaymentList.BackgroundActionStatus.RULE_ENGINE_RUN,
    )
    PaymentFactory(parent=payment_list)
    rule = RuleFactory(name="test_rule", type=Rule.TYPE_PAYMENT_LIST)
    RuleCommitFactory(definition="result.value=Decimal('500')", rule=rule, is_release=True)
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.payment_list_apply_engine_rule_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "engine_rule_id": str(rule.pk)},
    )

    with pytest.raises(Exception, match="rule failure"):
        payment_list_apply_engine_rule_async_task_action(job)

    payment_list.refresh_from_db(fields=["background_action_status"])
    payment_list.payment_plan.refresh_from_db(fields=["exchange_rate"])
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.RULE_ENGINE_ERROR
    assert payment_list.payment_plan.exchange_rate == Decimal("1.00000000")
    mock_execute.assert_called_once()
    mock_unore_rate.assert_called_once()
    mock_logger.exception.assert_called_once_with("PaymentList Run Engine Rule Error")


@pytest.fixture
def xlsx_import_payment_list_with_rate() -> PaymentList:
    payment_plan = PaymentPlanFactory(exchange_rate=Decimal("1.00000000"))
    return PaymentListFactory(
        payment_plan=payment_plan,
        program_cycle=payment_plan.cycle,
        status=PaymentList.Status.LOCKED,
        background_action_status=PaymentList.BackgroundActionStatus.XLSX_IMPORTING_ENTITLEMENTS,
    )


@patch("hope.apps.payment.xlsx.xlsx_payment_list_import_service.XlsxPaymentListImportService")
@patch("hope.models.payment_list.PaymentList.update_money_fields")
@patch("hope.models.payment_list.PaymentList.remove_export_files")
def test_import_payment_list_from_xlsx(
    mock_remove_export_files: Mock,
    mock_update_money_fields: Mock,
    mock_service_cls: Mock,
    user,
    xlsx_import_payment_list_with_rate: PaymentList,
) -> None:
    payment_list = xlsx_import_payment_list_with_rate
    file_temp = FileTempFactory(
        object_id=payment_list.pk,
        content_type=get_content_type_for_model(payment_list),
        created_by=user,
    )
    payment_list.imported_file = file_temp
    payment_list.save(update_fields=["imported_file"])
    payment_list.refresh_from_db()

    mock_service = mock_service_cls.return_value
    queue_and_run_retry_task(import_payment_list_from_xlsx_async_task, payment_list)

    payment_list.refresh_from_db(fields=["background_action_status", "imported_file_date"])
    assert payment_list.background_action_status is None
    assert payment_list.imported_file_date is not None
    mock_service_cls.assert_called_once()
    assert mock_service_cls.call_args[0][0].id == payment_list.id
    assert mock_service_cls.call_args[0][1].name == payment_list.imported_file.file.name
    mock_service.open_workbook.assert_called_once()
    assert mock_service.entitlement_exchange_rate == Decimal("1.00000000")
    mock_service.import_payment_list.assert_called_once()
    mock_remove_export_files.assert_called_once()
    mock_update_money_fields.assert_called_once()


@patch("hope.apps.payment.celery_tasks.logger")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
@patch("hope.apps.payment.xlsx.xlsx_payment_list_import_service.XlsxPaymentListImportService")
def test_import_payment_list_from_xlsx_missing_file_error(
    mock_service_cls: Mock,
    mock_retry: Mock,
    mock_logger: Mock,
) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        background_action_status=PaymentList.BackgroundActionStatus.XLSX_IMPORTING_ENTITLEMENTS,
    )
    mock_retry.side_effect = Retry("retry")

    with pytest.raises(Retry):
        queue_and_run_retry_task(import_payment_list_from_xlsx_async_task, payment_list)

    mock_service_cls.assert_not_called()
    mock_logger.exception.assert_not_called()
    mock_retry.assert_called_once()
    error = mock_retry.call_args.kwargs.get("exc")
    assert error is not None
    assert str(error).startswith("Error import from xlsx, file does not exist for Payment List ID")


@patch("hope.apps.payment.celery_tasks.logger")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
@patch("hope.apps.payment.xlsx.xlsx_payment_list_import_service.XlsxPaymentListImportService")
def test_import_payment_list_from_xlsx_import_error_retries(
    mock_service_cls: Mock,
    mock_retry: Mock,
    mock_logger: Mock,
    user,
    xlsx_import_payment_list_with_rate: PaymentList,
) -> None:
    payment_list = xlsx_import_payment_list_with_rate
    file_temp = FileTempFactory(
        object_id=payment_list.pk,
        content_type=get_content_type_for_model(payment_list),
        created_by=user,
    )
    payment_list.imported_file = file_temp
    payment_list.save(update_fields=["imported_file"])

    mock_service = mock_service_cls.return_value
    mock_service.import_payment_list.side_effect = Exception("test")
    mock_retry.side_effect = Retry("retry")

    with pytest.raises(Retry):
        queue_and_run_retry_task(import_payment_list_from_xlsx_async_task, payment_list)

    payment_list.refresh_from_db(fields=["background_action_status"])
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.XLSX_IMPORT_ERROR
    mock_service.open_workbook.assert_called_once()
    mock_logger.exception.assert_called_once_with("PaymentList Error import from xlsx")
    mock_retry.assert_called_once()


def test_import_payment_plan_fsp_extra_fields_action_clears_status_and_logs_change(
    fsp_extra_fields_import_task_context,
) -> None:
    context = fsp_extra_fields_import_task_context
    with (
        patch(
            "hope.apps.payment.xlsx.xlsx_payment_plan_fsp_extra_fields_import_service."
            "XlsxPaymentPlanFspExtraFieldsImportService"
        ) as mock_service_cls,
        patch("hope.apps.payment.celery_tasks.set_sentry_business_area_tag") as mock_set_sentry_tag,
        patch("hope.apps.payment.celery_tasks.log_payment_plan_change") as mock_log_group_change,
    ):
        result = import_payment_plan_fsp_extra_fields_from_xlsx_async_task_action(context["job"])

    context["payment_plan"].refresh_from_db(fields=["background_action_status"])
    assert result is True
    assert context["payment_plan"].background_action_status is None
    mock_set_sentry_tag.assert_called_once_with(context["payment_plan"].cycle.program.business_area.name)
    service_payment_plan, service_file = mock_service_cls.call_args.args
    assert service_payment_plan.pk == context["payment_plan"].pk
    assert service_file.name == context["file_temp"].file.name
    mock_service_cls.return_value.open_workbook.assert_called_once_with()
    mock_service_cls.return_value.import_payment_list.assert_called_once_with(str(context["user"].pk))
    logged_group, old_payment_plan, logged_user_id = mock_log_group_change.call_args.args
    assert logged_group.background_action_status is None
    assert (
        old_payment_plan.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_FSP_EXTRA_FIELDS
    )
    assert logged_user_id == str(context["user"].pk)


def test_import_payment_plan_fsp_extra_fields_action_sets_error_status_and_reraises(
    fsp_extra_fields_import_task_context,
) -> None:
    context = fsp_extra_fields_import_task_context
    with (
        patch(
            "hope.apps.payment.xlsx.xlsx_payment_plan_fsp_extra_fields_import_service."
            "XlsxPaymentPlanFspExtraFieldsImportService"
        ) as mock_service_cls,
        patch("hope.apps.payment.celery_tasks.logger") as mock_logger,
        patch("hope.apps.payment.celery_tasks.log_payment_plan_change") as mock_log_group_change,
    ):
        mock_service_cls.return_value.import_payment_list.side_effect = RuntimeError("FSP import failed")
        with pytest.raises(RuntimeError, match="FSP import failed"):
            import_payment_plan_fsp_extra_fields_from_xlsx_async_task_action(context["job"])

    context["payment_plan"].refresh_from_db(fields=["background_action_status"])
    assert context["payment_plan"].background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
    mock_logger.exception.assert_called_once_with("Unexpected error during Payment Plan FSP extra fields XLSX import")
    logged_group = mock_log_group_change.call_args.args[0]
    assert logged_group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR


@patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue_task")
def test_import_payment_plan_fsp_extra_fields_task_queues_job(
    mock_queue_task: Mock,
    fsp_extra_fields_import_task_context,
) -> None:
    context = fsp_extra_fields_import_task_context

    result = import_payment_plan_fsp_extra_fields_from_xlsx_async_task(
        context["payment_plan"],
        str(context["file_temp"].pk),
        str(context["user"].pk),
    )

    assert result is None
    mock_queue_task.assert_called_once_with(
        instance=context["payment_plan"],
        owner_id=str(context["user"].pk),
        job_name=import_payment_plan_fsp_extra_fields_from_xlsx_async_task.__name__,
        action="hope.apps.payment.celery_tasks.import_payment_plan_fsp_extra_fields_from_xlsx_async_task_action",
        config={
            "payment_plan_id": str(context["payment_plan"].pk),
            "file_temp_id": str(context["file_temp"].pk),
            "user_id": str(context["user"].pk),
        },
        group_key="payment",
        description=f"Import Payment Plan FSP extra fields xlsx for {context['payment_plan'].pk}",
    )


def test_payment_list_apply_steficon_hh_selection() -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_STEFICON_WAIT,
        steficon_rule_targeting=RuleCommitFactory(version=33, is_release=True),
    )
    payment = PaymentFactory(parent=payment_list)
    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.TP_STEFICON_WAIT

    engine_rule = RuleFactory(name="Rule-test", type=Rule.TYPE_TARGETING)
    RuleCommitFactory(
        definition="result.value=Decimal('500.33333333')",
        rule=engine_rule,
        version=11,
        is_release=True,
    )

    queue_and_run_retry_task(payment_list_apply_steficon_hh_selection_async_task, payment_list, str(engine_rule.id))

    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.TP_STEFICON_COMPLETED

    payment.refresh_from_db(fields=["vulnerability_score"])
    assert payment.vulnerability_score == Decimal("500.333")


@patch("hope.models.Payment.objects.bulk_update")
@patch("hope.apps.payment.celery_tasks.normalize_score", return_value=Decimal("500.333"))
@patch("hope.apps.payment.celery_tasks.get_object_or_404")
def test_payment_list_apply_steficon_hh_selection_action_bulk_updates_in_chunks(
    mock_get_object_or_404: Mock,
    mock_normalize_score: Mock,
    mock_bulk_update: Mock,
) -> None:
    bulk_update_calls: list[tuple[int, list[str], int | None]] = []
    payments = [Mock(household=Mock()) for _ in range(1000)]
    payment_list = Mock()
    payment_list.business_area.name = "Test BA"
    payment_list.payment_items.select_related.return_value.iterator.return_value = payments
    payment_list.vulnerability_score_min = None
    payment_list.vulnerability_score_max = None
    payment_list.steficon_rule_targeting_id = 1
    rule = Mock(id=1)
    rule.execute.return_value = Mock(value=Decimal("500.333333"))
    engine_rule = Mock(latest=rule)
    mock_get_object_or_404.side_effect = [payment_list, engine_rule]
    mock_bulk_update.side_effect = lambda objs, fields, batch_size=None: bulk_update_calls.append(
        (len(objs), fields, batch_size)
    )

    payment_list_apply_steficon_hh_selection_async_task_action(
        Mock(config={"payment_list_id": "payment-list-id", "engine_rule_id": "engine-rule-id"})
    )

    mock_normalize_score.assert_called()
    mock_bulk_update.assert_called_once()
    assert bulk_update_calls == [(1000, ["vulnerability_score"], 1000)]


@patch("hope.models.rule.RuleCommit.execute")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
def test_payment_list_apply_steficon_hh_selection_exception_handling(mock_retry: Mock, mock_rule_execute: Mock) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.TP_STEFICON_WAIT,
    )
    PaymentFactory(parent=payment_list)
    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.TP_STEFICON_WAIT
    engine_rule = RuleFactory(name="Rule-test123", type=Rule.TYPE_TARGETING)
    RuleCommitFactory(definition="result.value=Decimal('123')", rule=engine_rule, version=2, is_release=True)

    mock_rule_execute.side_effect = Exception("test")
    mock_retry.side_effect = Retry("retry")
    with pytest.raises(Retry):
        queue_and_run_retry_task(payment_list_apply_steficon_hh_selection_async_task, payment_list, str(engine_rule.id))

    mock_retry.assert_called_once()
    payment_list.refresh_from_db()
    assert payment_list.status == PaymentList.Status.TP_STEFICON_ERROR


@patch("hope.apps.payment.celery_tasks.logger")
def test_payment_list_apply_steficon_hh_selection_failure_if_rule_commit_not_released(mock_logger: Mock) -> None:
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        background_action_status=PaymentList.BackgroundActionStatus.RULE_ENGINE_RUN,
    )
    rule = RuleFactory(name="test_rule", type=Rule.TYPE_PAYMENT_LIST)
    rule_commit = RuleCommitFactory(definition="result.value=Decimal('1')", rule=rule, is_release=False)

    assert rule_commit.is_release is False
    queue_and_run_retry_task(payment_list_apply_steficon_hh_selection_async_task, payment_list, str(rule.id))

    mock_logger.error.assert_called_once_with("PaymentList Run Engine Rule Error no RuleCommit")

    payment_list.refresh_from_db(fields=["background_action_status"])
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.RULE_ENGINE_ERROR


def test_remove_old_cash_plan_payment_verification_xlsx() -> None:
    filename = "Test_File_ABC.xlsx"
    file_content = b"Test abc"
    with NamedTemporaryFile(delete=False) as file_temp:
        file_temp.write(file_content)
        file_temp.flush()
    pp = PaymentListFactory(status=PaymentList.Status.FINISHED)
    payment_verification_plan = PaymentVerificationPlanFactory(payment_list=pp)
    creation_time = timezone.now() - dt.timedelta(days=99)
    FileTempFactory(
        object_id=payment_verification_plan.pk,
        content_type=get_content_type_for_model(payment_verification_plan),
        created=creation_time,
        file=ContentFile(file_content, filename),
    )
    assert FileTemp.objects.all().count() == 1

    queue_and_run_retry_task(remove_old_cash_plan_payment_verification_xlsx_async_task, job_model=PeriodicAsyncRetryJob)

    assert FileTemp.objects.all().count() == 0


@patch("hope.apps.payment.celery_tasks.logger")
def test_remove_old_cash_plan_payment_verification_xlsx_action_returns_when_no_old_files(mock_logger: Mock) -> None:
    remove_old_cash_plan_payment_verification_xlsx_async_task_action(Mock(config={"past_days": 30}))

    mock_logger.info.assert_not_called()


def test_remove_old_payment_list_xlsx(payment_list) -> None:
    filename = "Test_File_ABC1.xlsx"
    file_content = b"Test abc1"
    with NamedTemporaryFile(delete=False) as file_temp:
        file_temp.write(file_content)
        file_temp.flush()
    creation_time = timezone.now() - dt.timedelta(days=99)
    FileTempFactory(
        object_id=payment_list.pk,
        content_type=get_content_type_for_model(payment_list),
        created=creation_time,
        file=ContentFile(file_content, filename),
    )
    assert FileTemp.objects.all().count() == 1

    queue_and_run_retry_task(remove_old_payment_list_xlsx_async_task)

    assert FileTemp.objects.all().count() == 0


@patch("hope.apps.payment.celery_tasks.logger")
def test_remove_old_payment_list_xlsx_action_returns_when_no_old_files(mock_logger: Mock) -> None:
    remove_old_payment_list_xlsx_async_task_action(Mock(config={"past_days": 30}))

    mock_logger.info.assert_not_called()


@patch("hope.apps.payment.services.western_union_reports_service.WesternUnionReportsService")
def test_periodic_sync_payment_list_invoices_western_union_ftp_runs_service_process_files_since(
    mock_service_cls: Mock,
) -> None:
    mock_service = mock_service_cls.return_value
    queue_and_run_retry_task(
        periodic_sync_payment_list_invoices_western_union_ftp_async_task,
        job_model=PeriodicAsyncRetryJob,
    )
    mock_service.process_files_since.assert_called_once()


@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
@patch("hope.apps.payment.services.western_union_reports_service.WesternUnionReportsService")
def test_periodic_sync_payment_list_invoices_western_union_ftp_retries_on_exception(
    mock_service_cls: Mock,
    mock_retry: Mock,
) -> None:
    mock_service = mock_service_cls.return_value
    mock_service.process_files_since.side_effect = Exception("test")
    mock_retry.side_effect = Retry("retry")
    with pytest.raises(Retry):
        queue_and_run_retry_task(
            periodic_sync_payment_list_invoices_western_union_ftp_async_task,
            job_model=PeriodicAsyncRetryJob,
        )
    mock_retry.assert_called_once()


@pytest.mark.parametrize(
    "should_send",
    [True, False],
)
@patch("hope.apps.payment.services.western_union_reports_service.WesternUnionReportsService")
def test_send_western_union_report_email_notifications(
    mock_service_cls: Mock,
    western_union_report,
    should_send: bool,
) -> None:
    FlagState.objects.get_or_create(
        name="WU_PAYMENT_LIST_INVOICES_NOTIFICATIONS_ENABLED",
        condition="boolean",
        value=str(should_send),
        required=False,
    )

    mock_service = mock_service_cls.return_value
    queue_and_run_retry_task(
        send_western_union_report_email_notifications_async_task, report_id=str(western_union_report.id)
    )
    assert bool(mock_service.send_notification_emails.call_count) == should_send
    western_union_report.refresh_from_db()
    assert western_union_report.sent is should_send


@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
@patch("hope.apps.payment.services.western_union_reports_service.WesternUnionReportsService")
def test_send_western_union_report_email_notifications_retries_on_exception(
    mock_service_cls: Mock,
    mock_retry: Mock,
    western_union_report,
) -> None:
    FlagState.objects.get_or_create(
        name="WU_PAYMENT_LIST_INVOICES_NOTIFICATIONS_ENABLED",
        condition="boolean",
        value="True",
        required=False,
    )
    mock_service = mock_service_cls.return_value
    mock_service.send_notification_emails.side_effect = Exception("test")

    mock_retry.side_effect = Retry("retry")
    with pytest.raises(Retry):
        queue_and_run_retry_task(
            send_western_union_report_email_notifications_async_task, report_id=str(western_union_report.id)
        )
    mock_retry.assert_called_once()


@patch("hope.models.payment_list.PaymentList.update_money_fields")
@patch("hope.models.payment_list.PaymentList.remove_export_files")
def test_payment_list_set_entitlement_flat_amount_task(
    mock_remove_export_files: Mock,
    mock_update_money_fields: Mock,
    user,
) -> None:
    group = PaymentPlanFactory(exchange_rate=Decimal("2.00"))
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        program_cycle=group.cycle,
        payment_plan=group,
        background_action_status=PaymentList.BackgroundActionStatus.IMPORTING_ENTITLEMENTS,
        flat_amount_value=1.22,
    )
    payment_list.refresh_from_db()
    payment_1 = PaymentFactory(
        parent=payment_list,
        status=Payment.STATUS_PENDING,
        entitlement_quantity_usd=None,
        entitlement_date=None,
    )

    queue_and_run_retry_task(payment_list_set_entitlement_flat_amount_async_task, payment_list)

    payment_list.refresh_from_db(fields=["background_action_status", "flat_amount_value"])
    payment_1.refresh_from_db()
    assert payment_list.background_action_status is None

    mock_remove_export_files.assert_called_once()
    mock_update_money_fields.assert_called_once()
    assert payment_1.entitlement_quantity == Decimal("1.22")
    assert payment_1.entitlement_quantity_usd is not None
    assert payment_1.entitlement_date is not None


@patch("hope.apps.payment.celery_tasks.logger")
@patch("hope.apps.core.celery_tasks.async_retry_job_task.retry")
@patch("hope.apps.payment.celery_tasks.get_quantity_in_usd")
def test_payment_list_set_entitlement_flat_amount_error_get_quantity_in_usd(
    mock_payment_list_get_quantity_in_usd: Mock,
    mock_retry: Mock,
    mock_logger: Mock,
    user,
) -> None:
    group = PaymentPlanFactory(exchange_rate=Decimal("1.0"))
    payment_list = PaymentListFactory(
        status=PaymentList.Status.LOCKED,
        program_cycle=group.cycle,
        payment_plan=group,
        background_action_status=PaymentList.BackgroundActionStatus.IMPORTING_ENTITLEMENTS,
        flat_amount_value=1.12,
    )
    mock_retry.side_effect = Retry("retry")
    mock_payment_list_get_quantity_in_usd.side_effect = Exception("exchange error")

    with pytest.raises(Retry):
        queue_and_run_retry_task(payment_list_set_entitlement_flat_amount_async_task, payment_list)

    payment_list.refresh_from_db(fields=["background_action_status"])
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.XLSX_IMPORT_ERROR

    mock_logger.exception.assert_called_once_with("PaymentList Error set entitlement flat amount")


@patch("hope.apps.payment.celery_tasks.XlsxPaymentListDeliveryExportService.send_delivery_passwords_for_file")
def test_send_password_action_sends_passwords_of_the_group_file(
    mock_send: Mock,
    user: Any,
) -> None:
    file_temp = FileTempFactory()
    group = PaymentPlanFactory(export_file_delivery=file_temp)
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.send_payment_plan_delivery_xlsx_password_async_task_action",
        config={"payment_plan_id": str(group.id), "user_id": str(user.pk)},
    )

    send_payment_plan_delivery_xlsx_password_async_task_action(job)

    mock_send.assert_called_once_with(user, file_temp, f"Payment Plan {group.unicef_id} Payment List")


def test_send_password_action_raises_when_group_has_no_export_file(user: Any) -> None:
    group = PaymentPlanFactory()
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.send_payment_plan_delivery_xlsx_password_async_task_action",
        config={"payment_plan_id": str(group.id), "user_id": str(user.pk)},
    )

    with pytest.raises(Exception, match="No exported payment list file found"):
        send_payment_plan_delivery_xlsx_password_async_task_action(job)


@patch("hope.apps.payment.celery_tasks.get_owner_unore_exchange_rate")
@patch("hope.apps.payment.celery_tasks.get_quantity_in_usd")
@patch("hope.models.payment_list.PaymentList.update_money_fields")
def test_update_exchange_rate_on_release_payments_uses_custom_exchange_rate(
    mock_update_money_fields: Mock,
    mock_get_quantity_in_usd: Mock,
    mock_get_owner_unore_exchange_rate: Mock,
) -> None:
    group = PaymentPlanFactory(exchange_rate=Decimal("1.25000000"), custom_exchange_rate=True)
    payment_list = PaymentListFactory(
        status=PaymentList.Status.ACCEPTED,
        program_cycle=group.cycle,
        payment_plan=group,
    )
    payment = PaymentFactory(parent=payment_list, entitlement_quantity=100)
    mock_get_quantity_in_usd.return_value = 80.0

    queue_and_run_retry_task(recalculate_owner_exchange_rate_async_task, owner=payment_list.payment_plan)

    payment_list.payment_plan.refresh_from_db(fields=["exchange_rate"])
    payment.refresh_from_db()
    assert payment_list.exchange_rate == Decimal("1.25000000")
    assert payment.entitlement_quantity_usd == 80.0
    mock_get_owner_unore_exchange_rate.assert_not_called()
    mock_update_money_fields.assert_called_once()


def test_prepare_payment_list_task_queues_payment_retry_job() -> None:
    payment_list = PaymentListFactory()
    prepare_payment_list_async_task(payment_list)

    job = AsyncRetryJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert job.program == payment_list.program
    assert job.content_object == payment_list
    assert job.action == "hope.apps.payment.celery_tasks.prepare_payment_list_async_task_action"
    assert job.config == {"payment_list_id": str(payment_list.pk)}
    assert job.group_key == "payment"
    assert job.description == f"Prepare payment list {payment_list.pk}"


def test_send_to_payment_gateway_queues_async_job() -> None:
    payment_list = PaymentListFactory()
    user = UserFactory()

    send_to_payment_gateway_async_task(payment_list, str(user.pk))

    job = AsyncJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert job.program == payment_list.program
    assert job.content_object == payment_list
    assert job.action == "hope.apps.payment.celery_tasks.send_to_payment_gateway_async_task_action"
    assert job.config == {"payment_list_id": str(payment_list.pk), "user_id": str(user.pk)}
    assert job.group_key == "payment"
    assert job.description == f"Send payment list {payment_list.pk} to payment gateway"


def test_create_payment_verification_plan_xlsx_queues_retry_job(django_capture_on_commit_callbacks) -> None:
    payment_verification_plan = PaymentVerificationPlanFactory()
    user = UserFactory()

    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            create_payment_verification_plan_xlsx_async_task(payment_verification_plan, str(user.pk))

    job = AsyncRetryJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert job.program == payment_verification_plan.get_program
    assert job.action == "hope.apps.payment.celery_tasks.create_payment_verification_plan_xlsx_async_task_action"
    assert job.config == {"payment_verification_plan_id": str(payment_verification_plan.pk), "user_id": str(user.pk)}
    assert job.group_key == "payment"
    assert job.description == f"Create payment verification plan xlsx for {payment_verification_plan.pk}"
    mock_queue.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService")
def test_periodic_sync_payment_gateway_fsp_action_runs_service(mock_service_cls: Mock) -> None:
    periodic_sync_payment_gateway_fsp_async_task_action()

    mock_service_cls.return_value.sync_fsps.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService.sync_fsps")
def test_periodic_sync_payment_gateway_fsp_action_returns_on_missing_credentials(mock_sync_fsps: Mock) -> None:
    from hope.apps.payment.services.payment_gateway import PaymentGatewayAPI

    mock_sync_fsps.side_effect = PaymentGatewayAPI.API_MISSING_CREDENTIALS_EXCEPTION_CLASS()

    assert periodic_sync_payment_gateway_fsp_async_task_action() is None


def test_periodic_sync_payment_gateway_fsp_queues_retry_job(django_capture_on_commit_callbacks) -> None:
    with patch("hope.apps.payment.celery_tasks.PeriodicAsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            periodic_sync_payment_gateway_fsp_async_task()

    job = PeriodicAsyncRetryJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert job.action == "hope.apps.payment.celery_tasks.periodic_sync_payment_gateway_fsp_async_task_action"
    assert job.config == {}
    assert job.group_key == "payment"
    assert job.description == "Periodic sync payment gateway fsps"
    mock_queue.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService")
def test_periodic_sync_payment_gateway_account_types_action_runs_service(mock_service_cls: Mock) -> None:
    periodic_sync_payment_gateway_account_types_async_task_action()

    mock_service_cls.return_value.sync_account_types.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService.sync_account_types")
def test_periodic_sync_payment_gateway_account_types_action_returns_on_missing_credentials(
    mock_sync_account_types: Mock,
) -> None:
    from hope.apps.payment.services.payment_gateway import PaymentGatewayAPI

    mock_sync_account_types.side_effect = PaymentGatewayAPI.API_MISSING_CREDENTIALS_EXCEPTION_CLASS()

    assert periodic_sync_payment_gateway_account_types_async_task_action() is None


def test_periodic_sync_payment_gateway_account_types_queues_retry_job(
    django_capture_on_commit_callbacks,
) -> None:
    with patch("hope.apps.payment.celery_tasks.PeriodicAsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            periodic_sync_payment_gateway_account_types_async_task()

    job = PeriodicAsyncRetryJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert job.action == "hope.apps.payment.celery_tasks.periodic_sync_payment_gateway_account_types_async_task_action"
    assert job.config == {}
    assert job.group_key == "payment"
    assert job.description == "Periodic sync payment gateway account types"
    mock_queue.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService")
def test_periodic_sync_payment_gateway_records_action_runs_service(mock_service_cls: Mock) -> None:
    periodic_sync_payment_gateway_records_async_task_action()

    mock_service_cls.return_value.sync_records.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService.sync_records")
def test_periodic_sync_payment_gateway_records_action_returns_on_missing_credentials(
    mock_sync_records: Mock,
) -> None:
    from hope.apps.payment.services.payment_gateway import PaymentGatewayAPI

    mock_sync_records.side_effect = PaymentGatewayAPI.API_MISSING_CREDENTIALS_EXCEPTION_CLASS()

    assert periodic_sync_payment_gateway_records_async_task_action() is None


def test_periodic_sync_payment_gateway_records_queues_retry_job(django_capture_on_commit_callbacks) -> None:
    with patch("hope.apps.payment.celery_tasks.PeriodicAsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            periodic_sync_payment_gateway_records_async_task()

    job = PeriodicAsyncRetryJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert job.action == "hope.apps.payment.celery_tasks.periodic_sync_payment_gateway_records_async_task_action"
    assert job.config == {}
    assert job.group_key == "payment"
    assert job.description == "Periodic sync payment gateway records"
    mock_queue.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService")
def test_periodic_sync_payment_gateway_delivery_mechanisms_action_runs_service(mock_service_cls: Mock) -> None:
    periodic_sync_payment_gateway_delivery_mechanisms_async_task_action()

    mock_service_cls.return_value.sync_delivery_mechanisms.assert_called_once()


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService.sync_delivery_mechanisms")
def test_periodic_sync_payment_gateway_delivery_mechanisms_action_returns_on_missing_credentials(
    mock_sync_delivery_mechanisms: Mock,
) -> None:
    from hope.apps.payment.services.payment_gateway import PaymentGatewayAPI

    mock_sync_delivery_mechanisms.side_effect = PaymentGatewayAPI.API_MISSING_CREDENTIALS_EXCEPTION_CLASS()

    assert periodic_sync_payment_gateway_delivery_mechanisms_async_task_action() is None


def test_periodic_sync_payment_gateway_delivery_mechanisms_queues_retry_job(
    django_capture_on_commit_callbacks,
) -> None:
    with patch("hope.apps.payment.celery_tasks.PeriodicAsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            periodic_sync_payment_gateway_delivery_mechanisms_async_task()

    job = PeriodicAsyncRetryJob.objects.latest("pk")
    assert job.type == AsyncJobModel.JobType.JOB_TASK
    assert (
        job.action
        == "hope.apps.payment.celery_tasks.periodic_sync_payment_gateway_delivery_mechanisms_async_task_action"
    )
    assert job.config == {}
    assert job.group_key == "payment"
    assert job.description == "Periodic sync payment gateway delivery mechanisms"
    mock_queue.assert_called_once()


def test_export_delivery_task_creates_group_file(payment_plan_with_accepted_plan, user) -> None:
    group = payment_plan_with_accepted_plan
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    group.save(update_fields=["background_action_status"])
    version_before_completion = group.version

    queue_and_run_retry_task(export_payment_plan_delivery_xlsx_async_task, group, str(user.pk))

    group.refresh_from_db()
    assert group.export_file_delivery is not None
    assert group.export_file_delivery.file.name.endswith(".xlsx")
    assert group.background_action_status is None
    assert group.version != version_before_completion


def test_export_delivery_task_queues_job_with_fsp_xlsx_template_id(payment_plan_with_accepted_plan, user) -> None:
    group = payment_plan_with_accepted_plan
    template = FinancialServiceProviderXlsxTemplateFactory()

    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True):
        export_payment_plan_delivery_xlsx_async_task(group, str(user.pk), fsp_xlsx_template_id=str(template.pk))

    job = AsyncRetryJob.objects.latest("pk")
    assert job.config["fsp_xlsx_template_id"] == str(template.pk)


def test_export_delivery_task_run_again_replaces_group_file(payment_plan_with_accepted_plan, user) -> None:
    group = payment_plan_with_accepted_plan
    queue_and_run_retry_task(export_payment_plan_delivery_xlsx_async_task, group, str(user.pk))
    group.refresh_from_db()
    first_file_id = group.export_file_delivery_id

    queue_and_run_retry_task(export_payment_plan_delivery_xlsx_async_task, group, str(user.pk))

    group.refresh_from_db()
    assert group.export_file_delivery_id is not None
    assert group.export_file_delivery_id != first_file_id
    assert group.export_file_delivery.file.name.endswith(".xlsx")
    assert not FileTemp.objects.filter(pk=first_file_id).exists()


def test_export_delivery_task_sets_error_status_on_failure(payment_plan_with_accepted_plan, user) -> None:
    group = payment_plan_with_accepted_plan
    group.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
    group.save(update_fields=["background_action_status"])
    version_before_failure = group.version

    with (
        patch(
            "hope.apps.payment.xlsx.xlsx_payment_plan_delivery_export_service."
            "XlsxPaymentPlanDeliveryExportService.save_xlsx_file",
            side_effect=Exception("Export has failed"),
        ),
        pytest.raises(Exception, match="Export has failed"),
    ):
        queue_and_run_retry_task(
            export_payment_plan_delivery_xlsx_async_task,
            group,
            str(user.pk),
        )

    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_EXPORT_ERROR
    assert group.version != version_before_failure


@patch("hope.apps.payment.celery_tasks.send_email_notification")
@patch("hope.apps.payment.xlsx.xlsx_payment_plan_delivery_export_service.XlsxPaymentPlanDeliveryExportService")
def test_export_delivery_task_generates_tokens_and_sends_email_when_enabled(
    mock_service_cls: Mock,
    mock_send_email: Mock,
    payment_plan_with_accepted_plan,
    user,
) -> None:
    group = payment_plan_with_accepted_plan
    group.cycle.program.business_area.enable_email_notification = True
    group.cycle.program.business_area.save(update_fields=["enable_email_notification"])
    mock_service = mock_service_cls.return_value
    mock_service.payment_generate_token_and_order_numbers = True
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_payment_plan_delivery_xlsx_async_task_action",
        config={"payment_plan_id": str(group.pk), "user_id": str(user.pk)},
    )

    export_payment_plan_delivery_xlsx_async_task_action(job)

    mock_service.generate_token_and_order_numbers.assert_called_once_with(group.cycle.program)
    mock_service.save_xlsx_file.assert_called_once_with(user)
    mock_send_email.assert_called_once_with(mock_service, user)


@patch("hope.apps.payment.celery_tasks.send_email_notification")
@patch("hope.apps.payment.xlsx.xlsx_payment_plan_delivery_export_service.XlsxPaymentPlanDeliveryExportService")
def test_export_delivery_task_skips_email_when_notification_disabled(
    mock_service_cls: Mock,
    mock_send_email: Mock,
    payment_plan_with_accepted_plan,
    user,
) -> None:
    group = payment_plan_with_accepted_plan
    group.cycle.program.business_area.enable_email_notification = False
    group.cycle.program.business_area.save(update_fields=["enable_email_notification"])
    mock_service = mock_service_cls.return_value
    mock_service.payment_generate_token_and_order_numbers = True
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_payment_plan_delivery_xlsx_async_task_action",
        config={"payment_plan_id": str(group.pk), "user_id": str(user.pk)},
    )

    export_payment_plan_delivery_xlsx_async_task_action(job)

    mock_service.generate_token_and_order_numbers.assert_called_once_with(group.cycle.program)
    mock_service.save_xlsx_file.assert_called_once_with(user)
    mock_send_email.assert_not_called()


@patch("hope.apps.payment.celery_tasks.send_email_notification")
@patch("hope.apps.payment.xlsx.xlsx_payment_plan_delivery_export_service.XlsxPaymentPlanDeliveryExportService")
def test_export_delivery_task_skips_token_generation_when_disabled(
    mock_service_cls: Mock,
    mock_send_email: Mock,
    payment_plan_with_accepted_plan,
    user,
) -> None:
    group = payment_plan_with_accepted_plan
    mock_service = mock_service_cls.return_value
    mock_service.payment_generate_token_and_order_numbers = False
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_payment_plan_delivery_xlsx_async_task_action",
        config={"payment_plan_id": str(group.pk), "user_id": str(user.pk)},
    )

    export_payment_plan_delivery_xlsx_async_task_action(job)

    mock_service.generate_token_and_order_numbers.assert_not_called()
    mock_service.save_xlsx_file.assert_called_once_with(user)


@patch("hope.apps.payment.xlsx.xlsx_payment_plan_delivery_export_service.XlsxPaymentPlanDeliveryExportService")
def test_export_delivery_task_marks_error_without_retry_when_a_plan_is_unexportable(
    mock_service_cls: Mock,
    payment_plan_with_accepted_plan,
    user,
) -> None:
    from hope.apps.core.celery_tasks import NonRetriableTaskError
    from hope.apps.payment.xlsx.xlsx_payment_plan_delivery_export_service import UnexportablePaymentListsError

    group = payment_plan_with_accepted_plan
    mock_service = mock_service_cls.return_value
    mock_service.payment_generate_token_and_order_numbers = False
    mock_service.save_xlsx_file.side_effect = UnexportablePaymentListsError(["PP-1: no FSP XLSX Template"])
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_payment_plan_delivery_xlsx_async_task_action",
        config={"payment_plan_id": str(group.pk), "user_id": str(user.pk)},
    )

    with pytest.raises(NonRetriableTaskError):
        export_payment_plan_delivery_xlsx_async_task_action(job)

    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_EXPORT_ERROR
    job.refresh_from_db()
    assert job.errors["export_skipped_payment_lists"] == ["PP-1: no FSP XLSX Template"]


def test_import_delivery_group_task_clears_status_and_emails_uploader_on_success(
    group_with_accepted_plan_and_import_file,
    user,
    django_capture_on_commit_callbacks,
    django_assert_num_queries,
) -> None:
    group = group_with_accepted_plan_and_import_file

    with (
        patch(
            "hope.apps.payment.xlsx.xlsx_payment_plan_delivery_import_service.XlsxPaymentPlanDeliveryImportService"
        ) as mock_cls,
        patch.object(User, "email_user", autospec=True) as mock_email_user,
        django_capture_on_commit_callbacks(execute=True),
    ):
        mock_cls.return_value.open_workbook.return_value = None
        mock_cls.return_value.import_payment_list.return_value = None
        mock_cls.return_value.get_result_counts.return_value = {
            "total_rows": 4,
            "updated_rows": 2,
            "reset_rows": 1,
            "ignored_rows": 1,
        }
        queue_and_run_retry_task(import_payment_plan_delivery_from_xlsx_async_task, group)

    with django_assert_num_queries(1):
        group.refresh_from_db()
    assert group.background_action_status is None
    mock_email_user.assert_called_once()
    assert mock_email_user.call_args.args[0].pk == user.pk
    assert mock_email_user.call_args.kwargs["subject"] == f"Reconciliation import completed for {group.name}"
    assert "Rows in file: 4" in mock_email_user.call_args.kwargs["text_body"]
    assert "Rows updated: 2" in mock_email_user.call_args.kwargs["text_body"]
    assert "Rows reset: 1" in mock_email_user.call_args.kwargs["text_body"]
    assert "Rows ignored: 1" in mock_email_user.call_args.kwargs["text_body"]


def test_import_delivery_group_task_emails_uploader_when_background_validation_fails(
    group_with_accepted_plan_and_import_file,
    user,
    django_capture_on_commit_callbacks,
) -> None:
    from hope.apps.core.celery_tasks import NonRetriableTaskError
    from hope.apps.payment.xlsx.xlsx_error import XlsxError
    from hope.apps.payment.xlsx.xlsx_payment_plan_delivery_import_service import (
        XlsxPaymentPlanDeliveryImportError,
    )

    group = group_with_accepted_plan_and_import_file
    validation_error = XlsxError("Sheet", "B2", "Delivered quantity conflicts with the existing value")

    with (
        patch(
            "hope.apps.payment.xlsx.xlsx_payment_plan_delivery_import_service.XlsxPaymentPlanDeliveryImportService"
        ) as mock_cls,
        patch.object(User, "email_user", autospec=True) as mock_email_user,
        django_capture_on_commit_callbacks(execute=True),
    ):
        mock_cls.return_value.open_workbook.return_value = None
        mock_cls.return_value.import_payment_list.side_effect = XlsxPaymentPlanDeliveryImportError([validation_error])
        with pytest.raises(NonRetriableTaskError):
            queue_and_run_retry_task(import_payment_plan_delivery_from_xlsx_async_task, group)

    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
    mock_email_user.assert_called_once()
    assert mock_email_user.call_args.args[0].pk == user.pk
    assert mock_email_user.call_args.kwargs["subject"] == f"Reconciliation import failed for {group.name}"
    assert "background validation failed" in mock_email_user.call_args.kwargs["text_body"]
    assert (
        "Sheet!B2: Delivered quantity conflicts with the existing value"
        in mock_email_user.call_args.kwargs["text_body"]
    )


def test_import_delivery_group_task_sets_error_status_and_final_failure_notifies_uploader(
    group_with_accepted_plan_and_import_file, user
) -> None:
    group = group_with_accepted_plan_and_import_file

    with (
        patch(
            "hope.apps.payment.xlsx.xlsx_payment_plan_delivery_import_service.XlsxPaymentPlanDeliveryImportService"
        ) as mock_cls,
        patch.object(User, "email_user", autospec=True) as mock_email_user,
    ):
        mock_cls.return_value.open_workbook.return_value = None
        mock_cls.return_value.import_payment_list.side_effect = Exception("Import has failed")
        with pytest.raises(Exception, match="Import has failed"):
            queue_and_run_retry_task(import_payment_plan_delivery_from_xlsx_async_task, group)
        job = AsyncRetryJob.objects.latest("pk")
        notify_payment_plan_reconciliation_import_failure(job, Exception("internal database details"))

    group.refresh_from_db()
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
    assert job.config["on_failure_action"] == (
        "hope.apps.payment.celery_tasks.notify_payment_plan_reconciliation_import_failure"
    )
    assert job.config["delivery_import_file_id"] == str(group.delivery_import_file_id)
    mock_email_user.assert_called_once()
    assert "background processing failed" in mock_email_user.call_args.kwargs["text_body"]
    assert "internal database details" not in mock_email_user.call_args.kwargs["text_body"]


@pytest.fixture
def superseded_reconciliation_job(group_with_accepted_plan_and_import_file, user):
    group = group_with_accepted_plan_and_import_file
    original_file_id = group.delivery_import_file_id
    job = AsyncRetryJob.create_for_instance(
        group,
        type=AsyncJobModel.JobType.JOB_TASK,
        repeatable=True,
        action="hope.apps.payment.celery_tasks.import_payment_plan_delivery_from_xlsx_async_task_action",
        config={
            "payment_plan_id": str(group.pk),
            "delivery_import_file_id": str(original_file_id),
        },
    )
    replacement_file = FileTempFactory(
        object_id=str(group.pk),
        content_type=get_content_type_for_model(group),
        created_by=user,
    )
    group.delivery_import_file = replacement_file
    group.save(update_fields=["delivery_import_file"])
    return group, job, replacement_file


@pytest.fixture
def reconciliation_job_without_file(payment_plan_with_accepted_plan):
    group = payment_plan_with_accepted_plan
    job = AsyncRetryJob.create_for_instance(
        group,
        type=AsyncJobModel.JobType.JOB_TASK,
        repeatable=True,
        action="hope.apps.payment.celery_tasks.import_payment_plan_delivery_from_xlsx_async_task_action",
        config={"payment_plan_id": str(group.pk)},
    )
    return group, job


@pytest.fixture
def reconciliation_job_without_file_for_user(payment_plan_with_accepted_plan, user):
    group = payment_plan_with_accepted_plan
    return AsyncRetryJob.create_for_instance(
        group,
        type=AsyncJobModel.JobType.JOB_TASK,
        repeatable=True,
        owner_id=user.pk,
        action="hope.apps.payment.celery_tasks.import_payment_plan_delivery_from_xlsx_async_task_action",
        config={
            "payment_plan_id": str(group.pk),
            "notification_user_id": str(user.pk),
        },
    )


@pytest.fixture
def reconciliation_job_with_file_from_another_group(group_with_accepted_plan_and_import_file, user):
    group = group_with_accepted_plan_and_import_file
    another_group = PaymentPlanFactory(cycle=group.cycle)
    another_group_file = FileTempFactory(
        object_id=str(another_group.pk),
        content_type=get_content_type_for_model(another_group),
        created_by=user,
    )
    return AsyncRetryJob.create_for_instance(
        group,
        type=AsyncJobModel.JobType.JOB_TASK,
        repeatable=True,
        action="hope.apps.payment.celery_tasks.import_payment_plan_delivery_from_xlsx_async_task_action",
        config={
            "payment_plan_id": str(group.pk),
            "delivery_import_file_id": str(another_group_file.pk),
        },
    )


def test_import_delivery_group_task_rejects_superseded_file(superseded_reconciliation_job) -> None:
    from hope.apps.core.celery_tasks import NonRetriableTaskError

    group, job, replacement_file = superseded_reconciliation_job

    with pytest.raises(NonRetriableTaskError, match="superseded by a newer upload"):
        import_payment_plan_delivery_from_xlsx_async_task_action(job)

    group.refresh_from_db()
    assert group.delivery_import_file_id == replacement_file.pk
    assert group.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION


def test_import_delivery_group_task_rejects_missing_file(reconciliation_job_without_file) -> None:
    from hope.apps.core.celery_tasks import NonRetriableTaskError

    _group, job = reconciliation_job_without_file

    with pytest.raises(NonRetriableTaskError, match="no longer exists"):
        import_payment_plan_delivery_from_xlsx_async_task_action(job)


def test_import_delivery_group_task_rejects_file_from_another_group(
    reconciliation_job_with_file_from_another_group,
) -> None:
    from hope.apps.core.celery_tasks import NonRetriableTaskError

    with pytest.raises(NonRetriableTaskError, match="does not belong"):
        import_payment_plan_delivery_from_xlsx_async_task_action(reconciliation_job_with_file_from_another_group)


def test_import_delivery_group_task_requires_file_before_queueing(payment_plan_with_accepted_plan) -> None:
    with pytest.raises(ValueError, match="import file is required"):
        import_payment_plan_delivery_from_xlsx_async_task(payment_plan_with_accepted_plan)


def test_import_delivery_group_failure_notification_skips_when_recipient_is_unavailable(
    reconciliation_job_without_file,
) -> None:
    _group, job = reconciliation_job_without_file

    with patch.object(User, "email_user", autospec=True) as mock_email_user:
        notify_payment_plan_reconciliation_import_failure(job, Exception("Import failed"))

    mock_email_user.assert_not_called()


def test_import_delivery_group_failure_notification_uses_saved_recipient_when_file_is_missing(
    reconciliation_job_without_file_for_user,
) -> None:
    with patch.object(User, "email_user", autospec=True) as mock_email_user:
        notify_payment_plan_reconciliation_import_failure(
            reconciliation_job_without_file_for_user,
            Exception("Import failed"),
        )

    mock_email_user.assert_called_once()
    assert "reconciliation.xlsx" in mock_email_user.call_args.kwargs["text_body"]


def test_send_to_payment_gateway_action_returns_early_when_wrong_status(payment_list: Any, user: Any) -> None:
    payment_list.background_action_status = PaymentList.BackgroundActionStatus.XLSX_EXPORTING
    payment_list.save(update_fields=["background_action_status"])
    job = AsyncJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.send_to_payment_gateway_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "user_id": str(user.pk)},
    )

    send_to_payment_gateway_async_task_action(job)

    payment_list.refresh_from_db()
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.XLSX_EXPORTING


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService")
def test_send_to_payment_gateway_action_success(
    mock_payment_gateway_service: Mock, payment_list: Any, user: Any
) -> None:
    payment_list.background_action_status = PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY
    payment_list.status = PaymentList.Status.ACCEPTED
    payment_list.save(update_fields=["background_action_status", "status"])
    job = AsyncJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.send_to_payment_gateway_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "user_id": str(user.pk)},
    )

    send_to_payment_gateway_async_task_action(job)

    payment_list.refresh_from_db()
    assert payment_list.background_action_status is None
    mock_payment_gateway_service().create_payment_instructions.assert_called_once_with(payment_list, user.email)
    mock_payment_gateway_service().add_records_to_payment_instructions.assert_called_once_with(payment_list)


@patch("hope.apps.payment.services.payment_gateway.PaymentGatewayService")
def test_send_to_payment_gateway_action_sets_error_status_on_exception(
    mock_payment_gateway_service: Mock, payment_list: Any, user: Any
) -> None:
    mock_payment_gateway_service().create_payment_instructions.side_effect = Exception("gateway error")
    payment_list.background_action_status = PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY
    payment_list.status = PaymentList.Status.ACCEPTED
    payment_list.save(update_fields=["background_action_status", "status"])
    job = AsyncJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.send_to_payment_gateway_async_task_action",
        config={"payment_list_id": str(payment_list.pk), "user_id": str(user.pk)},
    )

    with pytest.raises(Exception, match="gateway error"):
        send_to_payment_gateway_async_task_action(job)

    payment_list.refresh_from_db()
    assert payment_list.background_action_status == PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY_ERROR


@patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue_task")
def test_create_payment_list_xlsx_async_task_queues_job(mock_queue_task: Mock) -> None:
    payment_list = PaymentListFactory()
    user = UserFactory()

    create_payment_list_xlsx_async_task(payment_list, str(user.pk))

    mock_queue_task.assert_called_once()
    assert mock_queue_task.call_args.kwargs["config"] == {
        "payment_list_id": str(payment_list.id),
        "user_id": str(user.pk),
    }


def test_wu_ftp_sync_uses_default_31_day_lookback_window() -> None:
    with patch.object(western_union_reports_service, "WesternUnionReportsService") as mock_service_cls:
        lower_bound = dt.datetime.now() - dt.timedelta(days=31)
        periodic_sync_payment_list_invoices_western_union_ftp_async_task_action()
        upper_bound = dt.datetime.now() - dt.timedelta(days=31)

    mock_service_cls.return_value.process_files_since.assert_called_once()
    called_since = mock_service_cls.return_value.process_files_since.call_args[0][0]
    assert lower_bound <= called_since <= upper_bound


@override_config(WU_FTP_SYNC_LOOKBACK_DAYS=7)
def test_wu_ftp_sync_respects_configured_lookback_window() -> None:
    with patch.object(western_union_reports_service, "WesternUnionReportsService") as mock_service_cls:
        lower_bound = dt.datetime.now() - dt.timedelta(days=7)
        periodic_sync_payment_list_invoices_western_union_ftp_async_task_action()
        upper_bound = dt.datetime.now() - dt.timedelta(days=7)

    mock_service_cls.return_value.process_files_since.assert_called_once()
    called_since = mock_service_cls.return_value.process_files_since.call_args[0][0]
    assert lower_bound <= called_since <= upper_bound


@patch("hope.apps.payment.celery_tasks.send_email_notification_on_commit")
@patch("hope.apps.payment.celery_tasks.PaymentPlanPDFExportService.generate_pdf_summary")
def test_export_pdf_payment_plan_summary_action_replaces_existing_file_and_sends_email(
    mock_generate_pdf_summary: Mock,
    mock_send_email: Mock,
    payment_list: PaymentList,
    user,
) -> None:
    payment_plan = payment_list.payment_plan
    old_file = FileTempFactory(
        object_id=payment_plan.pk,
        content_type=get_content_type_for_model(payment_plan),
        created_by=user,
    )
    payment_plan.export_pdf_file_summary = old_file
    payment_plan.save(update_fields=["export_pdf_file_summary"])
    payment_list.business_area.enable_email_notification = True
    payment_list.business_area.save(update_fields=["enable_email_notification"])
    job = AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_pdf_payment_plan_summary_async_task_action",
        config={"payment_plan_id": str(payment_plan.pk), "user_id": str(user.pk)},
    )
    mock_generate_pdf_summary.return_value = (b"%PDF-1.4 test", "summary.pdf")

    export_pdf_payment_plan_summary_async_task_action(job)

    payment_plan.refresh_from_db(fields=["export_pdf_file_summary"])
    assert payment_plan.export_pdf_file_summary_id is not None
    assert payment_plan.export_pdf_file_summary_id != old_file.pk
    assert FileTemp.objects.filter(pk=old_file.pk).exists() is False
    mock_send_email.assert_called_once()


@pytest.fixture
def group_summary_pdf_job_without_email(payment_list: PaymentList, user: Any) -> AsyncRetryJob:
    payment_list.business_area.enable_email_notification = False
    payment_list.business_area.save(update_fields=["enable_email_notification"])
    return AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_pdf_payment_plan_summary_async_task_action",
        config={"payment_plan_id": str(payment_list.payment_plan_id), "user_id": str(user.pk)},
    )


@patch("hope.apps.payment.celery_tasks.send_email_notification_on_commit")
@patch("hope.apps.payment.celery_tasks.PaymentPlanPDFExportService.generate_pdf_summary")
def test_export_pdf_payment_plan_summary_action_saves_first_file_without_email(
    mock_generate_pdf_summary: Mock,
    mock_send_email: Mock,
    payment_list: PaymentList,
    group_summary_pdf_job_without_email: AsyncRetryJob,
) -> None:
    mock_generate_pdf_summary.return_value = (b"%PDF-1.4 test", "summary.pdf")

    export_pdf_payment_plan_summary_async_task_action(group_summary_pdf_job_without_email)

    payment_list.payment_plan.refresh_from_db(fields=["export_pdf_file_summary"])
    assert payment_list.payment_plan.export_pdf_file_summary_id is not None
    mock_send_email.assert_not_called()


def test_export_pdf_payment_plan_summary_queues_retry_job(django_capture_on_commit_callbacks) -> None:
    payment_plan = PaymentPlanFactory()
    user = UserFactory()

    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            export_pdf_payment_plan_summary_async_task(payment_plan, str(user.pk))

    job = AsyncRetryJob.objects.latest("pk")
    assert job.action == "hope.apps.payment.celery_tasks.export_pdf_payment_plan_summary_async_task_action"
    assert job.content_object == payment_plan
    assert job.config == {"payment_plan_id": str(payment_plan.pk), "user_id": str(user.pk)}
    assert job.description == f"Export payment plan summary pdf for {payment_plan.pk}"
    mock_queue.assert_called_once()


@pytest.fixture
def follow_up_instruction() -> Any:
    return FollowUpInstructionFactory()


def test_send_follow_up_instruction_notification_emails_action_sends_email(
    follow_up_instruction: Any, user: Any
) -> None:
    job = Mock(
        config={
            "follow_up_instruction_id": str(follow_up_instruction.id),
            "action_user_id": str(user.id),
            "action": "SEND_FOR_APPROVAL",
            "action_date": "2026-04-03T12:30:00+00:00",
        }
    )

    with patch("hope.apps.payment.notifications.PaymentNotification") as mock_notification:
        send_follow_up_instruction_notification_emails_async_task_action(job)

    assert mock_notification.call_args.args[0] == follow_up_instruction
    mock_notification.return_value.send_email_notification.assert_called_once()


def test_send_follow_up_instruction_notification_emails_queues_job(
    follow_up_instruction: Any, user: Any, django_capture_on_commit_callbacks: Any
) -> None:
    with patch("hope.apps.payment.celery_tasks.AsyncJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            send_follow_up_instruction_notification_emails_async_task(
                follow_up_instruction, "APPROVE", str(user.pk), "2026-04-03T12:30:00+00:00"
            )

    job = AsyncJob.objects.latest("pk")
    assert job.content_object == follow_up_instruction
    assert job.config == {
        "follow_up_instruction_id": str(follow_up_instruction.pk),
        "action": "APPROVE",
        "action_user_id": str(user.pk),
        "action_date": "2026-04-03T12:30:00+00:00",
    }
    mock_queue.assert_called_once()


@pytest.fixture
def instruction_with_old_summary_pdf(follow_up_instruction: Any, user: Any) -> Any:
    follow_up_instruction.export_pdf_file_summary = FileTempFactory(
        object_id=follow_up_instruction.pk,
        content_type=get_content_type_for_model(follow_up_instruction),
        created_by=user,
    )
    follow_up_instruction.save(update_fields=["export_pdf_file_summary"])
    follow_up_instruction.business_area.enable_email_notification = True
    follow_up_instruction.business_area.save(update_fields=["enable_email_notification"])
    return follow_up_instruction


@pytest.fixture
def instruction_summary_pdf_job(instruction_with_old_summary_pdf: Any, user: Any) -> AsyncRetryJob:
    return AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_pdf_follow_up_instruction_summary_async_task_action",
        config={"follow_up_instruction_id": str(instruction_with_old_summary_pdf.pk), "user_id": str(user.pk)},
    )


@patch("hope.apps.payment.celery_tasks.send_email_notification_on_commit")
@patch("hope.apps.payment.celery_tasks.FollowUpInstructionPDFExportService.generate_pdf_summary")
def test_export_pdf_follow_up_instruction_summary_action_replaces_existing_file_and_sends_email(
    mock_generate_pdf_summary: Mock,
    mock_send_email: Mock,
    instruction_with_old_summary_pdf: Any,
    instruction_summary_pdf_job: AsyncRetryJob,
) -> None:
    old_file_id = instruction_with_old_summary_pdf.export_pdf_file_summary_id
    mock_generate_pdf_summary.return_value = (b"%PDF-1.4 test", "summary.pdf")

    export_pdf_follow_up_instruction_summary_async_task_action(instruction_summary_pdf_job)

    instruction_with_old_summary_pdf.refresh_from_db(fields=["export_pdf_file_summary"])
    assert instruction_with_old_summary_pdf.export_pdf_file_summary_id not in (None, old_file_id)
    assert FileTemp.objects.filter(pk=old_file_id).exists() is False
    mock_send_email.assert_called_once()


def test_export_pdf_follow_up_instruction_summary_queues_retry_job(
    follow_up_instruction: Any, user: Any, django_capture_on_commit_callbacks: Any
) -> None:
    with patch("hope.apps.payment.celery_tasks.AsyncRetryJob.queue", autospec=True) as mock_queue:
        with django_capture_on_commit_callbacks(execute=True):
            export_pdf_follow_up_instruction_summary_async_task(follow_up_instruction, str(user.pk))

    job = AsyncRetryJob.objects.latest("pk")
    assert job.content_object == follow_up_instruction
    assert job.config == {"follow_up_instruction_id": str(follow_up_instruction.pk), "user_id": str(user.pk)}
    mock_queue.assert_called_once()


@pytest.fixture
def instruction_summary_pdf_job_without_email(follow_up_instruction: Any, user: Any) -> AsyncRetryJob:
    follow_up_instruction.business_area.enable_email_notification = False
    follow_up_instruction.business_area.save(update_fields=["enable_email_notification"])
    return AsyncRetryJob.objects.create(
        type=AsyncJobModel.JobType.JOB_TASK,
        action="hope.apps.payment.celery_tasks.export_pdf_follow_up_instruction_summary_async_task_action",
        config={"follow_up_instruction_id": str(follow_up_instruction.pk), "user_id": str(user.pk)},
    )


@patch("hope.apps.payment.celery_tasks.send_email_notification_on_commit")
@patch("hope.apps.payment.celery_tasks.FollowUpInstructionPDFExportService.generate_pdf_summary")
def test_export_pdf_follow_up_instruction_summary_action_saves_first_file_without_email(
    mock_generate_pdf_summary: Mock,
    mock_send_email: Mock,
    follow_up_instruction: Any,
    instruction_summary_pdf_job_without_email: AsyncRetryJob,
) -> None:
    mock_generate_pdf_summary.return_value = (b"%PDF-1.4 test", "summary.pdf")

    export_pdf_follow_up_instruction_summary_async_task_action(instruction_summary_pdf_job_without_email)

    follow_up_instruction.refresh_from_db(fields=["export_pdf_file_summary"])
    assert follow_up_instruction.export_pdf_file_summary_id is not None
    mock_send_email.assert_not_called()

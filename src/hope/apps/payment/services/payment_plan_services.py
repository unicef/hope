import datetime as dt
from decimal import Decimal
from itertools import groupby
import logging
from typing import TYPE_CHECKING, Any, Callable, Union, cast
from uuid import UUID

from constance import config
from django.contrib.postgres.aggregates import ArrayAgg
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import (
    BooleanField,
    Case,
    DateField,
    Exists,
    ExpressionWrapper,
    F,
    OuterRef,
    Value,
    When,
)
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.utils import timezone
from requests import RequestException
from rest_framework.exceptions import ValidationError
from rest_framework.status import is_client_error
from viewflow.fsm import NoTransition

from hope.apps.account.actor_snapshot import ActorSnapshot, build_actor_snapshot
from hope.apps.account.permissions import Permissions
from hope.apps.activity_log.utils import copy_model_object
from hope.apps.core.exchange_rates import ExchangeRates
from hope.apps.core.utils import chunks
from hope.apps.household.const import ROLE_ALTERNATE, ROLE_PRIMARY
from hope.apps.payment.celery_tasks import (
    create_payment_plan_payment_list_xlsx_async_task,
    payment_plan_full_rebuild_async_task,
    payment_plan_rebuild_stats_async_task,
    payment_plan_refresh_payees_async_task,
    prepare_child_payment_plan_async_task,
    prepare_payment_plan_async_task,
    send_payment_notification_emails_async_task,
    send_payment_plan_reconciliation_overdue_email_async_task,
    send_to_payment_gateway_async_task,
    update_exchange_rate_on_release_payments_async_task,
)
from hope.apps.payment.flows import PaymentPlanFlow
from hope.apps.payment.services.payment_household_snapshot_service import (
    create_payment_plan_snapshot_data,
)
from hope.apps.payment.utils import get_link, get_quantity_in_usd, log_payment_plan_approval
from hope.apps.targeting.services.utils import from_input_to_targeting_criteria
from hope.apps.targeting.validators import TargetingCriteriaInputValidator
from hope.apps.utils.recipients import users_with_permissions
from hope.contrib.vision.choices import VisionStatus
from hope.models import (
    Approval,
    ApprovalProcess,
    Currency,
    DeliveryMechanism,
    FinancialServiceProvider,
    Household,
    Individual,
    IndividualRoleInHousehold,
    Payment,
    PaymentDataCollector,
    PaymentHouseholdSnapshot,
    PaymentPlan,
    PaymentPlanGroup,
    PaymentPlanSplit,
    Program,
    ProgramCycle,
    TargetingCriteriaRule,
    TargetingIndividualRuleFilterBlock,
    User,
    log_create,
)

if TYPE_CHECKING:
    import uuid

    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.db.models import QuerySet

    from hope.models import FollowUpInstruction

logger = logging.getLogger(__name__)


class PaymentPlanService:
    def __init__(self, payment_plan: "PaymentPlan"):
        self.payment_plan = payment_plan

        self.action: str | None = None
        self.user: User | None = None
        self.input_data: dict | None = None
        self.actor_snapshot: ActorSnapshot | None = None

    @property
    def actions_map(self) -> dict:
        return {
            # old TP
            PaymentPlan.Action.TP_LOCK.value: self.tp_lock,
            PaymentPlan.Action.TP_UNLOCK.value: self.tp_unlock,
            PaymentPlan.Action.TP_REBUILD.value: self.tp_rebuild,
            PaymentPlan.Action.DRAFT.value: self.draft,
            # PP
            PaymentPlan.Action.LOCK.value: self.lock,
            PaymentPlan.Action.LOCK_FSP.value: self.lock_fsp,
            PaymentPlan.Action.UNLOCK.value: self.unlock,
            PaymentPlan.Action.UNLOCK_FSP.value: self.unlock_fsp,
            PaymentPlan.Action.SEND_FOR_APPROVAL.value: self.send_for_approval,
            # use the same method for Approve, Authorize, Finance Release and Reject
            PaymentPlan.Action.APPROVE.value: self.acceptance_process,
            PaymentPlan.Action.AUTHORIZE.value: self.acceptance_process,
            PaymentPlan.Action.REVIEW.value: self.acceptance_process,
            PaymentPlan.Action.REJECT.value: self.acceptance_process,
            PaymentPlan.Action.SEND_TO_PAYMENT_GATEWAY.value: self.send_to_payment_gateway,
        }

    def get_required_number_by_approval_type(self, approval_process: ApprovalProcess) -> int | None:
        approval_count_map = {
            Approval.APPROVAL: approval_process.approval_number_required,
            Approval.AUTHORIZATION: approval_process.authorization_number_required,
            Approval.FINANCE_RELEASE: approval_process.finance_release_number_required,
            Approval.REJECT: 1,  # be default only one Reject per Acceptance Process object
        }
        return approval_count_map.get(self.get_approval_type_by_action())

    def get_approval_type_by_action(self) -> str:
        if not self.action:
            raise ValueError("Action cannot be None")

        actions_to_approval_type_map = {
            PaymentPlan.Action.APPROVE.value: Approval.APPROVAL,
            PaymentPlan.Action.AUTHORIZE.value: Approval.AUTHORIZATION,
            PaymentPlan.Action.REVIEW.value: Approval.FINANCE_RELEASE,
            PaymentPlan.Action.REJECT.value: Approval.REJECT,
        }
        return actions_to_approval_type_map[self.action]

    def execute_update_status_action(
        self,
        input_data: dict,
        user: "AbstractBaseUser | AnonymousUser",
        allow_instruction_managed: bool = False,
        actor_snapshot: ActorSnapshot | None = None,
    ) -> PaymentPlan:
        """Get function from get_action_function and execute it return PaymentPlan object."""
        if self.payment_plan.is_instruction_managed and not allow_instruction_managed:
            raise ValidationError("This Payment Plan is managed by a Follow Up Instruction.")
        self.action = input_data.get("action")
        self.input_data = input_data
        self.user = cast("User", user)
        self.actor_snapshot = actor_snapshot
        self.validate_action()

        function_action = self.get_action_function()
        try:
            return function_action()
        except NoTransition:
            action_label = PaymentPlan.Action(cast("str", self.action)).label
            raise ValidationError(
                f"{action_label} is not allowed when the Payment Plan status is "
                f"{self.payment_plan.get_status_display()}."
            )

    def validate_action(self) -> None:
        actions = list(self.actions_map.keys())
        if self.action not in actions:
            raise ValidationError(f"Not Implemented Action: {self.action}. List of possible actions: {actions}")

    def get_action_function(self) -> Callable | None:
        return self.actions_map.get(self.action)

    def send_for_approval(self) -> PaymentPlan:
        background_action_status = self.payment_plan.background_action_status
        if (
            background_action_status is not None
            and background_action_status not in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES
        ):
            raise ValidationError("Another background action is already in progress.")
        actor_snapshot = self.actor_snapshot or build_actor_snapshot(self.user)
        flow = PaymentPlanFlow(self.payment_plan)
        if background_action_status in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES:
            flow.background_action_status_none()
        flow.status_send_to_approval()
        self.payment_plan.save()
        # create new ApprovalProcess
        ApprovalProcess.objects.create(
            payment_plan=self.payment_plan,
            sent_for_approval_by=self.user,
            sent_for_approval_date=timezone.now(),
            approval_number_required=self.payment_plan.approval_number_required,
            authorization_number_required=self.payment_plan.authorization_number_required,
            finance_release_number_required=self.payment_plan.finance_release_number_required,
            **actor_snapshot.as_model_fields("sent_for_approval_by"),
        )
        send_payment_notification_emails_async_task(
            self.payment_plan,
            PaymentPlan.Action.SEND_FOR_APPROVAL.value,
            str(self.user.pk),
            timezone.now().isoformat(),
        )
        return self.payment_plan

    def send_to_payment_gateway(self) -> PaymentPlan:
        with transaction.atomic():
            payment_plan = PaymentPlan.objects.select_for_update().get(pk=self.payment_plan.pk)

            if payment_plan.background_action_status == PaymentPlan.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY:
                raise ValidationError("Sending in progress")
            if not payment_plan.can_send_to_payment_gateway:
                raise ValidationError("Already sent to Payment Gateway")

            flow = PaymentPlanFlow(payment_plan)
            flow.background_action_status_send_to_payment_gateway()
            payment_plan.save(update_fields=["background_action_status"])

            transaction.on_commit(lambda: send_to_payment_gateway_async_task(payment_plan, str(self.user.pk)))

        self.payment_plan = payment_plan
        return self.payment_plan

    def release_from_vision(self, actor_snapshot: ActorSnapshot | None = None) -> PaymentPlan:
        if self.payment_plan.status != PaymentPlan.Status.IN_REVIEW:
            raise ValidationError("Only an in-review Payment Plan can be released by Vision")

        old_payment_plan = copy_model_object(self.payment_plan)
        approval_process = self.payment_plan.approval_process.first()
        if not approval_process:
            raise ValidationError(f"Approval Process object not found for PaymentPlan {self.payment_plan.pk}")

        # Automatic Vision release uses the required, protected Payment Plan creator as its finance-release actor.
        release_actor = self.payment_plan.created_by
        if actor_snapshot is None:
            actor_snapshot = build_actor_snapshot(release_actor)
        Approval.objects.create(
            approval_process=approval_process,
            created_by=release_actor,
            type=Approval.FINANCE_RELEASE,
            comment=None,
            **actor_snapshot.as_model_fields("created_by"),
        )
        log_payment_plan_approval(self.payment_plan, release_actor, Approval.FINANCE_RELEASE, None)

        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_mark_as_reviewed()
        self.payment_plan.save()
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=release_actor,
            programs=self.payment_plan.program.pk,
            old_object=old_payment_plan,
            new_object=self.payment_plan,
        )

        release_user_id = str(release_actor.pk)
        transaction.on_commit(
            lambda: update_exchange_rate_on_release_payments_async_task(self.payment_plan, release_user_id)
        )
        send_payment_notification_emails_async_task(
            self.payment_plan,
            PaymentPlan.Action.REVIEW.value,
            release_user_id,
            timezone.now().isoformat(),
        )
        return self.payment_plan

    def _invalidate_vision_attempt_before_manual_release(self) -> None:
        has_pending_attempt = (
            self.payment_plan.sent_to_vision or self.payment_plan.vision_status != VisionStatus.NOT_SENT.value
        )
        if not has_pending_attempt or self.payment_plan.vision_integration_enabled:
            return

        from hope.contrib.vision.services import VisionService

        # Manual release while Vision is disabled replaces the pending automatic workflow. Reset the attempt so that
        # re-enabling Vision later does not treat the accepted plan as Vision-managed and block manual delivery.
        VisionService.invalidate_attempt(self.payment_plan)

    def tp_lock(self) -> PaymentPlan:
        if self.payment_plan.build_status != PaymentPlan.BuildStatus.BUILD_STATUS_OK:
            raise ValidationError("Can only be locked when Build Status OK")
        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_tp_lock()
        self.payment_plan.save(update_fields=("status", "status_date", "updated_at"))

        return self.payment_plan

    def tp_unlock(self) -> PaymentPlan:
        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_tp_open()
        flow.build_status_pending()
        self.payment_plan.save(update_fields=("build_status", "built_at", "status", "status_date", "updated_at"))
        transaction.on_commit(lambda: payment_plan_rebuild_stats_async_task(self.payment_plan))

        return self.payment_plan

    def tp_rebuild(self) -> PaymentPlan:
        if self.payment_plan.status not in [
            PaymentPlan.Status.TP_OPEN,
            PaymentPlan.Status.TP_LOCKED,
        ]:
            raise ValidationError("Can only Rebuild Population for Locked or Open Population status")

        flow = PaymentPlanFlow(self.payment_plan)
        flow.build_status_pending()
        self.payment_plan.save(update_fields=("build_status", "built_at", "updated_at"))
        transaction.on_commit(lambda: payment_plan_full_rebuild_async_task(self.payment_plan))
        return self.payment_plan

    def draft(self) -> PaymentPlan:
        if not self.payment_plan.financial_service_provider:
            raise ValidationError("Can only promote to Payment Plan if DM/FSP is chosen.")
        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_draft()
        self.payment_plan.save(update_fields=("status_date", "status", "updated_at"))
        return self.payment_plan

    def open(self, input_data: dict) -> PaymentPlan:
        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_open()
        dispersion_end_date = input_data["dispersion_end_date"]
        if not dispersion_end_date or dispersion_end_date <= timezone.now().date():
            raise ValidationError(f"Dispersion End Date [{dispersion_end_date}] cannot be a past date")

        self.payment_plan.currency = input_data["currency"]
        self.payment_plan.dispersion_start_date = input_data["dispersion_start_date"]
        self.payment_plan.dispersion_end_date = dispersion_end_date
        try:
            self.payment_plan.exchange_rate = self.payment_plan.get_exchange_rate()
        except RequestException as e:
            if e.response is not None and is_client_error(e.response.status_code):
                logger.error("UNORE rejected exchange rate request for PaymentPlan %s: %s", self.payment_plan.pk, e)
            else:
                logger.warning("Failed to fetch UNORE exchange rate for PaymentPlan %s: %s", self.payment_plan.pk, e)
            self.payment_plan.exchange_rate = None

        self.payment_plan.save(
            update_fields=(
                "status_date",
                "status",
                "currency",
                "dispersion_start_date",
                "dispersion_end_date",
                "exchange_rate",
                "updated_at",
            )
        )
        self.payment_plan.program_cycle.set_active()

        # add currency
        Payment.objects.filter(parent=self.payment_plan).update(currency=self.payment_plan.currency)
        self.payment_plan.update_money_fields()

        return self.payment_plan

    def lock(self) -> PaymentPlan:
        if not self.payment_plan.can_be_locked:
            raise ValidationError("At least one valid Payment should exist in order to Lock the Payment Plan")

        user_id = str(self.user.pk) if self.user else None
        self.payment_plan.eligible_payments_with_conflicts.filter(payment_plan_hard_conflicted=True).update_and_log(
            {
                "conflicted": True,
                "status": Payment.STATUS_NOT_ELIGIBLE,
                "status_date": timezone.now(),
            },
            user_id,
        )
        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_lock()
        self.payment_plan.update_population_count_fields()
        self.payment_plan.update_money_fields()

        self.payment_plan.save()

        return self.payment_plan

    def clear_lock_conflicts(self) -> None:
        """Undo what lock() did to hard-conflicted payments."""
        restorable_payments = self.payment_plan.payment_items.filter(
            status=Payment.STATUS_NOT_ELIGIBLE,
            excluded=False,
            has_valid_wallet=True,
        )
        user_id = str(self.user.pk) if self.user else None
        restorable_payments.update_and_log(
            {
                "conflicted": False,
                "status": Payment.STATUS_PENDING,
                "status_date": timezone.now(),
            },
            user_id,
        )
        self.payment_plan.payment_items.filter(conflicted=True).update_and_log({"conflicted": False}, user_id)

    def unlock(self) -> PaymentPlan:
        self.clear_lock_conflicts()
        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_unlock()
        self.payment_plan.update_population_count_fields()
        self.payment_plan.update_money_fields()
        self.payment_plan.remove_export_files()

        self.payment_plan.save()

        return self.payment_plan

    def lock_fsp(self) -> PaymentPlan:
        dm = getattr(self.payment_plan, "delivery_mechanism", None)
        fsp = getattr(self.payment_plan, "financial_service_provider", None)
        if not dm or not fsp:
            raise ValidationError("Payment Plan doesn't have FSP / DeliveryMechanism assigned.")
        background_action_status = self.payment_plan.background_action_status
        if (
            background_action_status is not None
            and background_action_status not in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES
        ):
            raise ValidationError("Another background action is already in progress.")

        if self.payment_plan.eligible_payments.filter(financial_service_provider__isnull=True).exists():
            self.payment_plan.eligible_payments.update(
                financial_service_provider=self.payment_plan.financial_service_provider,
                delivery_type=self.payment_plan.delivery_mechanism,
            )
        if self.payment_plan.eligible_payments.filter(entitlement_quantity__isnull=True).exists():
            raise ValidationError("All Payments must have entitlement quantity set.")

        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_lock_fsp()
        self.payment_plan.save()

        return self.payment_plan

    def unlock_fsp(self) -> PaymentPlan | None:
        background_action_status = self.payment_plan.background_action_status
        if (
            background_action_status is not None
            and background_action_status not in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES
        ):
            raise ValidationError("Another background action is already in progress.")
        flow = PaymentPlanFlow(self.payment_plan)
        if background_action_status in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES:
            flow.background_action_status_none()
        flow.status_unlock_fsp()
        self.payment_plan.save()

        return self.payment_plan

    def acceptance_process(self) -> PaymentPlan | None:
        if self.action == PaymentPlan.Action.REVIEW.value and self.payment_plan.vision_managed:
            raise ValidationError("Vision-managed Payment Plans are released automatically after FC assignment")

        # The AD call happens before the row lock below is taken, so a slow lookup never blocks other actions.
        actor_snapshot = self.actor_snapshot or build_actor_snapshot(self.user)
        self.actor_snapshot = actor_snapshot
        with transaction.atomic():
            self.payment_plan = (
                PaymentPlan.objects.select_for_update(of=("self",))
                .select_related("program_cycle")
                .get(pk=self.payment_plan.pk)
            )
            self.validate_payment_plan_status_to_acceptance_process_approval_type()

            # every time we will create Approval for first created AcceptanceProcess
            # init creation AcceptanceProcess added in send_for_approval()
            approval_process = self.payment_plan.approval_process.first()
            if not approval_process:
                logging.exception("Approval Process object not found for PaymentPlan %s", self.payment_plan.pk)
                raise ValidationError(f"Approval Process object not found for PaymentPlan {self.payment_plan.pk}")

            # validate approval required number and user as well
            self.validate_acceptance_process_approval_count(approval_process)

            approval_type = self.get_approval_type_by_action()
            approval_comment = self.input_data.get("comment")
            approval_data = {
                "approval_process": approval_process,
                "created_by": self.user,
                "type": approval_type,
                "comment": approval_comment,
                **actor_snapshot.as_model_fields("created_by"),
            }
            Approval.objects.create(**approval_data)
            log_payment_plan_approval(self.payment_plan, self.user, approval_type, approval_comment)

            # base on approval required number check if we need update PaymentPlan status after creation new Approval
            self.check_payment_plan_and_update_status(approval_process)

        return self.payment_plan

    def validate_payment_plan_status_to_acceptance_process_approval_type(self) -> None:
        action_to_statuses_map = {
            PaymentPlan.Action.APPROVE.value: [PaymentPlan.Status.IN_APPROVAL],
            PaymentPlan.Action.AUTHORIZE.value: [PaymentPlan.Status.IN_AUTHORIZATION],
            PaymentPlan.Action.REVIEW.value: [PaymentPlan.Status.IN_REVIEW],
            PaymentPlan.Action.REJECT.value: [
                PaymentPlan.Status.IN_APPROVAL,
                PaymentPlan.Status.IN_AUTHORIZATION,
                PaymentPlan.Status.IN_REVIEW,
            ],
        }
        if self.action and self.payment_plan.status not in action_to_statuses_map[self.action]:
            raise ValidationError(
                f"Not possible to create {self.action} for Payment Plan within status {self.payment_plan.status}"
            )

    def validate_acceptance_process_approval_count(self, approval_process: ApprovalProcess) -> None:
        approval_type = self.get_approval_type_by_action()
        required_number = self.get_required_number_by_approval_type(approval_process)
        if approval_process.approvals.filter(type=approval_type).count() >= required_number:  # type: ignore[operator]
            raise ValidationError(
                f"Can't create new approval. Required Number ({required_number}) of {approval_type} is already created"
            )
        # validate if the user can create approval
        # for test purposes this validation can be skipped
        if not config.PM_ACCEPTANCE_PROCESS_USER_HAVE_MULTIPLE_APPROVALS:
            approvals_by_user = approval_process.approvals.filter(created_by=self.user)

            # validate REJECT based on status payment plan
            if approval_type == Approval.REJECT:
                status_to_approval_type_map = {
                    PaymentPlan.Status.IN_APPROVAL: Approval.APPROVAL,
                    PaymentPlan.Status.IN_AUTHORIZATION.name: Approval.AUTHORIZATION,
                    PaymentPlan.Status.IN_REVIEW.name: Approval.FINANCE_RELEASE,
                }

                created_approval_type = status_to_approval_type_map[self.payment_plan.status]
                if approvals_by_user.filter(type=created_approval_type).exists():
                    raise ValidationError(
                        f"Can't create {approval_type}. User have already created {created_approval_type}"
                    )
            # validate other approval types
            elif approvals_by_user.filter(type=approval_type).exists():
                raise ValidationError(f"Can't create new {approval_type}. User have already created {approval_type}")

    def _record_actor(self, approval_process: ApprovalProcess, field: str) -> None:
        setattr(approval_process, field, self.user)
        (self.actor_snapshot or build_actor_snapshot(self.user)).apply_to(approval_process, field)

    def check_payment_plan_and_update_status(self, approval_process: ApprovalProcess) -> None:
        approval_type = self.get_approval_type_by_action()
        required_number = self.get_required_number_by_approval_type(approval_process)

        if approval_process.approvals.filter(type=approval_type).count() >= required_number:  # type: ignore[operator]
            notification_action = None
            should_notify_vision_of_rejection = False
            if approval_type == Approval.APPROVAL:
                flow = PaymentPlanFlow(self.payment_plan)
                flow.status_approve()
                self._record_actor(approval_process, "sent_for_authorization_by")
                approval_process.sent_for_authorization_date = timezone.now()
                approval_process.save()
                notification_action = PaymentPlan.Action.APPROVE

            send_to_vision = False
            if approval_type == Approval.AUTHORIZATION:
                flow = PaymentPlanFlow(self.payment_plan)
                flow.status_authorize()
                self._record_actor(approval_process, "sent_for_finance_release_by")
                approval_process.sent_for_finance_release_date = timezone.now()
                approval_process.save()
                notification_action = PaymentPlan.Action.AUTHORIZE
                send_to_vision = self.payment_plan.vision_integration_enabled

            if approval_type == Approval.FINANCE_RELEASE:
                self._invalidate_vision_attempt_before_manual_release()
                flow = PaymentPlanFlow(self.payment_plan)
                flow.status_mark_as_reviewed()
                notification_action = PaymentPlan.Action.REVIEW
                # AB#272790
                release_user_id = str(self.user.pk) if self.user else None
                transaction.on_commit(
                    lambda: update_exchange_rate_on_release_payments_async_task(self.payment_plan, release_user_id)
                )

            if approval_type == Approval.REJECT:
                should_notify_vision_of_rejection = self.payment_plan.sent_to_vision

                # Reset every started attempt, including local SEND_FAILED state that Vision never received, so a
                # later authorization starts a clean workflow.
                if should_notify_vision_of_rejection or self.payment_plan.vision_status != VisionStatus.NOT_SENT.value:
                    from hope.contrib.vision.services import VisionService

                    VisionService.invalidate_attempt(self.payment_plan)
                flow = PaymentPlanFlow(self.payment_plan)
                flow.status_reject()

            if notification_action:
                send_payment_notification_emails_async_task(
                    self.payment_plan,
                    notification_action.value,
                    str(self.user.id),
                    timezone.now().isoformat(),
                )

            self.payment_plan.save()
            if should_notify_vision_of_rejection:
                from hope.contrib.vision.tasks import notify_payment_plan_status_to_vision_async_task

                payment_plan = self.payment_plan
                user_id = str(self.user.pk)
                transaction.on_commit(
                    lambda: notify_payment_plan_status_to_vision_async_task(
                        payment_plan,
                        user_id,
                        "REJECTED",
                    ),
                    robust=True,
                )
            if send_to_vision:
                from hope.contrib.vision.tasks import send_payment_plan_to_vision_async_task

                payment_plan = self.payment_plan
                user_id = str(payment_plan.created_by_id)
                transaction.on_commit(lambda: send_payment_plan_to_vision_async_task(payment_plan, user_id))

    @staticmethod
    def create_payments(payment_plan: PaymentPlan) -> None:
        if not (pp_split := payment_plan.splits.first()):
            pp_split = PaymentPlanSplit.objects.create(payment_plan=payment_plan)

        payments_to_create = []
        household_rows, collectors_by_id, wallet_validity_by_collector_id = PaymentPlanService._resolve_collectors(
            payment_plan, payment_plan.household_list
        )
        delivery_mechanism = payment_plan.delivery_mechanism
        financial_service_provider = payment_plan.financial_service_provider

        for household in household_rows:
            collector, collector_type = PaymentPlanService._get_collector(household, collectors_by_id)

            payments_to_create.append(
                Payment(
                    parent=payment_plan,
                    parent_split=pp_split,
                    program_id=payment_plan.program_cycle.program_id,
                    business_area_id=payment_plan.business_area_id,
                    status=(
                        Payment.STATUS_PENDING
                        if wallet_validity_by_collector_id[collector.id]
                        else Payment.STATUS_NOT_ELIGIBLE
                    ),
                    status_date=timezone.now(),
                    household_id=household["pk"],
                    head_of_household_id=household["head_of_household"],
                    collector=collector,
                    collector_type=collector_type,
                    currency=payment_plan.currency,
                    financial_service_provider=financial_service_provider,
                    delivery_type=delivery_mechanism,
                    has_valid_wallet=wallet_validity_by_collector_id[collector.id],
                )
            )
        try:
            Payment.objects.bulk_create(payments_to_create)
        except IntegrityError as e:
            raise ValidationError("Duplicated Households in provided Targeting List") from e
        payment_plan.refresh_from_db()
        create_payment_plan_snapshot_data(payment_plan)
        PaymentPlanService.generate_signature(payment_plan)

    @staticmethod
    def _resolve_collectors(
        payment_plan: PaymentPlan, households: "QuerySet"
    ) -> tuple[list[dict[str, Any]], dict[UUID, Individual], dict[UUID, bool]]:
        """Pick each household's collector and check its wallet against the plan's FSP and delivery mechanism."""
        use_alt_collector_set = {
            i.strip()
            for row in payment_plan.rules.all().values_list("alternative_collectors_ids", flat=True)
            if row
            for i in row.split(",")
            if i.strip()
        }
        hh_ids = {i for i in use_alt_collector_set if i.startswith("HH")}
        ind_ids = {i for i in use_alt_collector_set if i.startswith("IND")}

        individuals_match = Individual.objects.filter(
            household_id=OuterRef("pk"),
            unicef_id__in=ind_ids,
        )
        household_rows = list(
            households.annotate(
                pr_collector=IndividualRoleInHousehold.objects.filter(
                    household=OuterRef("pk"), role=ROLE_PRIMARY
                ).values("individual")[:1],
                alt_collector=IndividualRoleInHousehold.objects.filter(
                    household=OuterRef("pk"), role=ROLE_ALTERNATE
                ).values("individual")[:1],
                individuals_unicef_ids=ArrayAgg("individuals__unicef_id"),
                use_alt_collector=Case(
                    When(unicef_id__in=hh_ids, then=Value(True)),
                    When(Exists(individuals_match), then=Value(True)),
                    default=Value(False),
                    output_field=BooleanField(),
                ),
            )
            .all()
            .values("pk", "pr_collector", "alt_collector", "unicef_id", "head_of_household", "use_alt_collector")
        )

        collector_ids = {
            household["alt_collector"] if household["use_alt_collector"] else household["pr_collector"]
            for household in household_rows
        }
        collector_ids.discard(None)
        collectors_by_id = {
            collector.id: collector
            for collector in Individual.objects.filter(id__in=collector_ids).select_related("household__country")
        }
        wallet_validity_by_collector_id = PaymentDataCollector.validate_accounts(
            payment_plan.financial_service_provider,
            payment_plan.delivery_mechanism,
            collectors_by_id.values(),
        )
        return household_rows, collectors_by_id, wallet_validity_by_collector_id

    @staticmethod
    def _get_collector(
        household: dict[str, Any],
        collectors_by_id: dict[UUID, Individual] | None = None,
    ) -> tuple[Individual, str]:
        use_alt_collector = household.get("use_alt_collector", False)
        if use_alt_collector:
            collector_id = household.get("alt_collector")
            collector_type = ROLE_ALTERNATE
        else:
            collector_id = household.get("pr_collector")
            collector_type = ROLE_PRIMARY

        if not collector_id:
            msg = f"Couldn't find a {collector_type} collector in {household['unicef_id']}"
            logging.exception(msg)
            raise ValidationError(msg)

        collector = collectors_by_id.get(collector_id) if collectors_by_id is not None else None
        if collector is None:
            collector = Individual.objects.get(id=collector_id)
        return collector, collector_type

    @staticmethod
    def generate_signature(payment_plan: PaymentPlan) -> None:
        payments_queryset = payment_plan.eligible_payments.select_related(
            "household_snapshot", "currency", "delivery_type"
        ).all()
        paginator = Paginator(payments_queryset, 500)
        for page_number in paginator.page_range:
            payments = paginator.page(page_number).object_list
            for payment in payments:
                payment.update_signature_hash()
            Payment.objects.bulk_update(payments, ["signature_hash"])

    def create_targeting_criteria(self, targeting_criteria_input: dict, program: Program) -> None:
        TargetingCriteriaInputValidator.validate(targeting_criteria_input, program)

        # Update the payment plan with targeting criteria fields
        self.payment_plan.flag_exclude_if_active_adjudication_ticket = targeting_criteria_input.get(
            "flag_exclude_if_active_adjudication_ticket", self.payment_plan.flag_exclude_if_active_adjudication_ticket
        )
        self.payment_plan.flag_exclude_if_on_sanction_list = targeting_criteria_input.get(
            "flag_exclude_if_on_sanction_list", self.payment_plan.flag_exclude_if_on_sanction_list
        )
        self.payment_plan.save()

        from_input_to_targeting_criteria(targeting_criteria_input, program, self.payment_plan)

    @staticmethod
    def create(input_data: dict, user: "User", program: Program) -> PaymentPlan:
        business_area = program.business_area
        program_cycle = get_object_or_404(ProgramCycle, pk=input_data["program_cycle_id"], program=program)
        if program_cycle.status == ProgramCycle.FINISHED:
            raise ValidationError("Impossible to create Target Population for Programme Cycle within Finished status")

        if program.status != Program.ACTIVE:
            raise ValidationError("Impossible to create Target Population for Programme within not Active status")

        pp_name = input_data.get("name", "").strip()
        if PaymentPlan.objects.filter(name=pp_name, program_cycle__program=program, is_removed=False).exists():
            raise ValidationError(f"Target Population with name: {pp_name} and program: {program.name} already exists.")

        if not (
            payment_plan_group := PaymentPlanGroup.objects.filter(
                pk=input_data["payment_plan_group_id"], cycle=program_cycle
            ).first()
        ):
            raise ValidationError("Payment Plan Group does not exist in the given Programme Cycle.")

        with transaction.atomic():
            payment_plan = PaymentPlan.objects.create(
                business_area=business_area,
                created_by=user,
                program_cycle=program_cycle,
                payment_plan_group=payment_plan_group,
                name=input_data["name"],
                status_date=timezone.now(),
                start_date=program_cycle.start_date,
                end_date=program_cycle.end_date,
                status=PaymentPlan.Status.TP_OPEN,
                build_status=PaymentPlan.BuildStatus.BUILD_STATUS_PENDING,
                built_at=timezone.now(),
                excluded_ids=input_data.get("excluded_ids", "").strip(),
                exclusion_reason=input_data.get("exclusion_reason", "").strip(),
            )

            payment_plan.payment_plan_purposes.set(input_data["payment_plan_purposes"])

            fsp_id = input_data.get("fsp_id")
            delivery_mechanism_code = input_data.get("delivery_mechanism_code")

            if fsp_id and delivery_mechanism_code:
                fsp = get_object_or_404(FinancialServiceProvider, pk=fsp_id, allowed_business_areas=business_area)
                PaymentPlanService._check_group_fsp_consistency(payment_plan_group, fsp)
                delivery_mechanism = get_object_or_404(DeliveryMechanism, code=delivery_mechanism_code)
                payment_plan.financial_service_provider = fsp
                payment_plan.delivery_mechanism = delivery_mechanism
                payment_plan.save(update_fields=["financial_service_provider", "delivery_mechanism", "updated_at"])

            targeting_criteria_data = {
                "rules": input_data["rules"],
                "flag_exclude_if_on_sanction_list": input_data["flag_exclude_if_on_sanction_list"],
                "flag_exclude_if_active_adjudication_ticket": input_data["flag_exclude_if_active_adjudication_ticket"],
            }
            PaymentPlanService(payment_plan).create_targeting_criteria(targeting_criteria_data, program)

            transaction.on_commit(lambda: prepare_payment_plan_async_task(payment_plan))

        return payment_plan

    def _validate_update_permissions(self, input_data: dict) -> None:
        excluded_ids = input_data.get("excluded_ids")
        exclusion_reason = input_data.get("exclusion_reason")
        rules = input_data.get("rules")
        vulnerability_score_min = input_data.get("vulnerability_score_min")
        vulnerability_score_max = input_data.get("vulnerability_score_max")
        dispersion_start_date = input_data.get("dispersion_start_date")
        dispersion_end_date = input_data.get("dispersion_end_date")

        self._validate_pp_status(
            dispersion_end_date,
            dispersion_start_date,
            excluded_ids,
            exclusion_reason,
            input_data,
            rules=rules,
            vulnerability_score_max=vulnerability_score_max,
            vulnerability_score_min=vulnerability_score_min,
        )

    def _update_fsp_and_delivery_mechanism(self, fsp_id: str | None, delivery_mechanism_code: str | None) -> bool:
        if not self.payment_plan.is_population_open():
            return False

        current_fsp = self.payment_plan.financial_service_provider
        current_dm = self.payment_plan.delivery_mechanism
        has_current_values = current_fsp is not None or current_dm is not None

        if not (fsp_id and delivery_mechanism_code) and has_current_values:
            self.payment_plan.financial_service_provider = None
            self.payment_plan.delivery_mechanism = None
            return True
        if fsp_id and delivery_mechanism_code:
            fsp = get_object_or_404(
                FinancialServiceProvider,
                pk=fsp_id,
                allowed_business_areas=self.payment_plan.business_area,
            )
            delivery_mechanism = get_object_or_404(DeliveryMechanism, code=delivery_mechanism_code)
            if current_fsp != fsp or current_dm != delivery_mechanism:
                self.payment_plan.financial_service_provider = fsp
                self.payment_plan.delivery_mechanism = delivery_mechanism
                return True
        return False

    def _set_vulnerability_scores(self, input_data: dict) -> bool:
        """Apply vulnerability score bounds; return whether either changed."""
        vulnerability_filter = False
        vulnerability_score_min = input_data.get("vulnerability_score_min")
        vulnerability_score_max = input_data.get("vulnerability_score_max")
        if vulnerability_score_min != self.payment_plan.vulnerability_score_min:
            vulnerability_filter = True
            self.payment_plan.vulnerability_score_min = vulnerability_score_min
        if vulnerability_score_max != self.payment_plan.vulnerability_score_max:
            vulnerability_filter = True
            self.payment_plan.vulnerability_score_max = vulnerability_score_max
        return vulnerability_filter

    def update(self, input_data: dict) -> PaymentPlan:
        program = self.payment_plan.program_cycle.program
        should_update_money_stats = False
        should_rebuild_list = False

        self._validate_update_permissions(input_data)

        name = input_data.get("name")
        rules = input_data.get("rules")
        dispersion_start_date = input_data.get("dispersion_start_date")
        dispersion_end_date = input_data.get("dispersion_end_date")
        fsp_id = input_data.get("fsp_id")

        if name:
            name = self._validate_pp_name(name, program)
            self.payment_plan.name = name

        if self.payment_plan.plan_type == PaymentPlan.PlanType.FOLLOW_UP:
            # can change only dispersion_start_date/dispersion_end_date for Follow Up Payment Plan
            # remove not editable fields
            input_data.pop("currency", None)

        self._set_program_cycle(input_data)
        self._set_group_for_open_pp(input_data)

        vulnerability_filter = self._set_vulnerability_scores(input_data)

        if rules and self.payment_plan.status == PaymentPlan.Status.TP_OPEN:
            targeting_criteria_input = {"rules": input_data["rules"]}
            self._set_additional_flags_for_tp(input_data, targeting_criteria_input)
            should_rebuild_list = True
            self.payment_plan.rules.all().delete()
            self.create_targeting_criteria(targeting_criteria_input, program)

        excluded_ids, exclusion_reason = input_data.get("excluded_ids"), input_data.get("exclusion_reason")
        if excluded_ids != self.payment_plan.excluded_ids:
            should_rebuild_list = True
            self.payment_plan.excluded_ids = excluded_ids
        if exclusion_reason != self.payment_plan.exclusion_reason:
            should_rebuild_list = True
            self.payment_plan.exclusion_reason = exclusion_reason

        self._set_dispersion_dates(dispersion_end_date, dispersion_start_date)

        new_currency = input_data.get("currency")
        if new_currency and new_currency != self.payment_plan.currency:
            self._validate_transfer_to_digital_wallet_and_usdc(new_currency)
            self.payment_plan.currency = new_currency
            should_update_money_stats = True
            Payment.objects.filter(parent=self.payment_plan).update(currency=self.payment_plan.currency)

        if self._update_fsp_and_delivery_mechanism(fsp_id, input_data.get("delivery_mechanism_code")):
            should_rebuild_list = True

        self._check_group_fsp_consistency(
            self.payment_plan.payment_plan_group,
            self.payment_plan.financial_service_provider,
            exclude_pk=self.payment_plan.pk,
        )
        self.payment_plan.save()

        self._update_purposes(input_data.get("payment_plan_purposes"))

        # prevent race between commit transaction and using in task
        transaction.on_commit(
            lambda: PaymentPlanService.rebuild_payment_plan_population(
                should_rebuild_list,
                should_update_money_stats,
                vulnerability_filter,
                self.payment_plan,
                str(self.user.pk) if self.user else None,
            )
        )
        return self.payment_plan

    def _update_purposes(self, purposes: list | None) -> None:
        if purposes is not None:
            self.payment_plan.payment_plan_purposes.set(purposes)

    def _set_program_cycle(self, input_data: dict) -> None:
        if program_cycle_id := input_data.get("program_cycle_id"):
            program_cycle = get_object_or_404(
                ProgramCycle, pk=program_cycle_id, program=self.payment_plan.program_cycle.program
            )
            if program_cycle == self.payment_plan.program_cycle:
                return
            if self.payment_plan.status != PaymentPlan.Status.TP_OPEN:
                raise ValidationError("Programme Cycle can be changed only within Open status")
            self._validate_pp_cycle(program_cycle)
            self.payment_plan.program_cycle = program_cycle
            if not (payment_plan_group_id := input_data.get("payment_plan_group_id")):
                raise ValidationError("Payment Plan Group is required when changing Programme Cycle.")
            if not (
                payment_plan_group := PaymentPlanGroup.objects.filter(
                    pk=payment_plan_group_id, cycle=program_cycle
                ).first()
            ):
                raise ValidationError("Payment Plan Group does not exist in the given Programme Cycle.")
            self.payment_plan.payment_plan_group = payment_plan_group

    def _set_group_for_open_pp(self, input_data: dict) -> None:
        """Allow reassigning the group on an open payment plan without changing its cycle."""
        if self.payment_plan.status != PaymentPlan.Status.TP_OPEN:
            return
        payment_plan_group_id = input_data.get("payment_plan_group_id")
        if not payment_plan_group_id:
            return
        # Skip: cycle is changing, _set_program_cycle already handles the group in that case
        new_cycle_id = input_data.get("program_cycle_id")
        if new_cycle_id and new_cycle_id != self.payment_plan.program_cycle_id:
            return
        if not (
            payment_plan_group := PaymentPlanGroup.objects.filter(
                pk=payment_plan_group_id, cycle=self.payment_plan.program_cycle
            ).first()
        ):
            raise ValidationError("Payment Plan Group does not exist in the given Programme Cycle.")
        # Check FSP consistency using the current FSP before _update_fsp_and_delivery_mechanism may clear it.
        self._check_group_fsp_consistency(
            payment_plan_group,
            self.payment_plan.financial_service_provider,
            exclude_pk=self.payment_plan.pk,
        )
        self.payment_plan.payment_plan_group = payment_plan_group

    def _set_dispersion_dates(self, dispersion_end_date: Any | None, dispersion_start_date: Any | None) -> None:
        if dispersion_start_date and dispersion_start_date != self.payment_plan.dispersion_start_date:
            self.payment_plan.dispersion_start_date = dispersion_start_date

        if dispersion_end_date and dispersion_end_date != self.payment_plan.dispersion_end_date:
            self._validate_dispersion_end_date(dispersion_end_date)
            self.payment_plan.dispersion_end_date = dispersion_end_date

    def _validate_pp_status(
        self,
        dispersion_end_date: Any,
        dispersion_start_date: Any,
        excluded_ids: Any,
        exclusion_reason: Any,
        input_data: dict,
        **kwargs: Any,
    ) -> None:
        rules = kwargs.get("rules")
        vulnerability_score_max = kwargs.get("vulnerability_score_max")
        vulnerability_score_min = kwargs.get("vulnerability_score_min")
        if any([excluded_ids, exclusion_reason, rules]) and not self.payment_plan.is_population_open():
            raise ValidationError(f"Not Allow edit targeting criteria within status {self.payment_plan.status}")

        if not self.payment_plan.is_population_locked() and (vulnerability_score_min or vulnerability_score_max):
            raise ValidationError(
                "You can only set vulnerability_score_min and vulnerability_score_max on Locked Population status"
            )

        if any(
            [dispersion_start_date, dispersion_end_date, input_data.get("currency")]
        ) and self.payment_plan.status not in [
            PaymentPlan.Status.OPEN,
            PaymentPlan.Status.DRAFT,
        ]:
            raise ValidationError(f"Not Allow edit Payment Plan within status {self.payment_plan.status}")

    def _validate_transfer_to_digital_wallet_and_usdc(self, new_currency: Currency) -> None:
        delivery_mechanism = self.payment_plan.delivery_mechanism
        if (
            new_currency.code == "USDC"
            and delivery_mechanism.transfer_type != DeliveryMechanism.TransferType.DIGITAL.value
        ) or (
            new_currency.code != "USDC"
            and delivery_mechanism.transfer_type == DeliveryMechanism.TransferType.DIGITAL.value
        ):
            raise ValidationError(
                "For delivery mechanism Transfer to Digital Wallet only currency USDC can be assigned."
            )

    def _validate_dispersion_end_date(self, dispersion_end_date: dt.date) -> None:
        if dispersion_end_date <= timezone.now().date():
            raise ValidationError(f"Dispersion End Date [{dispersion_end_date}] cannot be a past date")

    def _set_additional_flags_for_tp(self, input_data: dict, targeting_criteria_input: dict) -> None:
        if "flag_exclude_if_on_sanction_list" in input_data:
            targeting_criteria_input["flag_exclude_if_on_sanction_list"] = input_data[
                "flag_exclude_if_on_sanction_list"
            ]
        if "flag_exclude_if_active_adjudication_ticket" in input_data:
            targeting_criteria_input["flag_exclude_if_active_adjudication_ticket"] = input_data[
                "flag_exclude_if_active_adjudication_ticket"
            ]

    @staticmethod
    def _check_group_fsp_consistency(
        group: PaymentPlanGroup | None,
        fsp: FinancialServiceProvider | None,
        exclude_pk: "uuid.UUID | None" = None,
    ) -> None:
        """Raise ValidationError if fsp conflicts with another plan already in this group."""
        if group is None or fsp is None:
            return
        qs = (
            PaymentPlan.objects.filter(payment_plan_group=group)
            .exclude(financial_service_provider__isnull=True)
            .exclude(financial_service_provider=fsp)
        )
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        if existing_fsp_name := qs.values_list("financial_service_provider__name", flat=True).first():
            raise ValidationError(
                f"Payment plans in the same group must share the same FSP. This group uses FSP '{existing_fsp_name}'."
            )

    def _validate_pp_cycle(self, program_cycle: ProgramCycle) -> None:
        if program_cycle.status == ProgramCycle.FINISHED:
            raise ValidationError("Not possible to assign Finished Program Cycle")

    def _validate_pp_name(self, name: str, program: Program) -> str:
        if self.payment_plan.status != PaymentPlan.Status.TP_OPEN:
            raise ValidationError("Name can be changed only within Open status")
        name = name.strip()

        if (
            PaymentPlan.objects.filter(name=name, program_cycle__program=program, is_removed=False)
            .exclude(id=self.payment_plan.pk)
            .exists()
        ):
            raise ValidationError(f"Name '{name}' and program '{program.name}' already exists.")
        return name

    def delete(self) -> PaymentPlan:
        if self.payment_plan.status not in [
            PaymentPlan.Status.OPEN,
            PaymentPlan.Status.TP_OPEN,
        ]:
            raise ValidationError("Deletion is only allowed when the status is 'Open'")

        if self.payment_plan.plan_type != PaymentPlan.PlanType.REGULAR:
            return self._delete_child_plan()

        if self.payment_plan.status == PaymentPlan.Status.OPEN:
            if self.payment_plan.program_cycle.payment_plans.count() == 1:
                # if it's the last Payment Plan in this Cycle need to update Cycle status
                # move from Active to Draft Cycle need to delete all Payment Plans
                self.payment_plan.program_cycle.set_draft()

            # with new proces just update status and not remove Payments and PaymentPlan
            flow = PaymentPlanFlow(self.payment_plan)
            flow.status_draft()

        if self.payment_plan.status == PaymentPlan.Status.TP_OPEN:
            self.payment_plan.payment_items.all().delete()
            self.payment_plan.delete()

        self.payment_plan.save()

        return self.payment_plan

    def _delete_child_plan(self) -> PaymentPlan:
        """Soft-delete the most recent child plan (Top-Up / Follow-Up / Amendment) together with its payments."""
        payment_plan = self.payment_plan
        if payment_plan.has_newer_sibling_plan:
            raise ValidationError(
                f"Only the most recent {payment_plan.get_plan_type_display()} of this Payment Plan can be deleted"
            )

        with transaction.atomic():
            # Take the same source-plan lock as prepare_child_payment_plan_async_task_action,
            # so the delete cannot interleave with the async payment copy onto this plan.
            PaymentPlan.objects.select_for_update().get(pk=payment_plan.source_payment_plan_id)
            payment_plan.payment_items.all().delete()
            payment_plan.delete()
        return payment_plan

    def export_xlsx(self, user_id: str) -> PaymentPlan:
        flow = PaymentPlanFlow(self.payment_plan)
        flow.background_action_status_xlsx_exporting()
        self.payment_plan.save(update_fields=["background_action_status"])

        create_payment_plan_payment_list_xlsx_async_task(payment_plan=self.payment_plan, user_id=str(user_id))
        self.payment_plan.refresh_from_db(fields=["background_action_status", "export_file_entitlement"])
        return self.payment_plan

    def _create_child_payment_plan(
        self,
        user: Union["User", "AbstractBaseUser", "AnonymousUser"],
        dispersion_start_date: dt.date,
        dispersion_end_date: dt.date,
        plan_type: str,
        name_suffix: str,
    ) -> PaymentPlan:
        """Create a child Payment Plan (follow-up / top-up / top-up amendment) of the current plan.

        Shared core for all three flows: the child inherits the source plan's group,
        purposes, currency, dates, delivery mechanism and FSP, and is created OPEN.
        """
        source_pp = self.payment_plan
        child_pp = PaymentPlan.objects.create(
            name=source_pp.name + name_suffix,  # type: ignore[operator]
            status=PaymentPlan.Status.OPEN,
            build_status=PaymentPlan.BuildStatus.BUILD_STATUS_OK,
            built_at=timezone.now(),
            status_date=timezone.now(),
            plan_type=plan_type,
            source_payment_plan=source_pp,
            business_area=source_pp.business_area,
            created_by=user,
            program_cycle=source_pp.program_cycle,
            currency=source_pp.currency,
            dispersion_start_date=dispersion_start_date,
            dispersion_end_date=dispersion_end_date,
            start_date=source_pp.start_date,
            end_date=source_pp.end_date,
            use_payment_gateway=source_pp.use_payment_gateway,
            delivery_mechanism=source_pp.delivery_mechanism,
            financial_service_provider=source_pp.financial_service_provider,
            payment_plan_group=source_pp.payment_plan_group,
        )
        self.copy_target_criteria(source_pp, child_pp)
        child_pp.payment_plan_purposes.set(source_pp.payment_plan_purposes.all())
        return child_pp

    def _copy_payments(
        self,
        source_payments: "QuerySet[Payment]",
        *,
        copy_entitlement: bool,
        is_follow_up: bool,
        amounts: dict[str, Decimal] | None = None,
    ) -> None:
        """Copy the given source payments into this child plan.

        Shared core for all three flows. FollowUp copies the entitlement of each source payment;
        TopUp is handed ``amounts`` (source payment unicef_id -> amount) chosen by the operator at
        creation time; TopUp amendment leaves the entitlement empty (``None``) for the operator to
        set later with the standard entitlement tools.
        """
        if self.payment_plan.payment_items.exists():
            # Re-entry guard: the async copy job can be redelivered after a successful
            # commit (acks_late). If payments already exist, the copy ran — skip it
            # instead of hitting the payment_plan_and_household unique constraint.
            return

        self.payment_plan.exchange_rate = self.payment_plan.get_exchange_rate()
        self.payment_plan.save(update_fields=["exchange_rate", "updated_at"])

        if not (split := self.payment_plan.splits.first()):
            split = PaymentPlanSplit.objects.create(payment_plan=self.payment_plan)

        exchange_rate = Decimal(self.payment_plan.exchange_rate or 0)
        # Without a rate on the plan, get_quantity_in_usd builds its own ExchangeRates — a full
        # rates fetch and parse — on every single call, so hand it one built up front.
        exchange_rates_client = ExchangeRates() if amounts and not exchange_rate else None

        def entitlement_of(payment: Payment) -> tuple[Decimal | None, Decimal | None]:
            if amounts is not None:
                quantity = amounts[cast("str", payment.unicef_id)]
                return quantity, get_quantity_in_usd(
                    amount=quantity,
                    currency=self.payment_plan.currency,
                    exchange_rate=exchange_rate,
                    currency_exchange_date=self.payment_plan.currency_exchange_date,
                    exchange_rates_client=exchange_rates_client,
                )
            if copy_entitlement:
                return payment.entitlement_quantity, payment.entitlement_quantity_usd
            return None, None

        copied_payments = []
        for payment in source_payments:
            entitlement_quantity, entitlement_quantity_usd = entitlement_of(payment)
            copied_payments.append(
                Payment(
                    parent=self.payment_plan,
                    parent_split=split,
                    source_payment=payment,
                    program_id=self.payment_plan.program_cycle.program_id,
                    is_follow_up=is_follow_up,
                    business_area_id=payment.business_area_id,
                    status=Payment.STATUS_PENDING,
                    status_date=timezone.now(),
                    household_id=payment.household_id,
                    head_of_household_id=payment.head_of_household_id,
                    collector_id=payment.collector_id,
                    collector_type=payment.collector_type,
                    currency_id=payment.currency_id,
                    entitlement_quantity=entitlement_quantity,
                    entitlement_quantity_usd=entitlement_quantity_usd,
                    entitlement_date=timezone.now() if amounts is not None else None,
                    financial_service_provider=self.payment_plan.financial_service_provider,
                    delivery_type=self.payment_plan.delivery_mechanism,
                )
            )
        Payment.objects.bulk_create(copied_payments)
        create_payment_plan_snapshot_data(self.payment_plan)
        PaymentPlanService.generate_signature(self.payment_plan)

    def create_follow_up_payments(self) -> None:
        self._copy_payments(
            self.payment_plan.source_payment_plan.unsuccessful_payments_for_follow_up(),
            copy_entitlement=True,
            is_follow_up=True,
        )

    def create_funded_child_payments(
        self,
        amounts: dict[str, Decimal] | None = None,
        fixed_amount: Decimal | None = None,
    ) -> None:
        """Copy the funded slice of the source plan's eligible payments into this child plan.

        Shared by Top-Up and Top-Up Amendment: both are funded at creation the same way, and the
        source plan's type decides which pool they draw from.

        With ``fixed_amount`` every eligible beneficiary is copied and gets that amount. With
        ``amounts`` (from the uploaded template) only the beneficiaries listed there are copied —
        rows the operator left empty or at zero were dropped while parsing, and stay eligible for a
        later child plan.
        """
        eligible = self.payment_plan.source_payment_plan.eligible_payments_for_child_plan()
        if amounts is not None:
            eligible = eligible.filter(unicef_id__in=amounts.keys())
            # The pool is recomputed here, so a sibling plan created since the request may have
            # claimed some beneficiaries. Legitimate, but it must not shrink the plan silently.
            if missing := set(amounts) - set(eligible.values_list("unicef_id", flat=True)):
                logger.warning(
                    "Payment plan %s: %d payment(s) from the amount file are no longer eligible "
                    "and will not be copied: %s",
                    self.payment_plan.unicef_id,
                    len(missing),
                    sorted(missing),
                )
        elif fixed_amount is not None:
            amounts = {payment.unicef_id: fixed_amount for payment in eligible}
        self._copy_payments(eligible, copy_entitlement=False, is_follow_up=False, amounts=amounts)

    def create_child_plan_payments(
        self,
        amounts: dict[str, Decimal] | None = None,
        fixed_amount: Decimal | None = None,
    ) -> None:
        match self.payment_plan.plan_type:
            case PaymentPlan.PlanType.FOLLOW_UP:
                self.create_follow_up_payments()
            case PaymentPlan.PlanType.TOP_UP | PaymentPlan.PlanType.TOP_UP_AMENDMENT:
                self.create_funded_child_payments(amounts=amounts, fixed_amount=fixed_amount)
            case _:
                raise ValidationError(f"Unsupported child payment plan type: {self.payment_plan.plan_type}")

    @transaction.atomic
    def create_follow_up(
        self,
        user: Union["User", "AbstractBaseUser", "AnonymousUser"],
        dispersion_start_date: dt.date,
        dispersion_end_date: dt.date,
        follow_up_instruction: "FollowUpInstruction | None" = None,
    ) -> PaymentPlan:
        source_pp = self.payment_plan

        if source_pp.plan_type == PaymentPlan.PlanType.FOLLOW_UP:
            raise ValidationError("Cannot create a follow-up of a follow-up Payment Plan")

        if not source_pp.unsuccessful_payments_for_follow_up().exists():
            raise ValidationError("Cannot create a follow-up for a payment plan with no unsuccessful payments")

        follow_up_pp = self._create_child_payment_plan(
            user, dispersion_start_date, dispersion_end_date, PaymentPlan.PlanType.FOLLOW_UP, " Follow Up"
        )
        if follow_up_instruction is not None:
            follow_up_pp.follow_up_instruction = follow_up_instruction
            follow_up_pp.save(update_fields=["follow_up_instruction", "updated_at"])
        transaction.on_commit(lambda: prepare_child_payment_plan_async_task(follow_up_pp))
        return follow_up_pp

    @transaction.atomic
    def create_top_up(
        self,
        user: Union["User", "AbstractBaseUser", "AnonymousUser"],
        dispersion_start_date: dt.date,
        dispersion_end_date: dt.date,
        fixed_amount: Decimal | None = None,
        amounts: dict[str, Decimal] | None = None,
    ) -> PaymentPlan:
        """Create a Top-Up of this plan, funded either by a flat amount or per beneficiary.

        Exactly one of ``fixed_amount`` / ``amounts`` is expected; the request serializer enforces
        that. ``amounts`` already holds only the funded beneficiaries — parsing dropped the rows
        left empty or at zero.
        """
        source_pp = self.payment_plan

        if source_pp.plan_type != PaymentPlan.PlanType.REGULAR:
            raise ValidationError(
                f"Top-up Payment Plan can only be created from a Standard plan, got {source_pp.plan_type}"
            )

        if source_pp.status not in PaymentPlan.CHILD_PLAN_SOURCE_STATUSES:
            raise ValidationError(
                f"Top-up Payment Plan can only be created from an Accepted or Finished plan, got {source_pp.status}"
            )

        if not source_pp.eligible_payments_for_top_up().exists():
            raise ValidationError("Cannot create a top-up for a payment plan with no eligible payments")

        top_up_pp = self._create_child_payment_plan(
            user, dispersion_start_date, dispersion_end_date, PaymentPlan.PlanType.TOP_UP, " Top Up"
        )
        self._queue_child_payment_copy(top_up_pp, fixed_amount=fixed_amount, amounts=amounts)
        return top_up_pp

    @transaction.atomic
    def create_top_up_amendment(
        self,
        user: Union["User", "AbstractBaseUser", "AnonymousUser"],
        dispersion_start_date: dt.date,
        dispersion_end_date: dt.date,
        fixed_amount: Decimal | None = None,
        amounts: dict[str, Decimal] | None = None,
    ) -> PaymentPlan:
        """Create an Amendment of this Top-Up, funded exactly like the Top-Up itself was.

        Same dialog, same two ways to fund it; the only difference is that the source is a Top-Up
        rather than a Standard plan.
        """
        source_pp = self.payment_plan

        if source_pp.plan_type != PaymentPlan.PlanType.TOP_UP:
            raise ValidationError(f"Top-up Amendment can only be created from a Top Up plan, got {source_pp.plan_type}")

        if source_pp.status not in PaymentPlan.CHILD_PLAN_SOURCE_STATUSES:
            raise ValidationError(
                f"Top-up Amendment can only be created from an Accepted or Finished plan, got {source_pp.status}"
            )

        if not source_pp.eligible_payments_for_top_up_amendment().exists():
            raise ValidationError("Cannot create a top-up amendment for a payment plan with no eligible payments")

        amendment_pp = self._create_child_payment_plan(
            user, dispersion_start_date, dispersion_end_date, PaymentPlan.PlanType.TOP_UP_AMENDMENT, " Amendment"
        )
        self._queue_child_payment_copy(amendment_pp, fixed_amount=fixed_amount, amounts=amounts)
        return amendment_pp

    @staticmethod
    def _queue_child_payment_copy(
        child_pp: PaymentPlan,
        *,
        fixed_amount: Decimal | None,
        amounts: dict[str, Decimal] | None,
    ) -> None:
        """Hand the funding decision over to the async copy job.

        Amounts are stringified because the job config is JSON, and JSON has no decimal type —
        a float would round the money on the way through.
        """
        # Amounts ride in the job config (~40 B of jsonb per beneficiary) — no practical size limit.
        extra_config: dict[str, Any] = {}
        if amounts is not None:
            extra_config["amounts"] = {unicef_id: str(amount) for unicef_id, amount in amounts.items()}
        elif fixed_amount is not None:
            extra_config["fixed_amount"] = str(fixed_amount)
        transaction.on_commit(lambda: prepare_child_payment_plan_async_task(child_pp, extra_config=extra_config))

    def create_child_plan(
        self,
        *,
        plan_type: "PaymentPlan.PlanType",
        user: Union["User", "AbstractBaseUser", "AnonymousUser"],
        dispersion_start_date: dt.date,
        dispersion_end_date: dt.date,
        top_up_amount: "Decimal | dict[str, Decimal] | None" = None,
    ) -> PaymentPlan:
        """Create a child plan of the requested type.

        ``top_up_amount`` applies to Top-Ups and their Amendments: a ``Decimal`` funds every
        eligible beneficiary with that flat amount, a mapping of source payment unicef_id to
        amount funds exactly the beneficiaries it lists.
        """
        amounts = top_up_amount if isinstance(top_up_amount, dict) else None
        fixed_amount = top_up_amount if isinstance(top_up_amount, Decimal) else None
        match plan_type:
            case PaymentPlan.PlanType.FOLLOW_UP:
                return self.create_follow_up(user, dispersion_start_date, dispersion_end_date)
            case PaymentPlan.PlanType.TOP_UP:
                return self.create_top_up(
                    user,
                    dispersion_start_date,
                    dispersion_end_date,
                    fixed_amount=fixed_amount,
                    amounts=amounts,
                )
            case PaymentPlan.PlanType.TOP_UP_AMENDMENT:
                return self.create_top_up_amendment(
                    user,
                    dispersion_start_date,
                    dispersion_end_date,
                    fixed_amount=fixed_amount,
                    amounts=amounts,
                )
            case _:
                raise ValidationError(f"Unsupported child payment plan type: {plan_type}")

    def recalculate_signatures_in_batch(self, batch_size: int = 500) -> None:
        payment_plan = self.payment_plan
        payments_ids = list(payment_plan.eligible_payments.values_list("id", flat=True))
        for batch_start in range(0, len(payments_ids), batch_size):
            batched_ids = payments_ids[batch_start : batch_start + batch_size]
            payments = Payment.objects.filter(id__in=batched_ids).select_related(
                "household_snapshot", "currency", "delivery_type"
            )
            for payment in payments:
                payment.update_signature_hash()
            Payment.objects.bulk_update(payments, ("signature_hash",))

    def _build_payments_chunks(
        self, split_type: str, chunks_no: int | None, payments: Any, payments_count: int
    ) -> list:
        if split_type == PaymentPlanSplit.SplitType.BY_RECORDS:
            self._validate_split_by_record(chunks_no, payments_count)
            return list(chunks(payments.order_by("unicef_id"), chunks_no))  # type: ignore[arg-type]

        if split_type in [
            PaymentPlanSplit.SplitType.BY_ADMIN_AREA1,
            PaymentPlanSplit.SplitType.BY_ADMIN_AREA2,
            PaymentPlanSplit.SplitType.BY_ADMIN_AREA3,
        ]:
            area_level = split_type[-1]
            grouped_payments = list(
                payments.order_by(f"household__admin{area_level}__p_code", "unicef_id").select_related(
                    f"household__admin{area_level}"
                )
            )
            return [
                list(g) for _, g in groupby(grouped_payments, key=lambda x: getattr(x.household, f"admin{area_level}"))
            ]

        if split_type == PaymentPlanSplit.SplitType.BY_COLLECTOR:
            grouped_payments = list(payments.order_by("collector__unicef_id", "unicef_id").select_related("collector"))
            return [list(g) for _, g in groupby(grouped_payments, key=lambda x: x.collector)]

        if split_type == PaymentPlanSplit.SplitType.NO_SPLIT:
            return [list(payments)]

        return []

    def _persist_splits(self, payments_chunks: list, split_type: str, chunks_no: int | None) -> None:
        if self.payment_plan.splits.exists():
            self.payment_plan.splits.all().delete()
        if self.payment_plan.export_file_delivery:
            self.payment_plan.remove_export_file_delivery()

        payment_plan_splits_to_create = [
            PaymentPlanSplit(
                payment_plan=self.payment_plan,
                split_type=split_type,
                chunks_no=chunks_no,
                order=i,
            )
            for i in range(len(payments_chunks))
        ]
        PaymentPlanSplit.objects.bulk_create(payment_plan_splits_to_create)
        for i, chunk in enumerate(payments_chunks):
            payment_plan_splits_to_create[i].split_payment_items.set(chunk)

    def split(self, split_type: str, chunks_no: int | None = None) -> PaymentPlan:
        payments = self.payment_plan.eligible_payments.all()
        payments_count = payments.count()
        if not payments_count:
            raise ValidationError("No payments to split")

        payments_chunks = self._build_payments_chunks(split_type, chunks_no, payments, payments_count)

        payments_chunks_count = len(payments_chunks)
        if payments_chunks_count > PaymentPlanSplit.MAX_CHUNKS:
            raise ValidationError(
                f"Too many Payment Parts to split: {payments_chunks_count}, maximum is {PaymentPlanSplit.MAX_CHUNKS}"
            )

        with transaction.atomic():
            self._persist_splits(payments_chunks, split_type, chunks_no)

        return self.payment_plan

    def _validate_split_by_record(self, chunks_no: int | None, payments_count: int) -> None:
        if not chunks_no:
            raise ValidationError("Payments Number is required for split by records")

        if chunks_no > payments_count or chunks_no < PaymentPlanSplit.MIN_NO_OF_PAYMENTS_IN_CHUNK:
            raise ValidationError(
                f"Payment Parts number should be between {PaymentPlanSplit.MIN_NO_OF_PAYMENTS_IN_CHUNK} "
                f"and total number of payments"
            )

    def full_rebuild(self) -> None:
        payment_plan: PaymentPlan = self.payment_plan
        # remove all payment and recreate
        payment_plan.payment_items(manager="all_objects").all().delete()

        self.create_payments(payment_plan)

        payment_plan.update_population_count_fields()

    @staticmethod
    def rebuild_payment_plan_population(
        rebuild_list: bool,
        should_update_money_stats: bool,
        vulnerability_filter: bool,
        payment_plan: PaymentPlan,
        user_id: str | None = None,
    ) -> None:
        from hope.apps.payment.celery_tasks import payment_plan_apply_steficon_hh_selection_async_task

        rebuild_full_list = payment_plan.status in PaymentPlan.PRE_PAYMENT_PLAN_STATUSES and rebuild_list

        flow = PaymentPlanFlow(payment_plan)
        flow.build_status_pending()
        payment_plan.save(update_fields=("build_status", "built_at", "updated_at"))

        if rebuild_full_list:
            if vulnerability_filter and payment_plan.steficon_rule_targeting:
                # in case of full rebuild and vulnerability filter, need to run steficon after rebuild
                payment_plan_full_rebuild_async_task(payment_plan)
                payment_plan_apply_steficon_hh_selection_async_task(
                    payment_plan, str(payment_plan.steficon_rule_targeting.rule_id), user_id
                )
            elif should_update_money_stats:
                payment_plan_full_rebuild_async_task(payment_plan)
                payment_plan_rebuild_stats_async_task(payment_plan)
            else:
                payment_plan_full_rebuild_async_task(payment_plan)
            return

        if should_update_money_stats:
            payment_plan_rebuild_stats_async_task(payment_plan)

        if vulnerability_filter:
            params = {}
            if payment_plan.vulnerability_score_max is not None:
                params["vulnerability_score__lte"] = payment_plan.vulnerability_score_max
            if payment_plan.vulnerability_score_min is not None:
                params["vulnerability_score__gte"] = payment_plan.vulnerability_score_min
            payment_plan.payment_items(manager="all_objects").filter(**params).update(is_removed=False)
            payment_plan.payment_items(manager="all_objects").exclude(**params).update(is_removed=True)
            payment_plan_rebuild_stats_async_task(payment_plan)

    @staticmethod
    def copy_target_criteria(source_pp: PaymentPlan, target_pp: PaymentPlan) -> None:
        for rule in source_pp.get_rules():
            rule_copy = TargetingCriteriaRule(
                payment_plan=target_pp,
                household_ids=rule.household_ids,
                individual_ids=rule.individual_ids,
            )
            rule_copy.save()
            for hh_filter in rule.filters.all():
                hh_filter.pk = None
                hh_filter.targeting_criteria_rule = rule_copy
                hh_filter.save()
            for ind_filter_block in rule.individuals_filters_blocks.all():
                ind_filter_block_copy = TargetingIndividualRuleFilterBlock(
                    targeting_criteria_rule=rule_copy,
                    target_only_hoh=ind_filter_block.target_only_hoh,
                )
                ind_filter_block_copy.save()
                for ind_filter in ind_filter_block.individual_block_filters.all():
                    ind_filter.pk = None
                    ind_filter.individuals_filters_block = ind_filter_block_copy
                    ind_filter.save()

    def ready_for_closure(self, user: "User", *, notify: bool = True) -> PaymentPlan:
        with transaction.atomic():
            payment_plan = PaymentPlan.objects.select_for_update().get(pk=self.payment_plan.pk)
            if payment_plan.status != PaymentPlan.Status.FINISHED:
                raise ValidationError(
                    f"Mark as Ready for Closure is possible only within Status {PaymentPlan.Status.FINISHED}"
                )
            flow = PaymentPlanFlow(payment_plan)
            flow.status_ready_for_closure()
            payment_plan.save(update_fields=("status", "status_date", "updated_at"))
            payment_plan.refresh_from_db(fields=["status", "status_date", "updated_at"])
            if notify:
                send_payment_notification_emails_async_task(
                    payment_plan,
                    PaymentPlan.Action.MARK_READY_FOR_CLOSURE.value,
                    str(user.pk),
                    timezone.now().isoformat(),
                )

        self.payment_plan = payment_plan
        return self.payment_plan

    def send_back_to_finished(self, user: "User") -> PaymentPlan:
        with transaction.atomic():
            payment_plan = PaymentPlan.objects.select_for_update().get(pk=self.payment_plan.pk)
            if payment_plan.status != PaymentPlan.Status.READY_FOR_CLOSURE:
                raise ValidationError(
                    f"Send Back is possible only within Status {PaymentPlan.Status.READY_FOR_CLOSURE}"
                )
            flow = PaymentPlanFlow(payment_plan)
            flow.status_finished()
            payment_plan.save(update_fields=("status", "status_date", "updated_at"))
            payment_plan.refresh_from_db(fields=["status", "status_date", "updated_at"])
            send_payment_notification_emails_async_task(
                payment_plan,
                PaymentPlan.Action.SEND_BACK_TO_FINISHED.value,
                str(user.pk),
                timezone.now().isoformat(),
            )

        self.payment_plan = payment_plan
        return self.payment_plan

    def close(
        self,
        closure_comment: str | None = None,
        user_id: str | None = None,
        actor_snapshot: ActorSnapshot | None = None,
    ) -> PaymentPlan:
        if actor_snapshot is None:
            actor_snapshot = build_actor_snapshot(User.objects.filter(pk=user_id).first())
        with transaction.atomic():
            payment_plan = PaymentPlan.objects.select_for_update().get(pk=self.payment_plan.pk)
            notify_vision_closed = payment_plan.sent_to_vision
            if payment_plan.status != PaymentPlan.Status.READY_FOR_CLOSURE:
                raise ValidationError(
                    f"Close Payment Plan is possible only within Status {PaymentPlan.Status.READY_FOR_CLOSURE}"
                )
            has_verification = payment_plan.payment_verification_plans.filter(responded_count__gt=0).exists()
            if not has_verification and not closure_comment:
                raise ValidationError("Closure comment is required when no payment verification was carried out.")
            flow = PaymentPlanFlow(payment_plan)
            flow.status_close()
            payment_plan.closure_comment = closure_comment
            payment_plan.closed_by_id = user_id
            actor_snapshot.apply_to(payment_plan, "closed_by")
            update_fields = [
                "status",
                "status_date",
                "closure_comment",
                "closed_by_id",
                *actor_snapshot.as_model_fields("closed_by"),
                "updated_at",
            ]
            payment_plan.save(update_fields=update_fields)
            payment_plan.refresh_from_db(fields=update_fields)
            if notify_vision_closed:
                from hope.contrib.vision.tasks import notify_payment_plan_closure_to_vision_async_task

                transaction.on_commit(
                    lambda: notify_payment_plan_closure_to_vision_async_task(
                        payment_plan, user_id or str(payment_plan.created_by_id)
                    ),
                    robust=True,
                )

        self.payment_plan = payment_plan
        return self.payment_plan

    def abort(self, abort_comment: str | None, user_id: str | None = None) -> PaymentPlan:
        allowed_statuses = [
            PaymentPlan.Status.LOCKED,
            PaymentPlan.Status.LOCKED_FSP,
            PaymentPlan.Status.IN_APPROVAL,
            PaymentPlan.Status.IN_AUTHORIZATION,
            PaymentPlan.Status.IN_REVIEW,
        ]

        if self.payment_plan.status not in allowed_statuses:
            raise ValidationError(f"Abort Payment Plan is not possible within Status {self.payment_plan.status}")
        notify_vision_aborted = self.payment_plan.sent_to_vision
        if notify_vision_aborted or self.payment_plan.vision_status != VisionStatus.NOT_SENT.value:
            from hope.contrib.vision.services import VisionService

            VisionService.invalidate_attempt(self.payment_plan)
        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_abort()
        self.payment_plan.abort_comment = abort_comment or ""
        self.payment_plan.save(update_fields=("status", "status_date", "updated_at", "abort_comment", "internal_data"))
        self.payment_plan.refresh_from_db(
            fields=["status", "status_date", "updated_at", "abort_comment", "internal_data"]
        )
        if notify_vision_aborted:
            from hope.contrib.vision.tasks import notify_payment_plan_status_to_vision_async_task

            notification_owner_id = user_id or str(self.payment_plan.created_by_id)
            payment_plan = self.payment_plan
            transaction.on_commit(
                lambda: notify_payment_plan_status_to_vision_async_task(
                    payment_plan,
                    notification_owner_id,
                    "ABORTED",
                ),
                robust=True,
            )
        return self.payment_plan

    def reactivate_abort(self, user_id: str | None = None) -> PaymentPlan:
        if self.payment_plan.status != PaymentPlan.Status.ABORTED:
            raise ValidationError(
                f"Reactivate Aborted Payment Plan is possible only within Status {PaymentPlan.Status.ABORTED}"
            )
        # Child plans take their collectors and entitlements from the source plan, so only regular plans are refreshed.
        if self.payment_plan.plan_type == PaymentPlan.PlanType.REGULAR:
            return self._queue_reactivate_rebuild(user_id)

        flow = PaymentPlanFlow(self.payment_plan)
        flow.status_reactivate_abort()
        self.payment_plan.save(update_fields=("status", "status_date", "updated_at"))
        self.payment_plan.refresh_from_db(fields=["status", "status_date", "updated_at"])
        # An aborted plan was locked, so its payments still carry the lock's conflict flags.
        self.clear_lock_conflicts()
        self.payment_plan.update_population_count_fields()
        self.payment_plan.update_money_fields()
        return self.payment_plan

    def _queue_reactivate_rebuild(self, user_id: str | None) -> PaymentPlan:
        """Queue the payees refresh; the plan stays ABORTED until the task has rebuilt it."""
        background_action_status = self.payment_plan.background_action_status
        if (
            background_action_status is not None
            and background_action_status not in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES
        ):
            raise ValidationError("Another background action is already in progress.")
        flow = PaymentPlanFlow(self.payment_plan)
        flow.background_action_status_rebuilding()
        flow.build_status_pending()
        self.payment_plan.save(update_fields=("background_action_status", "build_status", "built_at", "updated_at"))
        transaction.on_commit(lambda: payment_plan_refresh_payees_async_task(self.payment_plan, user_id))
        return self.payment_plan

    def refresh_payees(self) -> None:
        """Bring the payments of a reactivated plan up to date without changing the targeted population.

        Collectors, wallet validity and household snapshots are resolved again from the current household data.
        Entitlements and conflicts are cleared because the plan goes through locking and entitlement setup again.
        """
        payment_plan = self.payment_plan
        payments = list(payment_plan.payment_items(manager="all_objects").all())
        payments_by_household_id = {payment.household_id: payment for payment in payments}
        household_rows, collectors_by_id, wallet_validity_by_collector_id = self._resolve_collectors(
            payment_plan, Household.objects.filter(id__in=payments_by_household_id.keys())
        )
        now = timezone.now()
        for payment in payments:
            payment.conflicted = False
            payment.entitlement_quantity = None
            payment.entitlement_quantity_usd = None
            payment.entitlement_date = None
        for household in household_rows:
            payment = payments_by_household_id[household["pk"]]
            collector, collector_type = self._get_collector(household, collectors_by_id)
            has_valid_wallet = wallet_validity_by_collector_id[collector.id]
            payment.collector = collector
            payment.collector_type = collector_type
            payment.head_of_household_id = household["head_of_household"]
            payment.has_valid_wallet = has_valid_wallet
            payment.status = (
                Payment.STATUS_PENDING if has_valid_wallet and not payment.excluded else Payment.STATUS_NOT_ELIGIBLE
            )
            payment.status_date = now
        Payment.all_objects.bulk_update(
            payments,
            [
                "conflicted",
                "entitlement_quantity",
                "entitlement_quantity_usd",
                "entitlement_date",
                "collector",
                "collector_type",
                "head_of_household",
                "has_valid_wallet",
                "status",
                "status_date",
            ],
            batch_size=500,
        )
        PaymentHouseholdSnapshot.objects.filter(payment__parent=payment_plan).delete()
        create_payment_plan_snapshot_data(payment_plan)
        payment_plan.update_money_fields()

    @classmethod
    def send_reconciliation_overdue_emails(cls) -> None:
        today = dt.date.today()

        overdue_payment_plans = (
            PaymentPlan.objects.annotate(
                due_date=ExpressionWrapper(
                    F("dispersion_start_date")
                    + F("program_cycle__program__reconciliation_window_in_days") * dt.timedelta(days=1),
                    output_field=DateField(),
                )
            )
            .filter(
                status=PaymentPlan.Status.ACCEPTED,
                due_date=today,
                program_cycle__program__send_reconciliation_window_expiry_notifications=True,
                program_cycle__program__reconciliation_window_in_days__gte=1,
            )
            .distinct()
        )

        for pp in overdue_payment_plans:
            if pp.has_payments_reconciliation_overdue:
                send_payment_plan_reconciliation_overdue_email_async_task(pp)

    def send_reconciliation_overdue_email_for_pp(self) -> None:
        users = users_with_permissions(
            self.payment_plan.business_area,
            [Permissions.RECEIVE_PP_OVERDUE_EMAIL],
            [self.payment_plan.program],
        )

        if users:
            text_template = "payment/pp_reconciliation_overdue_email.txt"
            html_template = "payment/pp_reconciliation_overdue_email.html"

            payment_plan_id = str(self.payment_plan.id)
            program_code = self.payment_plan.program.code
            payment_plan_link = get_link(
                f"/{self.payment_plan.business_area.slug}/programs/{program_code}/payment-module/payment-plans/{payment_plan_id}"
            )

        for user in users:
            context = {
                "first_name": getattr(user, "first_name", "") or getattr(user, "username", ""),
                "last_name": getattr(user, "last_name", ""),
                "email": getattr(user, "email", ""),
                "message": f"Please be informed that Payment Plan: {self.payment_plan.unicef_id} has exceeded its"
                f" reconciliation window of {self.payment_plan.program.reconciliation_window_in_days} days."
                f" Please take the necessary steps to complete the reconciliation process timely.",
                "title": f"Payment Plan {self.payment_plan.unicef_id} Reconciliation Overdue",
                "link": payment_plan_link,
            }

            user.email_user(
                subject=context["title"],
                html_body=render_to_string(html_template, context=context),
                text_body=render_to_string(text_template, context=context),
            )

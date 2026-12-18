from __future__ import annotations

from typing import IO, TYPE_CHECKING, Any, cast

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from hope.apps.account.actor_snapshot import ActorSnapshot, build_actor_snapshot
from hope.apps.activity_log.utils import copy_model_object
from hope.apps.payment.celery_tasks import (
    create_follow_up_instruction_delivery_xlsx_async_task,
    import_follow_up_instruction_reconciliation_from_xlsx_async_task,
    send_follow_up_instruction_notification_emails_async_task,
)
from hope.apps.payment.flows import FollowUpInstructionFlow
from hope.apps.payment.services.payment_list_services import (
    ACTION_TO_APPROVAL_TYPE,
    STAGE_REACHED_NOTIFICATION,
    PaymentListService,
    clear_sent_for_closure,
    record_sent_for_closure,
    record_stage_reached,
    required_number_for,
    validate_approval_count,
)
from hope.apps.payment.utils import (
    apply_new_owner_un_rate,
    inactive_currency_reason,
    log_payment_list_approval,
    update_owner_rate_for_authorization,
)
from hope.models import (
    Approval,
    ApprovalProcess,
    FollowUpInstruction,
    Payment,
    PaymentList,
    PaymentPlan,
    log_create,
)

if TYPE_CHECKING:
    import datetime as dt

    from hope.models import Program, User


ACTION_TO_STATUSES = {
    PaymentList.Action.APPROVE.value: (FollowUpInstruction.Status.IN_APPROVAL,),
    PaymentList.Action.AUTHORIZE.value: (FollowUpInstruction.Status.IN_AUTHORIZATION,),
    PaymentList.Action.REVIEW.value: (FollowUpInstruction.Status.IN_REVIEW,),
    PaymentList.Action.REJECT.value: (
        FollowUpInstruction.Status.IN_APPROVAL,
        FollowUpInstruction.Status.IN_AUTHORIZATION,
        FollowUpInstruction.Status.IN_REVIEW,
    ),
}


class FollowUpInstructionService:
    def __init__(self, program: "Program | None" = None, instruction: FollowUpInstruction | None = None):
        self.instruction = instruction
        self.program = program or (instruction.program if instruction else None)
        self.authorization_rate_update: dict[str, str | None] | None = None
        self.authorization_rate_lookup_failed = False
        if self.program is None:
            raise ValueError("Program or instruction is required.")

    def _get_source_payment_plans(self, payment_plan_ids: list[str]) -> list[PaymentPlan]:
        payment_plans = list(PaymentPlan.objects.filter(id__in=payment_plan_ids, cycle__program=self.program))
        if len(payment_plans) != len(payment_plan_ids):
            raise ValidationError("One or more Payment Plans do not exist in the selected program.")
        if any(payment_plan.status not in PaymentPlan.CHILD_GROUP_SOURCE_STATUSES for payment_plan in payment_plans):
            raise ValidationError("Follow-Up Instructions can only be created from Accepted or Finished Payment Plans.")
        return payment_plans

    def _get_applicable_source_payment_lists(self, payment_plan_ids: list[str]) -> list[PaymentList]:
        self._get_source_payment_plans(payment_plan_ids)
        follow_up_children = PaymentList.objects.filter(
            source_payment_list_id=OuterRef("pk"),
            plan_type=PaymentList.PlanType.FOLLOW_UP,
        )
        source_plans = (
            PaymentList.objects.filter(
                payment_plan_id__in=payment_plan_ids,
                program_cycle__program=self.program,
                plan_type=PaymentList.PlanType.REGULAR,
            )
            .annotate(has_follow_up_child=Exists(follow_up_children))
            .exclude(follow_up_instruction__isnull=False)
            .filter(has_follow_up_child=False)
            .select_related(
                "business_area",
                "delivery_mechanism",
                "payment_plan__currency",
                "payment_plan__financial_service_provider",
                "program_cycle",
            )
            .prefetch_related("payment_plan_purposes")
            .order_by("created_at")
        )
        applicable = cast(
            "list[PaymentList]",
            [
                payment_list
                for payment_list in source_plans
                if payment_list.unsuccessful_payments_for_follow_up().exists()
            ],
        )
        if not applicable:
            raise ValidationError("No applicable Payment Lists were found for the selected Payment Plans.")
        self._validate_shared_configuration(applicable)
        return applicable

    @staticmethod
    def _validate_shared_configuration(source_plans: list[PaymentList]) -> None:
        fsp_ids = {payment_list.payment_plan.financial_service_provider_id for payment_list in source_plans}
        delivery_mechanism_ids = {payment_list.delivery_mechanism_id for payment_list in source_plans}
        currency_ids = {payment_list.payment_plan.currency_id for payment_list in source_plans}
        use_payment_gateway_values = {payment_list.payment_plan.use_payment_gateway for payment_list in source_plans}
        if None in fsp_ids or len(fsp_ids) != 1:
            raise ValidationError("Applicable Payment Lists must share the same Financial Service Provider.")
        if len(use_payment_gateway_values) != 1:
            raise ValidationError("Applicable Payment Lists must share the same Use Payment Gateway setting.")
        if None in delivery_mechanism_ids or len(delivery_mechanism_ids) != 1:
            raise ValidationError("Applicable Payment Lists must share the same Delivery Mechanism.")
        if None in currency_ids or len(currency_ids) != 1:
            # Variants of one redenominated currency share `code`; str() carries `vision_code` to tell them apart.
            found = sorted(
                {str(payment_list.currency) if payment_list.currency else "none" for payment_list in source_plans}
            )
            raise ValidationError(f"Applicable Payment Lists must share the same Currency. Found: {', '.join(found)}.")

    @transaction.atomic
    def create(
        self,
        user: "User",
        payment_plan_ids: list[str],
        dispersion_start_date: dt.date,
        dispersion_end_date: dt.date,
    ) -> FollowUpInstruction:
        source_plans = self._get_applicable_source_payment_lists(payment_plan_ids)
        source_payment_plan = source_plans[0].payment_plan
        instruction = FollowUpInstruction.objects.create(
            business_area=self.program.business_area,
            program=self.program,
            created_by=user,
            financial_service_provider=source_payment_plan.financial_service_provider,
            currency=source_payment_plan.currency,
            use_payment_gateway=source_payment_plan.use_payment_gateway,
            dispersion_start_date=dispersion_start_date,
            dispersion_end_date=dispersion_end_date,
        )
        apply_new_owner_un_rate(instruction, timezone.now().date())
        for source_plan in source_plans:
            follow_up_payment_list = PaymentListService(source_plan).create_follow_up(
                user=user,
                follow_up_instruction=instruction,
            )
            log_create(
                mapping=PaymentList.ACTIVITY_LOG_MAPPING,
                business_area_field="business_area",
                user=user,
                programs=follow_up_payment_list.program.pk,
                old_object=None,
                new_object=follow_up_payment_list,
            )
        return instruction

    def _get_child_payment_lists(self) -> list[PaymentList]:
        instruction = self._require_instruction()
        return list(instruction.payment_lists.select_related("program_cycle__program").order_by("created_at"))

    def _require_instruction(self) -> FollowUpInstruction:
        if self.instruction is None:
            raise ValueError("Instruction is required.")
        return self.instruction

    def _locked_for_update(self) -> FollowUpInstruction:
        instruction = FollowUpInstruction.objects.select_for_update().get(pk=self._require_instruction().pk)
        self.instruction = instruction
        return instruction

    def _validate_child_payment_lists_statuses(self, allowed_statuses: set[str], action_label: str) -> None:
        child_payment_lists = self._get_child_payment_lists()
        if not child_payment_lists:
            raise ValidationError("This Follow Up Instruction has no child Payment Lists.")
        if any(payment_list.status not in allowed_statuses for payment_list in child_payment_lists):
            raise ValidationError(
                f"{action_label} is not available for child Payment Lists outside statuses: "
                f"{', '.join(sorted(allowed_statuses))}."
            )

    def _validate_instruction_has_eligible_payments(self) -> None:
        instruction = self._require_instruction()
        if not Payment.objects.filter(parent__follow_up_instruction=instruction).eligible().exists():
            raise ValidationError("Export failed: The Payment List is empty.")

    def _validate_delivery_template_exists(self) -> None:
        from hope.models import FinancialServiceProviderXlsxTemplate

        child_payment_lists = self._get_child_payment_lists()
        first_payment_list = child_payment_lists[0]
        fsp = first_payment_list.financial_service_provider
        delivery_mechanism = first_payment_list.delivery_mechanism
        if fsp is None or delivery_mechanism is None:
            raise ValidationError(
                "Instruction delivery export requires child Payment Lists with a Financial Service Provider "
                "and Delivery Mechanism."
            )
        template = fsp.get_xlsx_template(delivery_mechanism)
        if template is None or not FinancialServiceProviderXlsxTemplate.objects.filter(pk=template.pk).exists():
            raise ValidationError(
                "Instruction delivery export requires an FSP XLSX Template for the shared Financial Service Provider "
                "and Delivery Mechanism."
            )

    def _validate_currency_is_active(self) -> None:
        # Child plans share one currency (_validate_shared_configuration), so the first one speaks for all.
        if reason := inactive_currency_reason(self._get_child_payment_lists()[0]):
            raise ValidationError(reason)

    def _validate_no_background_action_in_progress(self) -> None:
        instruction = self._require_instruction()
        if instruction.background_action_status not in (
            None,
            *FollowUpInstruction.BACKGROUND_ACTION_ERROR_STATES,
        ):
            raise ValidationError("Another background action is already in progress.")

    @staticmethod
    def _log_payment_list_change(
        payment_list: PaymentList,
        user: "User",
        old_payment_list: PaymentList,
    ) -> None:
        log_create(
            mapping=PaymentList.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=user,
            programs=payment_list.program.pk,
            old_object=old_payment_list,
            new_object=payment_list,
        )

    @transaction.atomic
    def execute_payment_list_action(
        self,
        action: str,
        user: "User",
        extra_input_data: dict[str, Any] | None = None,
    ) -> FollowUpInstruction:
        instruction = self._require_instruction()
        for payment_list in self._get_child_payment_lists():
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            input_data = {"action": action, **(extra_input_data or {})}
            updated_payment_list = PaymentListService(payment_list).execute_update_status_action(
                input_data=input_data,
                user=user,
                as_manager=True,
            )
            self._log_payment_list_change(updated_payment_list, user, old_payment_list)
        return instruction

    def send_for_approval(self, user: "User") -> FollowUpInstruction:
        """Send every child plan for approval; one approval process, on the instruction, sized by its total."""
        # The AD lookup runs before the transaction takes the row lock, so a slow lookup never blocks other actions.
        return self._send_for_approval(user, build_actor_snapshot(user))

    @transaction.atomic
    def _send_for_approval(self, user: "User", actor_snapshot: ActorSnapshot) -> FollowUpInstruction:
        instruction = self._locked_for_update()
        self._validate_child_payment_lists_statuses({PaymentList.Status.LOCKED_FSP}, "Send for Approval")
        if instruction.background_action_status == FollowUpInstruction.BackgroundActionStatus.RECALCULATING_ERROR:
            raise ValidationError(
                "USD recalculation failed for this instruction. Retry it before sending for approval."
            )
        self._validate_no_background_action_in_progress()
        for payment_list in self._get_child_payment_lists():
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            PaymentListService(payment_list).transition_send_for_approval()
            self._log_payment_list_change(payment_list, user, old_payment_list)
        ApprovalProcess.objects.create(
            follow_up_instruction=instruction,
            sent_for_approval_by=user,
            sent_for_approval_date=timezone.now(),
            approval_number_required=instruction.approval_number_required,
            authorization_number_required=instruction.authorization_number_required,
            finance_release_number_required=instruction.finance_release_number_required,
            **actor_snapshot.as_model_fields("sent_for_approval_by"),
        )
        send_follow_up_instruction_notification_emails_async_task(
            instruction, PaymentList.Action.SEND_FOR_APPROVAL.value, str(user.pk), timezone.now().isoformat()
        )
        return instruction

    def acceptance_process(self, action: str, user: "User", comment: str | None = None) -> FollowUpInstruction:
        """Record one approve / authorize / release / reject on the instruction.

        When the required count is reached every child plan moves to the next stage together.
        """
        # The AD lookup runs before the transaction takes the row lock, so a slow lookup never blocks other actions.
        return self._acceptance_process(action, user, comment, build_actor_snapshot(user))

    @transaction.atomic
    def _acceptance_process(
        self, action: str, user: "User", comment: str | None, actor_snapshot: ActorSnapshot
    ) -> FollowUpInstruction:
        self.authorization_rate_update = None
        self.authorization_rate_lookup_failed = False
        approval_type = ACTION_TO_APPROVAL_TYPE[action]
        instruction = self._locked_for_update()
        instruction_status = instruction.status
        if instruction_status not in ACTION_TO_STATUSES[action]:
            raise ValidationError(
                f"Not possible to create {action} for Follow Up Instruction within status {instruction_status}"
            )
        approval_process = instruction.approval_process.first()
        if approval_process is None:
            raise ValidationError(f"Approval Process object not found for Follow Up Instruction {instruction.pk}")
        required_number = required_number_for(approval_process, approval_type)
        validate_approval_count(approval_process, approval_type, required_number, instruction_status, user)

        payment_lists = self._get_child_payment_lists()
        if approval_type == Approval.AUTHORIZATION and not instruction.custom_exchange_rate:
            self.authorization_rate_update, self.authorization_rate_lookup_failed = update_owner_rate_for_authorization(
                instruction, payment_lists, user
            )

        Approval.objects.create(
            approval_process=approval_process,
            created_by=user,
            type=approval_type,
            comment=comment,
            **actor_snapshot.as_model_fields("created_by"),
        )
        log_payment_list_approval(instruction, user, approval_type, comment)

        if approval_process.approvals.filter(type=approval_type).count() >= required_number:
            record_stage_reached(approval_process, approval_type, user, actor_snapshot)
            for payment_list in payment_lists:
                old_payment_list = cast("PaymentList", copy_model_object(payment_list))
                PaymentListService(payment_list).apply_acceptance_stage(approval_type, user)
                self._log_payment_list_change(payment_list, user, old_payment_list)
            if notification_action := STAGE_REACHED_NOTIFICATION.get(approval_type):
                send_follow_up_instruction_notification_emails_async_task(
                    instruction, notification_action.value, str(user.pk), timezone.now().isoformat()
                )
        return instruction

    def ready_for_closure(self, user: "User") -> FollowUpInstruction:
        # The AD lookup runs before the transaction takes the row lock, so a slow lookup never blocks other actions.
        return self._ready_for_closure(user, build_actor_snapshot(user))

    @transaction.atomic
    def _ready_for_closure(self, user: "User", actor_snapshot: ActorSnapshot) -> FollowUpInstruction:
        instruction = self._locked_for_update()
        self._validate_child_payment_lists_statuses({PaymentList.Status.FINISHED}, "Mark as Ready for Closure")
        for payment_list in self._get_child_payment_lists():
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            updated_payment_list = PaymentListService(payment_list).ready_for_closure()
            self._log_payment_list_change(updated_payment_list, user, old_payment_list)
        record_sent_for_closure(instruction.approval_process.first(), user, actor_snapshot)
        send_follow_up_instruction_notification_emails_async_task(
            instruction,
            PaymentList.Action.MARK_READY_FOR_CLOSURE.value,
            str(user.pk),
            timezone.now().isoformat(),
        )
        return instruction

    @transaction.atomic
    def send_back_to_finished(self, user: "User") -> FollowUpInstruction:
        instruction = self._locked_for_update()
        self._validate_child_payment_lists_statuses({PaymentList.Status.READY_FOR_CLOSURE}, "Send Back")
        for payment_list in self._get_child_payment_lists():
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            updated_payment_list = PaymentListService(payment_list).send_back_to_finished()
            self._log_payment_list_change(updated_payment_list, user, old_payment_list)
        clear_sent_for_closure(instruction.approval_process.first())
        send_follow_up_instruction_notification_emails_async_task(
            instruction,
            PaymentList.Action.SEND_BACK_TO_FINISHED.value,
            str(user.pk),
            timezone.now().isoformat(),
        )
        return instruction

    def close(self, user: "User", closure_comment: str | None) -> FollowUpInstruction:
        # The AD lookup runs before the transaction takes the row lock, so a slow lookup never blocks other actions.
        return self._close(user, closure_comment, build_actor_snapshot(user))

    @transaction.atomic
    def _close(self, user: "User", closure_comment: str | None, actor_snapshot: ActorSnapshot) -> FollowUpInstruction:
        instruction = self._locked_for_update()
        self._validate_child_payment_lists_statuses({PaymentList.Status.READY_FOR_CLOSURE}, "Close instruction")
        for payment_list in self._get_child_payment_lists():
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            updated_payment_list = PaymentListService(payment_list).close(
                closure_comment=closure_comment, user_id=str(user.pk), actor_snapshot=actor_snapshot
            )
            self._log_payment_list_change(updated_payment_list, user, old_payment_list)
        instruction.closure_comment = closure_comment
        instruction.closed_by = user
        actor_snapshot.apply_to(instruction, "closed_by")
        instruction.save(
            update_fields=[
                "closure_comment",
                "closed_by",
                *actor_snapshot.as_model_fields("closed_by"),
                "updated_at",
                "version",
            ]
        )
        return instruction

    @transaction.atomic
    def abort(self, user: "User", abort_comment: str | None) -> FollowUpInstruction:
        instruction = self._locked_for_update()
        for payment_list in self._get_child_payment_lists():
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            updated_payment_list = PaymentListService(payment_list).abort(abort_comment, user_id=str(user.pk))
            self._log_payment_list_change(updated_payment_list, user, old_payment_list)
        instruction.abort_comment = abort_comment or ""
        instruction.save(update_fields=["abort_comment", "updated_at", "version"])
        return instruction

    @transaction.atomic
    def reactivate_abort(self, user: "User") -> FollowUpInstruction:
        instruction = self._require_instruction()
        for payment_list in self._get_child_payment_lists():
            old_payment_list = cast("PaymentList", copy_model_object(payment_list))
            updated_payment_list = PaymentListService(payment_list).reactivate_abort()
            self._log_payment_list_change(updated_payment_list, user, old_payment_list)
        return instruction

    @transaction.atomic
    def delivery_export_xlsx(self, user: "User") -> FollowUpInstruction:
        instruction = self._require_instruction()
        self._validate_child_payment_lists_statuses(
            {
                PaymentList.Status.ACCEPTED,
                PaymentList.Status.FINISHED,
            },
            "Instruction reconciliation export",
        )
        self._validate_no_background_action_in_progress()
        self._validate_instruction_has_eligible_payments()
        self._validate_delivery_template_exists()
        self._validate_currency_is_active()
        flow = FollowUpInstructionFlow(instruction)
        flow.background_action_status_xlsx_exporting()
        instruction.save(update_fields=["background_action_status", "updated_at", "version"])
        create_follow_up_instruction_delivery_xlsx_async_task(instruction, str(user.id))
        instruction.refresh_from_db(fields=["background_action_status", "export_file"])
        return instruction

    @transaction.atomic
    def import_delivery_xlsx(
        self,
        user: "User",
        file: IO[bytes],
    ) -> FollowUpInstruction:
        from django.contrib.admin.options import get_content_type_for_model

        from hope.models import FileTemp

        instruction = self._require_instruction()
        self._validate_child_payment_lists_statuses(
            {
                PaymentList.Status.ACCEPTED,
                PaymentList.Status.FINISHED,
            },
            "Instruction reconciliation import",
        )
        self._validate_no_background_action_in_progress()
        file.seek(0)
        file_temp = FileTemp.objects.create(
            object_id=instruction.pk,
            content_type=get_content_type_for_model(instruction),
            created_by=user,
            file=file,
        )
        flow = FollowUpInstructionFlow(instruction)
        flow.background_action_status_xlsx_importing_reconciliation()
        instruction.reconciliation_import_file = file_temp
        instruction.save(
            update_fields=["background_action_status", "reconciliation_import_file", "updated_at", "version"]
        )
        import_follow_up_instruction_reconciliation_from_xlsx_async_task(instruction, str(user.id))
        instruction.refresh_from_db(fields=["background_action_status", "reconciliation_import_file"])
        return instruction

from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from typing import TYPE_CHECKING, cast

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.backends.postgresql.psycopg_any import NumericRange
from django.db.models import Exists, OuterRef, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from flags.state import flag_state

from hope.apps.activity_log.utils import create_mapping_dict
from hope.contrib.vision.choices import VisionStatus
from hope.models.approval import COMMENT_MAX_LENGTH, Approval
from hope.models.payment import Payment
from hope.models.payment_list import PaymentList, last_approval_step
from hope.models.utils import (
    AdminUrlMixin,
    ConcurrencyModel,
    ExchangeRateOwnerMixin,
    InternalDataFieldModel,
    LongNameIndex,
    TimeStampedUUIDModel,
    UnicefIdentifiedModel,
)

if TYPE_CHECKING:
    from datetime import datetime

    from django.db.models import QuerySet

    from hope.models import AcceptanceProcessThreshold, BusinessArea, Program


class PaymentPlan(
    TimeStampedUUIDModel,
    UnicefIdentifiedModel,
    InternalDataFieldModel,
    ConcurrencyModel,
    AdminUrlMixin,
    ExchangeRateOwnerMixin,
):
    ACTIVITY_LOG_MAPPING = create_mapping_dict(
        [
            "name",
            "cycle",
            "status",
            "plan_type",
            "source_payment_plan",
            "financial_service_provider",
            "use_payment_gateway",
            "exchange_rate",
            "exchange_rate_last_changed_on",
            "custom_exchange_rate",
            "custom_exchange_rate_set_by",
            "dispersion_start_date",
            "dispersion_end_date",
            "background_action_status",
            "export_file_delivery",
            "delivery_import_file",
            "export_pdf_file_summary",
            "abort_comment",
            "closure_comment",
            "closed_by",
        ],
        {"currency.code": "currency", "currency.vision_code": "currency_vision_code"},
    )

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        LOCKED = "LOCKED", "Locked"
        IN_APPROVAL = "IN_APPROVAL", "In Approval"
        IN_AUTHORIZATION = "IN_AUTHORIZATION", "In Authorization"
        IN_REVIEW = "IN_REVIEW", "In Review"
        ACCEPTED = "ACCEPTED", "Accepted"
        ABORTED = "ABORTED", "Aborted"
        FINISHED = "FINISHED", "Finished"
        READY_FOR_CLOSURE = "READY_FOR_CLOSURE", "Ready for Closure"
        CLOSED = "CLOSED", "Closed"

    class BackgroundActionStatus(models.TextChoices):
        RECALCULATING = "RECALCULATING", "Recalculating Payment List data"
        RECALCULATING_ERROR = "RECALCULATING_ERROR", "Payment List recalculation error"
        XLSX_EXPORTING = "XLSX_EXPORTING", "Exporting XLSX file"
        XLSX_EXPORT_ERROR = "XLSX_EXPORT_ERROR", "Export XLSX file Error"
        XLSX_IMPORTING_RECONCILIATION = (
            "XLSX_IMPORTING_RECONCILIATION",
            "Importing Reconciliation XLSX file",
        )
        XLSX_IMPORTING_FSP_EXTRA_FIELDS = (
            "XLSX_IMPORTING_FSP_EXTRA_FIELDS",
            "Importing FSP Extra Fields XLSX file",
        )
        XLSX_IMPORT_ERROR = "XLSX_IMPORT_ERROR", "Import XLSX file Error"
        REBUILDING = "REBUILDING", "Rebuilding"
        REBUILD_ERROR = "REBUILD_ERROR", "Rebuild Error"

    BACKGROUND_ACTION_ERROR_STATES = [
        BackgroundActionStatus.RECALCULATING_ERROR,
        BackgroundActionStatus.XLSX_EXPORT_ERROR,
        BackgroundActionStatus.XLSX_IMPORT_ERROR,
        BackgroundActionStatus.REBUILD_ERROR,
    ]

    CHILD_GROUP_SOURCE_STATUSES = (Status.ACCEPTED, Status.FINISHED)
    # Statuses in which payments go out and come back: delivery export, send to Payment Gateway, reconciliation import.
    DELIVERY_STATUSES = (Status.ACCEPTED, Status.FINISHED)
    SUMMARY_PDF_STATUSES = (
        Status.IN_REVIEW,
        Status.ACCEPTED,
        Status.FINISHED,
        Status.READY_FOR_CLOSURE,
        Status.CLOSED,
    )
    LINKED_GROUP_SOURCE_PLAN_TYPES = {
        PaymentList.PlanType.FOLLOW_UP: (
            PaymentList.PlanType.REGULAR,
            PaymentList.PlanType.TOP_UP,
            PaymentList.PlanType.TOP_UP_AMENDMENT,
        ),
        PaymentList.PlanType.TOP_UP: (PaymentList.PlanType.REGULAR,),
        PaymentList.PlanType.TOP_UP_AMENDMENT: (PaymentList.PlanType.TOP_UP,),
    }

    cycle = models.ForeignKey(
        "program.ProgramCycle",
        on_delete=models.CASCADE,
        related_name="payment_plans",
        verbose_name=_("Programme Cycle"),
    )
    name = models.CharField(max_length=255, default="Default Payment Plan")
    status = models.CharField(
        max_length=50,
        default=Status.OPEN,
        choices=Status.choices,
    )
    status_date = models.DateTimeField(blank=True, null=True)
    financial_service_provider = models.ForeignKey(
        "payment.FinancialServiceProvider",
        on_delete=models.PROTECT,
        related_name="payment_plans",
        null=True,
        blank=True,
    )
    currency = models.ForeignKey(
        "core.Currency",
        on_delete=models.PROTECT,
        related_name="payment_plans",
        null=True,
        blank=True,
    )
    dispersion_start_date = models.DateField(blank=True, null=True, help_text="Dispersion Start Date")
    dispersion_end_date = models.DateField(blank=True, null=True, help_text="Dispersion End Date")
    use_payment_gateway = models.BooleanField(
        default=False,
        help_text="Send the payment lists through the payment gateway regardless of the FSP communication channel",
    )
    exchange_rate = models.DecimalField(
        decimal_places=8, blank=True, null=True, max_digits=15, help_text="Exchange Rate [sys]"
    )
    exchange_rate_last_changed_on = models.DateField(null=True, blank=True)
    custom_exchange_rate = models.BooleanField(default=False, help_text="Custom Exchange Rate flag [sys]")
    custom_exchange_rate_set_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="User who set the custom exchange rate [sys]",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )
    abort_comment = models.CharField(max_length=COMMENT_MAX_LENGTH, blank=True)
    closure_comment = models.TextField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
    )
    export_file_delivery = models.ForeignKey(
        "core.FileTemp",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Generated payment list XLSX for the FSP [sys]",
    )
    delivery_import_file = models.ForeignKey(
        "core.FileTemp",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Uploaded reconciliation XLSX [sys]",
    )
    export_pdf_file_summary = models.ForeignKey(
        "core.FileTemp",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Generated summary PDF [sys]",
    )
    background_action_status = models.CharField(
        max_length=50,
        default=None,
        blank=True,
        null=True,
        choices=BackgroundActionStatus.choices,
        help_text="Background Action Status for asynchronous payment plan tasks [sys]",
    )
    plan_type = models.CharField(
        max_length=20,
        choices=PaymentList.PlanType.choices,
        default=PaymentList.PlanType.REGULAR,
        help_text=(
            "Type of the Payment Lists the payment plan runs; "
            "a Follow-Up / Top-Up / Amendment payment plan is linked [sys]"
        ),
    )
    source_payment_plan = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        related_name="linked_payment_plans",
        null=True,
        blank=True,
        help_text="The payment plan this Follow-Up / Top-Up / Amendment payment plan was created from [sys]",
        db_column="source_group_id",
    )

    class Meta:
        app_label = "payment"
        db_table = "payment_paymentplangroup"
        verbose_name = "Payment Plan"
        unique_together = ("cycle", "name")
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(plan_type=PaymentList.PlanType.REGULAR, source_payment_plan__isnull=True)
                | (~Q(plan_type=PaymentList.PlanType.REGULAR) & Q(source_payment_plan__isnull=False)),
                name="payment_plan_group_source_group_only_on_linked",
            ),
        ]
        indexes = [
            LongNameIndex(fields=["created_at"], name="payment_paymentplangroup_created_at_14a802c0"),
            LongNameIndex(fields=["updated_at"], name="payment_paymentplangroup_updated_at_b23558fe"),
            LongNameIndex(fields=["unicef_id"], name="payment_paymentplangroup_unicef_id_3fb17c90"),
            LongNameIndex(
                fields=["unicef_id"],
                opclasses=["varchar_pattern_ops"],
                name="payment_paymentplangroup_unicef_id_3fb17c90_like",
            ),
            LongNameIndex(
                fields=["background_action_status"], name="payment_paymentplangroup_background_action_status_2aeaeb44"
            ),
            LongNameIndex(
                fields=["background_action_status"],
                opclasses=["varchar_pattern_ops"],
                name="payment_paymentplangroup_background_action_status_2aeaeb44_like",
            ),
            LongNameIndex(fields=["status"], name="payment_paymentplangroup_status_c68e4ae6"),
            LongNameIndex(
                fields=["status"],
                opclasses=["varchar_pattern_ops"],
                name="payment_paymentplangroup_status_c68e4ae6_like",
            ),
            LongNameIndex(fields=["plan_type"], name="payment_paymentplangroup_plan_type_1e21f341"),
            LongNameIndex(
                fields=["plan_type"],
                opclasses=["varchar_pattern_ops"],
                name="payment_paymentplangroup_plan_type_1e21f341_like",
            ),
        ]

    def delete(self, *args: object, **kwargs: object) -> tuple[int, dict]:
        with transaction.atomic():
            cycle_payment_plan_pks = list(
                PaymentPlan.objects.filter(cycle_id=self.cycle_id).values_list("pk", flat=True).select_for_update()
            )
            if len(cycle_payment_plan_pks) <= 1:
                raise ValidationError("Cannot delete the last payment plan in a cycle.")
            return super().delete(*args, **kwargs)  # type: ignore

    def __str__(self) -> str:
        return f"{self.name} for {self.cycle}"

    @property
    def program(self) -> "Program":
        return self.cycle.program

    @property
    def business_area(self) -> "BusinessArea":
        return self.cycle.program.business_area

    @property
    def has_verification(self) -> bool:
        """Whether every payment list has a verification plan with at least one response."""
        from hope.models import PaymentVerificationPlan

        responded = PaymentVerificationPlan.objects.filter(payment_list=OuterRef("pk"), responded_count__gt=0)
        return not self.payment_lists.filter(~Exists(responded)).exists()

    @property
    def vision_managed(self) -> bool:
        return self.calculate_vision_managed()

    def calculate_vision_managed(
        self, *, vision_integration_active: bool | None = None, has_payment_lists: bool | None = None
    ) -> bool:
        if self.plan_type == PaymentList.PlanType.FOLLOW_UP:
            return False
        if vision_integration_active is None:
            vision_integration_active = flag_state("VISION_INTEGRATION_ACTIVE")
        if not vision_integration_active or not self.business_area.vision_integration_active:
            return False
        if self.status == self.Status.IN_REVIEW:
            return self.payment_lists.exists() if has_payment_lists is None else has_payment_lists
        return self.vision_status != VisionStatus.NOT_SENT.value

    @property
    def vision_data(self) -> dict:
        data = (self.internal_data or {}).get("vision", {})
        return data if isinstance(data, dict) else {}

    @property
    def vision_status(self) -> str:
        return str(self.vision_data.get("status") or VisionStatus.NOT_SENT.value)

    @property
    def sent_to_vision(self) -> bool:
        return bool(self.vision_data.get("sent"))

    @property
    def can_send_to_vision(self) -> bool:
        return (
            self.status == self.Status.IN_REVIEW
            and self.vision_managed
            and self.vision_status in {VisionStatus.NOT_SENT.value, VisionStatus.SEND_FAILED.value}
            and not self.sent_to_vision
        )

    @property
    def can_assign_funds_commitments(self) -> bool:
        if self.status != self.Status.IN_REVIEW or self.plan_type == PaymentList.PlanType.FOLLOW_UP:
            return False
        return not self.vision_managed and self.payment_lists.exists()

    @property
    def funds_commitment_source_payment_plan(self) -> "PaymentPlan":
        if self.plan_type == PaymentList.PlanType.FOLLOW_UP:
            return cast("PaymentPlan", self.source_payment_plan)
        return self

    def payment_lists_qualifying_for_linked_payment_plan(self, plan_type: "PaymentList.PlanType") -> list[PaymentList]:
        """Payment lists that a linked Follow-Up / Top-Up / Amendment payment plan would get a child list for."""
        if (
            self.plan_type not in self.LINKED_GROUP_SOURCE_PLAN_TYPES[plan_type]
            or self.status not in self.CHILD_GROUP_SOURCE_STATUSES
        ):
            return []
        payment_lists = list(self.payment_lists.order_by("created_at"))
        if plan_type == PaymentList.PlanType.FOLLOW_UP:
            return [plan for plan in payment_lists if plan.unsuccessful_payments_for_follow_up().exists()]
        return [plan for plan in payment_lists if plan.eligible_payments_for_child_plan().exists()]

    def has_payment_lists_qualifying_for_linked_payment_plan(self, plan_type: "PaymentList.PlanType") -> bool:
        if (
            self.plan_type not in self.LINKED_GROUP_SOURCE_PLAN_TYPES[plan_type]
            or self.status not in self.CHILD_GROUP_SOURCE_STATUSES
        ):
            return False

        payments = Payment.objects.eligible().filter(
            parent__payment_plan_id=self.pk,
            parent__plan_type=self.plan_type,
            parent__is_removed=False,
            household__withdrawn=False,
        )
        if plan_type == PaymentList.PlanType.FOLLOW_UP:
            existing_children = Payment.objects.filter(
                is_follow_up=True,
                parent__source_payment_list_id=OuterRef("parent_id"),
                parent__program_cycle_id=OuterRef("parent__program_cycle_id"),
                excluded=False,
                household_id=OuterRef("household_id"),
            ).exclude(parent_id=OuterRef("parent_id"))
            payments = payments.filter(status__in=Payment.FAILED_STATUSES)
        else:
            child_type = (
                PaymentList.PlanType.TOP_UP_AMENDMENT
                if self.plan_type == PaymentList.PlanType.TOP_UP
                else PaymentList.PlanType.TOP_UP
            )
            existing_children = Payment.objects.filter(
                parent__plan_type=child_type,
                parent__source_payment_list_id=OuterRef("parent_id"),
                household_id=OuterRef("household_id"),
            )
        return payments.exclude(Exists(existing_children)).exists()

    @property
    def currency_exchange_date(self) -> date:
        if self.status in (
            self.Status.ACCEPTED,
            self.Status.FINISHED,
            self.Status.READY_FOR_CLOSURE,
            self.Status.CLOSED,
        ):
            process = self.approval_process.first()
            if process and (approval := process.approvals.filter(type=Approval.FINANCE_RELEASE).first()):
                return approval.created_at.date()
        today = timezone.now().date()
        return min(today, self.dispersion_end_date) if self.dispersion_end_date else today

    @property
    def last_approval_process_date(self) -> "datetime | None":
        return last_approval_step(self.approval_process.first(), self.status, self.updated_at).modified_date

    @property
    def last_approval_process_by(self) -> str | None:
        return last_approval_step(self.approval_process.first(), self.status, self.updated_at).modified_by

    @property
    def can_split(self) -> bool:
        from hope.models import PaymentListSplit

        return (
            self.status == PaymentPlan.Status.ACCEPTED
            and not PaymentListSplit.objects.filter(
                payment_list__payment_plan=self, sent_to_payment_gateway=True
            ).exists()
        )

    @property
    def is_reconciled(self) -> bool:
        from hope.models import Payment

        eligible_payments = Payment.objects.filter(parent__payment_plan=self).eligible()
        return eligible_payments.exists() and not eligible_payments.filter(status__in=Payment.PENDING_STATUSES).exists()

    @property
    def total_entitled_quantity_usd(self) -> Decimal:
        return self.payment_lists.aggregate(total=Coalesce(Sum("total_entitled_quantity_usd"), Decimal(0)))["total"]

    @property
    def total_entitled_quantity(self) -> Decimal:
        return self.payment_lists.aggregate(total=Coalesce(Sum("total_entitled_quantity"), Decimal(0)))["total"]

    @cached_property
    def acceptance_process_threshold(self) -> "AcceptanceProcessThreshold | None":
        total_entitled_quantity_usd = int(self.total_entitled_quantity_usd)
        return self.business_area.acceptance_process_thresholds.filter(
            payments_range_usd__contains=NumericRange(
                total_entitled_quantity_usd, total_entitled_quantity_usd, bounds="[]"
            )
        ).first()

    @property
    def approval_number_required(self) -> int:
        return self.acceptance_process_threshold.approval_number_required if self.acceptance_process_threshold else 1

    @property
    def authorization_number_required(self) -> int:
        threshold = self.acceptance_process_threshold
        return threshold.authorization_number_required if threshold else 1

    @property
    def finance_release_number_required(self) -> int:
        threshold = self.acceptance_process_threshold
        return threshold.finance_release_number_required if threshold else 1

    @property
    def can_start_background_action(self) -> bool:
        """Whether a new background action can start: the payment plan is idle or in an error state."""
        return (
            self.background_action_status is None
            or self.background_action_status in PaymentPlan.BACKGROUND_ACTION_ERROR_STATES
        )

    @property
    def export_file_link(self) -> str | None:
        if self.export_file_delivery_id and self.export_file_delivery.file:
            return self.export_file_delivery.file.url
        return None

    @property
    def can_export(self) -> bool:
        """Released and not exported yet; exporting again once a file exists is `can_regenerate_export`."""
        return self.status in self.DELIVERY_STATUSES and self.export_file_delivery_id is None

    @property
    def can_regenerate_export(self) -> bool:
        return self.status in self.DELIVERY_STATUSES and self.export_file_delivery_id is not None

    def remove_export_file_delivery(self) -> None:
        file_temp = self.export_file_delivery
        if file_temp is None:
            return
        self.export_file_delivery = None
        file_field = file_temp.file
        file_temp.delete()
        # Storage delete is not transactional: delete the file when the transaction commits
        transaction.on_commit(lambda: file_field.delete(save=False))

    def sendable_to_payment_gateway_plans(self) -> "QuerySet[PaymentList]":
        """Narrow the payment plan's payment lists to the ones that can be sent to the payment gateway.

        A plan qualifies when it is ACCEPTED, has an FSP routed through the payment gateway
        (the payment plan's use_payment_gateway is True or the FSP communication_channel is API), still has splits
        not yet sent to the gateway, and is not already being sent. With Vision active, plans
        in a payment plan with Vision status other than NOT_SENT are excluded, except Follow-Up payment lists.
        """
        from hope.models import FinancialServiceProvider, PaymentListSplit

        if self.financial_service_provider is None or not (
            self.use_payment_gateway
            or self.financial_service_provider.communication_channel
            == FinancialServiceProvider.COMMUNICATION_CHANNEL_API
        ):
            return self.payment_lists.none()
        payment_lists = self.payment_lists.annotate(
            has_unsent_splits=Exists(
                PaymentListSplit.objects.filter(payment_list=OuterRef("pk"), sent_to_payment_gateway=False)
            )
        ).filter(
            Q(status=PaymentList.Status.ACCEPTED)
            & Q(has_unsent_splits=True)
            & ~Q(background_action_status=PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY)
        )
        # A payment plan accepted while Vision was disabled still has NOT_SENT status and needs manual PG sending.
        # Payment Plans sent to Vision use automatic PG dispatch; Follow-Up payment lists remain eligible here,
        # and failed automatic sends are retried in Django admin.
        if (
            self.vision_status != VisionStatus.NOT_SENT.value
            and flag_state("VISION_INTEGRATION_ACTIVE")
            and self.business_area.vision_integration_active
        ):
            return payment_lists.filter(plan_type=PaymentList.PlanType.FOLLOW_UP)
        return payment_lists

    @property
    def has_payments_reconciliation_overdue(self) -> bool:
        reconciliation_window_in_days = self.program.reconciliation_window_in_days
        if not reconciliation_window_in_days or self.dispersion_start_date is None:
            return False

        due_date = self.dispersion_start_date + timedelta(days=reconciliation_window_in_days)
        if self.status != PaymentPlan.Status.ACCEPTED or due_date > timezone.now().date():
            return False

        # list views annotate this to avoid a query per row
        has_unreconciled_payments = getattr(self, "has_unreconciled_payments", None)
        if has_unreconciled_payments is not None:
            return bool(has_unreconciled_payments)
        return Payment.objects.eligible().unreconciled().filter(parent__in=self.payment_lists.all()).exists()

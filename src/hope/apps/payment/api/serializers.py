from decimal import Decimal
from functools import cached_property
import json
import logging
import os
from typing import Any, cast

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Q, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from drf_spectacular.utils import extend_schema_field, inline_serializer
from flags.state import flag_state
from rest_framework import serializers
from rest_framework.settings import api_settings

from hope.api.utils import CurrencySlugRelatedField, OnUnchangedCode
from hope.apps.account.actor_snapshot import actor_display
from hope.apps.account.permissions import Permissions
from hope.apps.activity_log.utils import copy_model_object
from hope.apps.core.api.fields import ScopedRelatedField, UTCDateField
from hope.apps.core.api.mixins import AdminUrlSerializerMixin
from hope.apps.core.utils import check_concurrency_version_in_mutation, to_choice_object
from hope.apps.household.api.serializers.household import (
    HouseholdDetailSerializer,
    HouseholdSmallSerializer,
    IndividualSmallSerializer,
)
from hope.apps.household.api.serializers.individual import (
    IndividualDetailSerializer,
    IndividualIdNameSerializer,
    IndividualListSerializer,
)
from hope.apps.household.const import (
    ROLE_ALTERNATE,
    STATUS_ACTIVE,
    STATUS_INACTIVE,
)
from hope.apps.payment.celery_tasks import recalculate_owner_exchange_rate_async_task
from hope.apps.payment.services.payment_list_services import PaymentListService
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.apps.payment.services.top_up_amount_service import parse_top_up_amount_file
from hope.apps.payment.utils import get_owner_unore_exchange_rate
from hope.apps.payment.xlsx.xlsx_error import XlsxError
from hope.apps.payment.xlsx.xlsx_payment_list_delivery_import_service import (
    NULL_DELIVERY_POLICIES,
    NULL_DELIVERY_POLICY_RESET,
)
from hope.apps.program.api.serializers import (
    PaymentPlanPurposeSerializer,
    ProgramCycleSmallSerializer,
    ProgramSmallSerializer,
)
from hope.apps.steficon.api.serializers import RuleCommitSerializer
from hope.apps.targeting.api.serializers import TargetingCriteriaRuleSerializer
from hope.contrib.api.serializers.vision import FundsCommitmentSerializer
from hope.contrib.vision.choices import VisionStatus
from hope.contrib.vision.models import FundsCommitmentHeader, FundsCommitmentItem
from hope.models import (
    Account,
    AccountAttachment,
    Approval,
    ApprovalProcess,
    DeliveryMechanism,
    FinancialInstitution,
    FinancialServiceProvider,
    FinancialServiceProviderXlsxTemplate,
    FollowUpInstruction,
    Household,
    Individual,
    Payment,
    PaymentList,
    PaymentListSplit,
    PaymentPlan,
    PaymentPlanSupportingDocument,
    PaymentVerification,
    PaymentVerificationPlan,
    PaymentVerificationSummary,
    Program,
    ProgramCycle,
    log_create,
)
from hope.models.approval import COMMENT_MAX_LENGTH
from hope.models.payment_plan_purpose import PaymentPlanPurpose

logger = logging.getLogger(__name__)


ATTACHMENT_ALLOWED_EXTENSIONS = ["pdf", "xlsx", "jpg", "jpeg", "png"]


class AccountAttachmentUploadSerializer(serializers.ModelSerializer):
    file = serializers.FileField(use_url=False)

    class Meta:
        model = AccountAttachment
        fields = ["id", "title", "file", "uploaded_at", "created_by"]

    def validate_file(self, file: Any) -> Any:
        if file.size > AccountAttachment.FILE_SIZE_LIMIT:
            raise serializers.ValidationError(
                f"File size must be ≤ {AccountAttachment.FILE_SIZE_LIMIT // (1024 * 1024)}MB."
            )

        extension = file.name.split(".")[-1].lower()
        if extension not in ATTACHMENT_ALLOWED_EXTENSIONS:
            raise serializers.ValidationError("Unsupported file type.")

        return file

    def validate(self, data: dict) -> dict:
        account = self.context["account"]
        data["account"] = account
        data["created_by"] = self.context["request"].user

        return data

    @transaction.atomic
    def create(self, validated_data: dict[str, Any]) -> AccountAttachment:
        # Serializes uploads to one account so clean()'s count cannot miss a concurrent insert.
        Account.all_objects.select_for_update().get(pk=validated_data["account"].pk)
        try:
            return super().create(validated_data)
        except DjangoValidationError as e:
            # clean() raises Django's ValidationError, which DRF would return as a 500.
            raise serializers.ValidationError(e.messages) from e


class PaymentPlanSupportingDocumentSerializer(serializers.ModelSerializer):
    file = serializers.FileField(use_url=False)

    class Meta:
        model = PaymentPlanSupportingDocument
        fields = ["id", "title", "file", "uploaded_at", "created_by"]

    def to_representation(self, instance: PaymentPlanSupportingDocument) -> dict:
        data = super().to_representation(instance)
        if data.get("file"):
            data["file"] = os.path.basename(data["file"])
        return data

    def validate_file(self, file: UploadedFile) -> UploadedFile:
        if file.size is None:
            raise serializers.ValidationError("File size is not available.")
        if file.size > PaymentPlanSupportingDocument.FILE_SIZE_LIMIT:
            raise serializers.ValidationError(
                f"File size must be ≤ {PaymentPlanSupportingDocument.FILE_SIZE_LIMIT // (1024 * 1024)}MB."
            )

        allowed_extensions = ["pdf", "xlsx", "jpg", "jpeg", "png"]
        extension = file.name.split(".")[-1].lower()
        if extension not in allowed_extensions:
            raise serializers.ValidationError("Unsupported file type.")

        return file

    def validate(self, data: dict) -> dict:
        # The view passes the owner: {"payment_plan": payment_plan} or {"follow_up_instruction": instruction}.
        owner = self.context["owner"]
        data.update(owner)
        data["created_by"] = self.context["request"].user

        if PaymentPlanSupportingDocument.objects.filter(**owner).count() >= PaymentPlanSupportingDocument.FILE_LIMIT:
            raise serializers.ValidationError(
                f"The maximum of {PaymentPlanSupportingDocument.FILE_LIMIT} supporting documents is already reached."
            )
        return data

    @transaction.atomic
    def create(self, validated_data: dict[str, Any]) -> PaymentPlanSupportingDocument:
        return super().create(validated_data)


class XlsxErrorSerializer(serializers.Serializer):
    sheet = serializers.CharField()
    coordinates = serializers.CharField()
    message = serializers.CharField()

    @staticmethod
    def get_sheet(parent: XlsxError) -> str:
        return parent.sheet

    @staticmethod
    def get_coordinates(parent: XlsxError) -> str | None:
        return parent.coordinates

    @staticmethod
    def get_message(parent: XlsxError) -> str:
        return parent.message


class AcceptanceProcessSerializer(serializers.Serializer):
    comment = serializers.CharField(max_length=COMMENT_MAX_LENGTH, required=False, allow_blank=True)


class PaymentPlanDeliveryExportSerializer(serializers.Serializer):
    fsp_xlsx_template_id = serializers.CharField(required=False, allow_null=True, default=None)


class SplitPaymentPlanSerializer(serializers.Serializer):
    split_type = serializers.ChoiceField(choices=PaymentListSplit.SplitType)  # type: ignore[arg-type]
    payments_no = serializers.IntegerField(required=False)


class PaymentPlanImportFileSerializer(serializers.Serializer):
    file = serializers.FileField(use_url=False)

    def validate_file(self, file: UploadedFile) -> UploadedFile:
        allowed_extensions = ["xlsx"]
        extension = file.name.split(".")[-1].lower()
        if extension not in allowed_extensions:
            raise serializers.ValidationError(f"Unsupported file type ({extension}).")
        return file


class PaymentPlanReconciliationImportSerializer(PaymentPlanImportFileSerializer):
    override = serializers.BooleanField(default=False)
    null_delivery_policy = serializers.ChoiceField(
        choices=NULL_DELIVERY_POLICIES,
        default=NULL_DELIVERY_POLICY_RESET,
    )


class PaymentVerificationSummarySerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display")
    number_of_verification_plans = serializers.SerializerMethodField()

    class Meta:
        model = PaymentVerificationSummary
        fields = (
            "id",
            "status",
            "activation_date",
            "completion_date",
            "number_of_verification_plans",
            "status_display",
        )

    def get_number_of_verification_plans(self, obj: PaymentVerificationSummary) -> int:
        return obj.payment_list.payment_verification_plans.count()


class PaymentVerificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentVerification
        fields = ("id", "status", "status_date", "received_amount")


class PaymentVerificationPlanSerializer(AdminUrlSerializerMixin, serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display")
    verification_channel = serializers.CharField(source="get_verification_channel_display")
    sampling = serializers.CharField(source="get_sampling_display")
    has_xlsx_file = serializers.SerializerMethodField()
    xlsx_file_was_downloaded = serializers.SerializerMethodField()
    age_filter_min = serializers.SerializerMethodField()
    age_filter_max = serializers.SerializerMethodField()

    class Meta:
        model = PaymentVerificationPlan
        fields = (
            "id",
            "unicef_id",
            "status",
            "status_display",
            "verification_channel",
            "sampling",
            "sex_filter",
            "activation_date",
            "completion_date",
            "sample_size",
            "responded_count",
            "received_count",
            "not_received_count",
            "received_with_problems_count",
            "confidence_interval",
            "margin_of_error",
            "xlsx_file_exporting",
            "xlsx_file_imported",
            "has_xlsx_file",
            "xlsx_file_was_downloaded",
            "error",
            "age_filter_min",
            "age_filter_max",
            "excluded_admin_areas_filter",
            "rapid_pro_flow_id",
            "admin_url",
        )

    def get_has_xlsx_file(self, obj: PaymentVerificationPlan) -> bool:
        return obj.has_xlsx_payment_verification_plan_file

    def get_xlsx_file_was_downloaded(self, obj: PaymentVerificationPlan) -> bool:
        return obj.xlsx_payment_verification_plan_file_was_downloaded

    def get_age_filter_min(self, obj: PaymentVerificationPlan) -> int | None:
        return obj.age_filter.get("min") if obj.age_filter else None

    def get_age_filter_max(self, obj: PaymentVerificationPlan) -> int | None:
        return obj.age_filter.get("max") if obj.age_filter else None


class FollowUpPaymentListSerializer(serializers.ModelSerializer):
    status = serializers.CharField(source="get_status_display")
    dispersion_start_date = serializers.DateField(read_only=True, allow_null=True)
    dispersion_end_date = serializers.DateField(read_only=True, allow_null=True)

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
            "status",
            "dispersion_start_date",
            "dispersion_end_date",
            "plan_type",
            "name",
        )


class PaymentVerificationPlanDetailsSerializer(serializers.ModelSerializer):
    payment_verification_plans = PaymentVerificationPlanSerializer(many=True)
    payment_verification_summary = PaymentVerificationSummarySerializer()
    program_cycle_start_date = serializers.DateField(source="program_cycle.start_date")
    program_cycle_end_date = serializers.DateField(source="program_cycle.end_date")
    start_date = UTCDateField(read_only=True, allow_null=True)
    end_date = UTCDateField(read_only=True, allow_null=True)
    program_name = serializers.CharField(source="program_cycle.program.name")
    program_id = serializers.CharField(source="program_cycle.program_id")
    available_payment_records_count = serializers.SerializerMethodField()
    eligible_payments_count = serializers.SerializerMethodField()
    bank_reconciliation_success = serializers.SerializerMethodField()
    bank_reconciliation_error = serializers.SerializerMethodField()
    can_create_payment_verification_plan = serializers.BooleanField()
    # verificationPlansTotalCount

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
            "program_name",
            "program_id",
            "program_cycle_start_date",
            "program_cycle_end_date",
            "available_payment_records_count",
            "eligible_payments_count",
            "bank_reconciliation_success",
            "bank_reconciliation_error",
            "can_create_payment_verification_plan",
            "payment_verification_plans",
            "payment_verification_summary",
            "start_date",
            "end_date",
            "plan_type",
            "version",
        )

    def _payments_summary(self, payment_list: PaymentList) -> dict[str, int]:
        if not hasattr(self, "_payments_summary_cache"):
            self._payments_summary_cache: dict[str, dict[str, int]] = {}
        cache_key = str(payment_list.pk)
        if cache_key not in self._payments_summary_cache:
            self._payments_summary_cache[cache_key] = payment_list.eligible_payments.aggregate(
                available_count=Count(
                    "id",
                    filter=Q(status__in=Payment.ALLOW_CREATE_VERIFICATION, delivered_quantity__gt=0),
                ),
                delivered_count=Count("id", filter=Q(status__in=Payment.DELIVERED_STATUSES)),
                error_count=Count("id", filter=Q(status=Payment.STATUS_ERROR)),
                total_count=Count("id"),
            )
        return self._payments_summary_cache[cache_key]

    def get_available_payment_records_count(self, obj: PaymentList) -> int:
        return self._payments_summary(obj)["available_count"]

    def get_eligible_payments_count(self, obj: PaymentList) -> int:
        return self._payments_summary(obj)["total_count"]

    def get_bank_reconciliation_success(self, obj: PaymentList) -> int:
        return self._payments_summary(obj)["delivered_count"]

    def get_bank_reconciliation_error(self, obj: PaymentList) -> int:
        return self._payments_summary(obj)["error_count"]


class PaymentVerificationPlanListSerializer(serializers.ModelSerializer):
    dispersion_start_date = serializers.DateField(read_only=True, allow_null=True)
    dispersion_end_date = serializers.DateField(read_only=True, allow_null=True)
    program_cycle_start_date = serializers.DateField(source="program_cycle.start_date")
    program_cycle_end_date = serializers.DateField(source="program_cycle.end_date")
    verification_status = serializers.CharField(source="payment_verification_summary.status")
    program_cycle_title = serializers.CharField(source="program_cycle.title")
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
            "currency",
            "currency_vision_code",
            "total_delivered_quantity",
            "program_cycle_start_date",
            "program_cycle_end_date",
            "verification_status",
            "dispersion_start_date",
            "dispersion_end_date",
            "updated_at",
            "program_cycle_title",
        )


class PaymentListSerializer(AdminUrlSerializerMixin, serializers.ModelSerializer):
    dispersion_start_date = serializers.DateField(read_only=True, allow_null=True)
    dispersion_end_date = serializers.DateField(read_only=True, allow_null=True)
    status_display = serializers.CharField(source="get_status_display")
    follow_ups = serializers.SerializerMethodField()
    top_ups = serializers.SerializerMethodField()
    program = serializers.CharField(source="program_cycle.program.name")
    screen_beneficiary = serializers.BooleanField(source="program_cycle.program.screen_beneficiary", read_only=True)
    program_id = serializers.UUIDField(source="program_cycle.program.id", read_only=True)
    program_code = serializers.CharField(source="program_cycle.program.code", read_only=True)
    program_cycle_id = serializers.UUIDField(read_only=True)
    last_approval_process_date = serializers.DateTimeField(read_only=True)
    last_approval_process_by = serializers.SerializerMethodField()
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
            "name",
            "status",
            "status_display",
            "total_households_count",
            "currency",
            "currency_vision_code",
            "total_entitled_quantity",
            "total_entitled_quantity_usd",
            "total_delivered_quantity",
            "total_undelivered_quantity",
            "dispersion_start_date",
            "dispersion_end_date",
            "plan_type",
            "follow_ups",
            "top_ups",
            "program",
            "program_id",
            "program_code",
            "program_cycle_id",
            "last_approval_process_date",
            "last_approval_process_by",
            "admin_url",
            "screen_beneficiary",
            "has_payments_reconciliation_overdue",
        )

    @staticmethod
    def get_last_approval_process_by(obj: PaymentList) -> str | None:
        return str(obj.last_approval_process_by) if obj.last_approval_process_by else None

    @extend_schema_field(FollowUpPaymentListSerializer(many=True))
    def get_follow_ups(self, obj: PaymentList) -> Any:
        plans = [p for p in obj.child_plans.all() if p.plan_type == PaymentList.PlanType.FOLLOW_UP]
        return cast("list[Any]", FollowUpPaymentListSerializer(plans, many=True).data)

    @extend_schema_field(FollowUpPaymentListSerializer(many=True))
    def get_top_ups(self, obj: PaymentList) -> Any:
        plans = [p for p in obj.child_plans.all() if p.plan_type == PaymentList.PlanType.TOP_UP]
        return cast("list[Any]", FollowUpPaymentListSerializer(plans, many=True).data)


class PaymentPlanSmallSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentPlan
        fields = ["id", "unicef_id", "name"]


class PaymentPlanLinkedSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentPlan
        fields = ["id", "unicef_id", "name", "plan_type", "status"]


class PaymentListListSerializer(serializers.ModelSerializer):
    dispersion_start_date = serializers.DateField(read_only=True, allow_null=True)
    dispersion_end_date = serializers.DateField(read_only=True, allow_null=True)
    follow_ups = serializers.SerializerMethodField()
    top_ups = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()
    program = ProgramSmallSerializer(read_only=True, source="program_cycle.program")
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)
    payment_plan = PaymentPlanSmallSerializer(read_only=True, allow_null=True)

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
            "name",
            "status",
            "total_households_count",
            "total_individuals_count",
            "currency",
            "currency_vision_code",
            "excluded_ids",
            "total_entitled_quantity",
            "total_delivered_quantity",
            "total_undelivered_quantity",
            "dispersion_start_date",
            "dispersion_end_date",
            "plan_type",
            "follow_ups",
            "top_ups",
            "created_by",
            "created_at",
            "updated_at",
            "program",
            "payment_plan",
        )

    @staticmethod
    def get_created_by(obj: PaymentList) -> str:
        return f"{obj.created_by.first_name} {obj.created_by.last_name}"

    @extend_schema_field(FollowUpPaymentListSerializer(many=True))
    def get_follow_ups(self, obj: PaymentList) -> Any:
        plans = [p for p in obj.child_plans.all() if p.plan_type == PaymentList.PlanType.FOLLOW_UP]
        return cast("list[Any]", FollowUpPaymentListSerializer(plans, many=True).data)

    @extend_schema_field(FollowUpPaymentListSerializer(many=True))
    def get_top_ups(self, obj: PaymentList) -> Any:
        plans = [p for p in obj.child_plans.all() if p.plan_type == PaymentList.PlanType.TOP_UP]
        return cast("list[Any]", FollowUpPaymentListSerializer(plans, many=True).data)


class FinancialServiceProviderSerializer(serializers.ModelSerializer):
    class Meta:
        model = FinancialServiceProvider
        fields = (
            "id",
            "name",
            "communication_channel",
        )


class ApprovalInfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Approval
        fields = (
            "type",
            "info",
            "comment",
            "created_at",
        )


class FilteredActionsListSerializer(serializers.Serializer):
    approval = ApprovalInfoSerializer(read_only=True, many=True)
    authorization = ApprovalInfoSerializer(read_only=True, many=True)
    finance_release = ApprovalInfoSerializer(read_only=True, many=True)
    reject = ApprovalInfoSerializer(read_only=True, many=True)


class ApprovalProcessSerializer(serializers.ModelSerializer):
    sent_for_approval_by = serializers.SerializerMethodField()
    sent_for_finance_release_by = serializers.SerializerMethodField()
    sent_for_authorization_by = serializers.SerializerMethodField()
    rejected_on = serializers.SerializerMethodField()
    actions = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalProcess
        fields = (
            "sent_for_approval_by",
            "sent_for_authorization_by",
            "sent_for_finance_release_by",
            "sent_for_approval_date",
            "sent_for_authorization_date",
            "sent_for_finance_release_date",
            "approval_number_required",
            "authorization_number_required",
            "finance_release_number_required",
            "rejected_on",
            "actions",
        )

    def get_sent_for_approval_by(self, obj: ApprovalProcess) -> str:
        return actor_display(obj, "sent_for_approval_by")

    def get_sent_for_authorization_by(self, obj: ApprovalProcess) -> str:
        return actor_display(obj, "sent_for_authorization_by")

    def get_sent_for_finance_release_by(self, obj: ApprovalProcess) -> str:
        return actor_display(obj, "sent_for_finance_release_by")

    def get_rejected_on(self, obj: ApprovalProcess) -> str | None:
        if obj.approvals.filter(type=Approval.REJECT).exists():
            if obj.sent_for_finance_release_date:
                return "IN_REVIEW"
            if obj.sent_for_authorization_date:
                return "IN_AUTHORIZATION"
            if obj.sent_for_approval_date:
                return "IN_APPROVAL"
        return None

    def get_actions(self, obj: ApprovalProcess) -> dict[str, Any]:
        actions_data = {
            "approval": obj.approvals.filter(type=Approval.APPROVAL),
            "authorization": obj.approvals.filter(type=Approval.AUTHORIZATION),
            "finance_release": obj.approvals.filter(type=Approval.FINANCE_RELEASE),
            "reject": obj.approvals.filter(type=Approval.REJECT),
        }

        return FilteredActionsListSerializer(actions_data).data


def _calculate_volume(payment_list: "PaymentList", field: str) -> Decimal | None:
    if not payment_list.financial_service_provider:
        return None
    return payment_list.eligible_payments.aggregate(entitlement_sum=Coalesce(Sum(field), Decimal(0.0)))[
        "entitlement_sum"
    ]


class DeliveryMechanismSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryMechanism
        fields = (
            "id",
            "name",
            "code",
            "is_active",
            "transfer_type",
            "account_type",
        )


class VolumeByDeliveryMechanismSerializer(serializers.ModelSerializer):
    delivery_mechanism = DeliveryMechanismSerializer(read_only=True)
    volume = serializers.SerializerMethodField()
    volume_usd = serializers.SerializerMethodField()

    def get_volume(self, obj: PaymentList) -> Decimal | None:  # non-usd
        return _calculate_volume(obj, "entitlement_quantity")

    def get_volume_usd(self, obj: PaymentList) -> Decimal | None:
        return _calculate_volume(obj, "entitlement_quantity_usd")

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "delivery_mechanism",
            "volume",
            "volume_usd",
        )


class PaymentListExcludeBeneficiariesSerializer(serializers.Serializer):
    excluded_households_ids = serializers.ListField(child=serializers.CharField())
    exclusion_reason = serializers.CharField(required=False, allow_blank=True)

    def validate_excluded_households_ids(self, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate IDs are not allowed.")
        return value


class RevertMarkPaymentAsFailedSerializer(serializers.Serializer):
    delivered_quantity = serializers.FloatField()
    delivery_date = serializers.DateField()


class PaymentListCreateUpdateSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(read_only=True)
    target_population_id = serializers.UUIDField(source="id")
    version = serializers.IntegerField(required=False, read_only=True)

    def validate_version(self, value: int | None) -> int | None:
        payment_list = self.context.get("payment_list")
        if payment_list and value:
            check_concurrency_version_in_mutation(value, payment_list)
        return value

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "target_population_id",
            "version",
        )


class PaymentPlanCreateFollowUpSerializer(serializers.Serializer):
    dispersion_start_date = serializers.DateField()
    dispersion_end_date = serializers.DateField()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        dispersion_start_date = attrs["dispersion_start_date"]
        dispersion_end_date = attrs["dispersion_end_date"]
        if dispersion_end_date < dispersion_start_date:
            raise serializers.ValidationError(
                f"Dispersion End Date [{dispersion_end_date}] cannot be earlier than "
                f"Dispersion Start Date [{dispersion_start_date}]"
            )
        if dispersion_end_date <= timezone.now().date():
            raise serializers.ValidationError(f"Dispersion End Date [{dispersion_end_date}] cannot be a past date")
        return attrs


class PaymentPlanCreateTopUpSerializer(PaymentPlanCreateFollowUpSerializer):
    """Top-Up and Top-Up Amendment creation: dispersion dates plus the amount, given one of two ways.

    ``fixed_amount`` tops every eligible beneficiary up by the same value. ``file`` is the filled-in
    amount template and decides both the amounts and who is in — beneficiaries left empty or at zero
    are not part of the child plan and stay eligible for a later one. Exactly one of the two is
    required.
    """

    fixed_amount = serializers.DecimalField(max_digits=15, decimal_places=2, required=False, min_value=Decimal("0.01"))
    file = serializers.FileField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = super().validate(attrs)
        fixed_amount, file = attrs.get("fixed_amount"), attrs.get("file")
        if (fixed_amount is None) == (file is None):
            raise serializers.ValidationError("Provide either a fixed amount or an amount file, not both.")
        if file is not None:
            source_payment_lists = self.context["payment_plan"].payment_lists_qualifying_for_linked_payment_plan(
                self.context["plan_type"]
            )
            attrs["amounts"] = parse_top_up_amount_file(source_payment_lists, file)
        return attrs


class FollowUpInstructionCreateSerializer(serializers.Serializer):
    dispersion_start_date = serializers.DateField()
    dispersion_end_date = serializers.DateField()
    payment_plan_ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)

    def validate_payment_plan_ids(self, value: list[Any]) -> list[Any]:
        if len(value) != len(set(value)):
            raise serializers.ValidationError("Duplicate Payment Plan IDs are not allowed.")
        return value


class FollowUpInstructionChildPaymentListSummarySerializer(serializers.ModelSerializer):
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)
    source_payment_list_id = serializers.UUIDField(source="source_payment_list.id", read_only=True)
    source_payment_list_unicef_id = serializers.CharField(source="source_payment_list.unicef_id", read_only=True)
    source_payment_list_name = serializers.CharField(source="source_payment_list.name", read_only=True)
    households_count = serializers.SerializerMethodField()
    total_entitled_quantity = serializers.SerializerMethodField()
    total_entitled_quantity_usd = serializers.SerializerMethodField()
    total_delivered_quantity = serializers.SerializerMethodField()
    total_delivered_quantity_usd = serializers.SerializerMethodField()
    total_undelivered_quantity = serializers.SerializerMethodField()
    total_undelivered_quantity_usd = serializers.SerializerMethodField()

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
            "name",
            "status",
            "currency",
            "currency_vision_code",
            "source_payment_list_id",
            "source_payment_list_unicef_id",
            "source_payment_list_name",
            "households_count",
            "total_entitled_quantity",
            "total_entitled_quantity_usd",
            "total_delivered_quantity",
            "total_delivered_quantity_usd",
            "total_undelivered_quantity",
            "total_undelivered_quantity_usd",
        )

    @staticmethod
    def _summary(obj: PaymentList) -> dict[str, Decimal | int]:
        if not hasattr(obj, "_follow_up_instruction_payment_summary"):
            obj._follow_up_instruction_payment_summary = obj.payment_items.aggregate(
                households_count=Count("household_id", filter=Q(excluded=False), distinct=True),
                total_entitled_quantity=Coalesce(
                    Sum(
                        "entitlement_quantity",
                        filter=Q(conflicted=False, excluded=False, has_valid_wallet=True),
                    ),
                    Decimal(0),
                ),
                total_entitled_quantity_usd=Coalesce(
                    Sum(
                        "entitlement_quantity_usd",
                        filter=Q(conflicted=False, excluded=False, has_valid_wallet=True),
                    ),
                    Decimal(0),
                ),
                total_delivered_quantity=Coalesce(
                    Sum(
                        "delivered_quantity",
                        filter=Q(conflicted=False, excluded=False, has_valid_wallet=True),
                    ),
                    Decimal(0),
                ),
                total_delivered_quantity_usd=Coalesce(
                    Sum(
                        "delivered_quantity_usd",
                        filter=Q(conflicted=False, excluded=False, has_valid_wallet=True),
                    ),
                    Decimal(0),
                ),
            )
        return obj._follow_up_instruction_payment_summary

    def get_households_count(self, obj: PaymentList) -> int:
        return int(self._summary(obj)["households_count"] or 0)

    def get_total_entitled_quantity(self, obj: PaymentList) -> Decimal:
        return Decimal(self._summary(obj)["total_entitled_quantity"] or 0)

    def get_total_entitled_quantity_usd(self, obj: PaymentList) -> Decimal:
        return Decimal(self._summary(obj)["total_entitled_quantity_usd"] or 0)

    def get_total_delivered_quantity(self, obj: PaymentList) -> Decimal:
        return Decimal(self._summary(obj)["total_delivered_quantity"] or 0)

    def get_total_delivered_quantity_usd(self, obj: PaymentList) -> Decimal:
        return Decimal(self._summary(obj)["total_delivered_quantity_usd"] or 0)

    def get_total_undelivered_quantity(self, obj: PaymentList) -> Decimal:
        summary = self._summary(obj)
        return Decimal(summary["total_entitled_quantity"] or 0) - (Decimal(summary["total_delivered_quantity"] or 0))

    def get_total_undelivered_quantity_usd(self, obj: PaymentList) -> Decimal:
        summary = self._summary(obj)
        return Decimal(summary["total_entitled_quantity_usd"] or 0) - (
            Decimal(summary["total_delivered_quantity_usd"] or 0)
        )


class FollowUpInstructionListSerializer(AdminUrlSerializerMixin, serializers.ModelSerializer):
    status = serializers.CharField(read_only=True)
    background_action_status = serializers.ChoiceField(
        choices=FollowUpInstruction.BackgroundActionStatus.choices, read_only=True, allow_null=True
    )
    background_action_status_display = serializers.CharField(source="get_background_action_status_display")
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)
    child_payment_lists_count = serializers.SerializerMethodField()
    households_count = serializers.SerializerMethodField()
    total_entitled_quantity = serializers.SerializerMethodField()
    total_entitled_quantity_usd = serializers.SerializerMethodField()
    total_delivered_quantity = serializers.SerializerMethodField()
    total_delivered_quantity_usd = serializers.SerializerMethodField()
    total_undelivered_quantity = serializers.SerializerMethodField()
    total_undelivered_quantity_usd = serializers.SerializerMethodField()
    export_file_link = serializers.SerializerMethodField()
    has_export_file = serializers.BooleanField(read_only=True)

    class Meta:
        model = FollowUpInstruction
        fields = (
            "id",
            "unicef_id",
            "status",
            "background_action_status",
            "background_action_status_display",
            "currency",
            "currency_vision_code",
            "child_payment_lists_count",
            "households_count",
            "total_entitled_quantity",
            "total_entitled_quantity_usd",
            "total_delivered_quantity",
            "total_delivered_quantity_usd",
            "total_undelivered_quantity",
            "total_undelivered_quantity_usd",
            "export_file_link",
            "has_export_file",
            "created_at",
            "updated_at",
            "admin_url",
        )

    @staticmethod
    def _payments_summary(obj: FollowUpInstruction) -> dict[str, Any]:
        if not hasattr(obj, "_payments_summary_cache"):
            obj._payments_summary_cache = obj.payments_summary()
        return obj._payments_summary_cache

    def get_child_payment_lists_count(self, obj: FollowUpInstruction) -> int:
        return self._payments_summary(obj)["child_payment_lists_count"]

    def get_households_count(self, obj: FollowUpInstruction) -> int:
        return self._payments_summary(obj)["households_count"]

    def get_total_entitled_quantity(self, obj: FollowUpInstruction) -> Decimal:
        return self._payments_summary(obj)["total_entitled_quantity"]

    def get_total_entitled_quantity_usd(self, obj: FollowUpInstruction) -> Decimal:
        return self._payments_summary(obj)["total_entitled_quantity_usd"]

    def get_total_delivered_quantity(self, obj: FollowUpInstruction) -> Decimal:
        return self._payments_summary(obj)["total_delivered_quantity"]

    def get_total_delivered_quantity_usd(self, obj: FollowUpInstruction) -> Decimal:
        return self._payments_summary(obj)["total_delivered_quantity_usd"]

    def get_total_undelivered_quantity(self, obj: FollowUpInstruction) -> Decimal:
        return self._payments_summary(obj)["total_undelivered_quantity"]

    def get_total_undelivered_quantity_usd(self, obj: FollowUpInstruction) -> Decimal:
        return self._payments_summary(obj)["total_undelivered_quantity_usd"]

    @staticmethod
    def get_export_file_link(obj: FollowUpInstruction) -> str | None:
        if not obj.has_export_file:
            return None
        return reverse("download-follow-up-instruction-xlsx", args=[str(obj.id)])


class AuthorizationRateUpdateSerializer(serializers.Serializer):
    original_rate = serializers.CharField(allow_null=True)
    latest_rate = serializers.CharField()
    last_changed_on = serializers.DateField(allow_null=True)
    original_total_usd = serializers.CharField()
    latest_total_usd = serializers.CharField()
    difference_usd = serializers.CharField()


class OwnerExchangeRateSerializerMixin(serializers.Serializer):
    unore_exchange_rate = serializers.SerializerMethodField()
    unore_exchange_rate_unavailable = serializers.SerializerMethodField()
    authorization_rate_update = serializers.SerializerMethodField()
    authorization_rate_lookup_failed = serializers.SerializerMethodField()

    def _resolve_unore_exchange_rate(self, obj: PaymentPlan | FollowUpInstruction) -> tuple[float | None, bool]:
        if self.context.get("authorization_rate_lookup_failed"):
            return None, True
        if not hasattr(self, "_owner_unore_exchange_rate_cache"):
            rate: float | None = None
            unavailable = False
            if obj.currency:
                try:
                    rate = get_owner_unore_exchange_rate(obj)
                except Exception as error:  # noqa: BLE001
                    logger.warning(
                        "Failed to fetch UNORE exchange rate for %s %s: %s", type(obj).__name__, obj.pk, error
                    )
                    unavailable = True
            self._owner_unore_exchange_rate_cache = (rate, unavailable)
        return self._owner_unore_exchange_rate_cache

    def get_unore_exchange_rate(self, obj: PaymentPlan | FollowUpInstruction) -> float | None:
        return self._resolve_unore_exchange_rate(obj)[0]

    def get_unore_exchange_rate_unavailable(self, obj: PaymentPlan | FollowUpInstruction) -> bool:
        return self._resolve_unore_exchange_rate(obj)[1]

    @extend_schema_field(AuthorizationRateUpdateSerializer(allow_null=True))
    def get_authorization_rate_update(self, obj: PaymentPlan | FollowUpInstruction) -> dict[str, str | None] | None:
        return self.context.get("authorization_rate_update")

    @extend_schema_field(serializers.BooleanField())
    def get_authorization_rate_lookup_failed(self, obj: PaymentPlan | FollowUpInstruction) -> bool:
        return self.context.get("authorization_rate_lookup_failed", False)


class FollowUpInstructionDetailSerializer(OwnerExchangeRateSerializerMixin, FollowUpInstructionListSerializer):
    exchange_rate = serializers.DecimalField(max_digits=15, decimal_places=8, allow_null=True, read_only=True)
    custom_exchange_rate = serializers.BooleanField(read_only=True)
    payment_lists = FollowUpInstructionChildPaymentListSummarySerializer(many=True, read_only=True)
    approval_process = ApprovalProcessSerializer(read_only=True, many=True)
    supporting_documents = PaymentPlanSupportingDocumentSerializer(many=True, read_only=True, source="documents")
    closed_by = serializers.SerializerMethodField()
    export_pdf_file_summary = serializers.SerializerMethodField()

    class Meta(FollowUpInstructionListSerializer.Meta):
        fields = FollowUpInstructionListSerializer.Meta.fields + (  # type: ignore[assignment]
            "payment_lists",
            "approval_process",
            "supporting_documents",
            "abort_comment",
            "closure_comment",
            "closed_by",
            "export_pdf_file_summary",
            "exchange_rate",
            "authorization_rate_update",
            "authorization_rate_lookup_failed",
            "custom_exchange_rate",
            "unore_exchange_rate",
            "unore_exchange_rate_unavailable",
            "version",
        )

    @staticmethod
    def get_closed_by(obj: FollowUpInstruction) -> str | None:
        return f"{obj.closed_by.first_name} {obj.closed_by.last_name}" if obj.closed_by_id else None

    @staticmethod
    def get_export_pdf_file_summary(obj: FollowUpInstruction) -> str | None:
        if obj.export_pdf_file_summary_id and obj.export_pdf_file_summary.file:
            return reverse("download-follow-up-instruction-summary-pdf", args=[str(obj.id)])
        return None


class VisionStateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=[status.value for status in VisionStatus])
    vision_id = serializers.CharField(allow_null=True)
    fc_numbers = serializers.ListField(child=serializers.CharField())
    error_code = serializers.CharField(allow_null=True)


class PaymentListDetailSerializer(AdminUrlSerializerMixin, PaymentListListSerializer):
    exchange_rate = serializers.DecimalField(max_digits=15, decimal_places=8, allow_null=True, read_only=True)
    custom_exchange_rate = serializers.BooleanField(read_only=True)
    start_date = UTCDateField(read_only=True, allow_null=True)
    end_date = UTCDateField(read_only=True, allow_null=True)
    background_action_status_display = serializers.CharField(source="get_background_action_status_display")
    program_cycle = ProgramCycleSmallSerializer()
    is_payment_gateway = serializers.BooleanField(read_only=True)
    is_instruction_managed = serializers.BooleanField(read_only=True)
    has_payment_list_export_file = serializers.BooleanField(source="has_entitlement_file")
    imported_file_name = serializers.CharField()
    payments_conflicts_count = serializers.SerializerMethodField()
    volume_by_delivery_mechanism = serializers.SerializerMethodField()
    delivery_mechanism = DeliveryMechanismSerializer(read_only=True)
    financial_service_provider = FinancialServiceProviderSerializer(read_only=True)
    approval_process = serializers.SerializerMethodField()
    bank_reconciliation_success = serializers.SerializerMethodField()
    bank_reconciliation_error = serializers.SerializerMethodField()
    can_create_payment_verification_plan = serializers.BooleanField()
    available_payment_records_count = serializers.SerializerMethodField()
    reconciliation_summary = serializers.SerializerMethodField()
    excluded_households = serializers.SerializerMethodField()
    excluded_individuals = serializers.SerializerMethodField()
    total_withdrawn_households_count = serializers.SerializerMethodField()
    unsuccessful_payments_count = serializers.SerializerMethodField()
    can_delete = serializers.BooleanField()
    total_households_count_with_valid_phone_no = serializers.SerializerMethodField()
    steficon_rule = RuleCommitSerializer(read_only=True)
    source_payment_list = FollowUpPaymentListSerializer(read_only=True)
    eligible_payments_count = serializers.SerializerMethodField()
    payment_verification_plans = PaymentVerificationPlanSerializer(many=True, read_only=True)
    payment_verification_summary = PaymentVerificationSummarySerializer(read_only=True)
    closed_by = serializers.SerializerMethodField()
    unore_exchange_rate = serializers.SerializerMethodField()
    unore_exchange_rate_unavailable = serializers.SerializerMethodField()
    payment_plan_purposes = PaymentPlanPurposeSerializer(many=True, read_only=True)

    class Meta(PaymentListListSerializer.Meta):
        fields = PaymentListListSerializer.Meta.fields + (  # type: ignore
            "version",
            "background_action_status",
            "background_action_status_display",
            "start_date",
            "end_date",
            "program_cycle",
            "is_payment_gateway",
            "is_instruction_managed",
            "has_payment_list_export_file",
            "imported_file_name",
            "imported_file_date",
            "payments_conflicts_count",
            "delivery_mechanism",
            "volume_by_delivery_mechanism",
            "exclusion_reason",
            "exclude_household_error",
            "bank_reconciliation_success",
            "bank_reconciliation_error",
            "can_create_payment_verification_plan",
            "available_payment_records_count",
            "reconciliation_summary",
            "excluded_households",
            "excluded_individuals",
            "total_withdrawn_households_count",
            "unsuccessful_payments_count",
            "can_delete",
            "total_households_count_with_valid_phone_no",
            "financial_service_provider",
            "approval_process",
            "total_entitled_quantity_usd",
            "total_entitled_quantity_revised_usd",
            "total_delivered_quantity_usd",
            "total_undelivered_quantity_usd",
            "male_children_count",
            "female_children_count",
            "male_adults_count",
            "female_adults_count",
            "steficon_rule",
            "source_payment_list",
            "exchange_rate",
            "custom_exchange_rate",
            "unore_exchange_rate",
            "unore_exchange_rate_unavailable",
            "eligible_payments_count",
            "payment_verification_plans",
            "payment_verification_summary",
            "admin_url",
            "abort_comment",
            "closure_comment",
            "closed_by",
            "status_date",
            "flat_amount_value",
            "payment_plan_purposes",
        )

    @staticmethod
    def get_closed_by(obj: PaymentList) -> str | None:
        if not obj.closed_by_id:
            return None
        return f"{obj.closed_by.first_name} {obj.closed_by.last_name}"

    def _resolve_unore_exchange_rate(self, obj: PaymentList) -> tuple[float | None, bool]:
        """Fetch the UNORE rate once, returning (rate, unavailable)."""
        if not hasattr(self, "_unore_exchange_rate_cache"):
            rate: float | None = None
            unavailable = False
            if obj.currency:
                try:
                    rate = obj.get_unore_exchange_rate()
                except Exception as e:  # noqa: BLE001
                    # The UNORE exchange rate is fetched from an external API. If that call fails
                    # still load the payment plan instead of 500, and flag it for the UI.
                    logger.warning("Failed to fetch UNORE exchange rate for PaymentList %s: %s", obj.pk, e)
                    unavailable = True
            self._unore_exchange_rate_cache: tuple[float | None, bool] = (rate, unavailable)
        return self._unore_exchange_rate_cache

    def get_unore_exchange_rate(self, obj: PaymentList) -> float | None:
        return self._resolve_unore_exchange_rate(obj)[0]

    def get_unore_exchange_rate_unavailable(self, obj: PaymentList) -> bool:
        return self._resolve_unore_exchange_rate(obj)[1]

    def _payments_summary(self, payment_list: PaymentList) -> dict[str, int]:
        if not hasattr(self, "_payments_summary_cache"):
            self._payments_summary_cache: dict[str, dict[str, int]] = {}
        cache_key = str(payment_list.pk)
        if cache_key not in self._payments_summary_cache:
            self._payments_summary_cache[cache_key] = payment_list.eligible_payments.aggregate(
                available_count=Count(
                    "id",
                    filter=Q(status__in=Payment.ALLOW_CREATE_VERIFICATION, delivered_quantity__gt=0),
                ),
                delivered_fully_count=Count("id", filter=Q(status=Payment.STATUS_DISTRIBUTION_SUCCESS)),
                delivered_partially_count=Count("id", filter=Q(status=Payment.STATUS_DISTRIBUTION_PARTIAL)),
                not_delivered_count=Count("id", filter=Q(status=Payment.STATUS_NOT_DISTRIBUTED)),
                unsuccessful_count=Count("id", filter=Q(status__in=Payment.FAILED_STATUSES)),
                unsuccessful_non_not_delivered_count=Count(
                    "id",
                    filter=Q(status__in=tuple(set(Payment.FAILED_STATUSES) - {Payment.STATUS_NOT_DISTRIBUTED})),
                ),
                pg_xlsx_export_blocking_count=Count(
                    "id",
                    filter=Q(status__in=(Payment.STATUS_PENDING, Payment.STATUS_SENT_TO_PG)),
                ),
                pending_count=Count("id", filter=Q(status=Payment.STATUS_PENDING)),
                sent_to_payment_gateway_count=Count("id", filter=Q(status=Payment.STATUS_SENT_TO_PG)),
                sent_to_fsp_count=Count("id", filter=Q(status=Payment.STATUS_SENT_TO_FSP)),
                error_count=Count("id", filter=Q(status=Payment.STATUS_ERROR)),
                total_count=Count("id"),
                valid_phone_count=Count(
                    "id",
                    filter=~Q(
                        household__head_of_household__phone_no_valid=False,
                        household__head_of_household__phone_no_alternative_valid=False,
                    ),
                ),
            )
        return self._payments_summary_cache[cache_key]

    def get_payments_conflicts_count(self, payment_list: PaymentList) -> int:
        # count conflict only for OPEN PaymentList
        if payment_list.status == PaymentList.Status.OPEN:
            return payment_list.eligible_payments_with_conflicts.filter(payment_list_hard_conflicted=True).count()
        return 0

    def get_available_payment_records_count(self, payment_list: PaymentList) -> int:
        return self._payments_summary(payment_list)["available_count"]

    @extend_schema_field(
        inline_serializer(
            name="PaymentListReconciliationSummary",
            fields={
                "delivered_fully": serializers.IntegerField(),
                "delivered_partially": serializers.IntegerField(),
                "not_delivered": serializers.IntegerField(),
                "unsuccessful": serializers.IntegerField(),
                "pending": serializers.IntegerField(),
                "pending_breakdown": inline_serializer(
                    name="PaymentListPendingBreakdown",
                    fields={
                        "pending": serializers.IntegerField(),
                        "sent_to_payment_gateway": serializers.IntegerField(),
                        "sent_to_fsp": serializers.IntegerField(),
                    },
                ),
                "reconciled": serializers.IntegerField(),
                "number_of_payments": serializers.IntegerField(),
            },
        )
    )
    def get_reconciliation_summary(self, obj: PaymentList) -> dict[str, Any]:
        summary = self._payments_summary(obj)
        pending_breakdown = {
            "pending": summary["pending_count"],
            "sent_to_payment_gateway": summary["sent_to_payment_gateway_count"],
            "sent_to_fsp": summary["sent_to_fsp_count"],
        }
        pending_count = sum(pending_breakdown.values())
        return {
            "delivered_fully": summary["delivered_fully_count"],
            "delivered_partially": summary["delivered_partially_count"],
            "not_delivered": summary["not_delivered_count"],
            "unsuccessful": summary["unsuccessful_non_not_delivered_count"],
            "pending": pending_count,
            "pending_breakdown": pending_breakdown,
            "reconciled": summary["total_count"] - pending_count,
            "number_of_payments": summary["total_count"],
        }

    def get_excluded_households(self, obj: PaymentList) -> dict[str, Any]:
        qs = (
            Household.objects.filter(unicef_id__in=obj.excluded_beneficiaries_ids, program=obj.program_cycle.program)
            if not obj.is_social_worker_program
            else Household.objects.none()
        )
        return HouseholdSmallSerializer(qs, many=True).data

    def get_excluded_individuals(self, obj: PaymentList) -> dict[str, Any]:
        qs = (
            Individual.objects.filter(unicef_id__in=obj.excluded_beneficiaries_ids, program=obj.program_cycle.program)
            if obj.is_social_worker_program
            else Individual.objects.none()
        )
        return IndividualSmallSerializer(qs, many=True).data

    def get_total_withdrawn_households_count(self, obj: PaymentList) -> int:
        follow_up_households = Payment.objects.filter(
            is_follow_up=True,
            parent__source_payment_list=obj,
            parent__program_cycle=obj.program_cycle,
            excluded=False,
            household_id=OuterRef("household_id"),
        ).exclude(parent=obj)
        return obj.eligible_payments.filter(household__withdrawn=True).exclude(Exists(follow_up_households)).count()

    def get_unsuccessful_payments_count(self, obj: PaymentList) -> int:
        return obj.unsuccessful_payments_for_follow_up().count()

    def get_total_households_count_with_valid_phone_no(self, obj: PaymentList) -> int:
        return self._payments_summary(obj)["valid_phone_count"]

    def get_eligible_payments_count(self, obj: PaymentList) -> int:
        return self._payments_summary(obj)["total_count"]

    @extend_schema_field(ApprovalProcessSerializer(many=True))
    def get_approval_process(self, obj: PaymentList) -> list[dict[str, Any]]:
        # A payment list is approved together with its payment plan, or with its Follow-Up Instruction;
        # it shows their approvals.
        owner = obj.follow_up_instruction if obj.follow_up_instruction_id else obj.payment_plan
        if owner is None:
            return []
        return list(ApprovalProcessSerializer(owner.approval_process.all(), many=True, context=self.context).data)

    def get_bank_reconciliation_success(self, obj: PaymentList) -> int:
        summary = self._payments_summary(obj)
        return summary["delivered_fully_count"] + summary["delivered_partially_count"]

    def get_bank_reconciliation_error(self, obj: PaymentList) -> int:
        return self._payments_summary(obj)["error_count"]

    def get_volume_by_delivery_mechanism(self, obj: PaymentList) -> dict[str, Any]:
        return VolumeByDeliveryMechanismSerializer([obj], many=True).data

    def get_payment_verification_plans_count(self, obj: PaymentList) -> int:
        return obj.payment_verification_plans.count()


class PaymentPlanBulkActionSerializer(serializers.Serializer):
    ids = serializers.ListField(child=serializers.CharField())
    action = serializers.ChoiceField(
        choices=[
            (PaymentList.Action.APPROVE.value, PaymentList.Action.APPROVE.label),
            (PaymentList.Action.AUTHORIZE.value, PaymentList.Action.AUTHORIZE.label),
            (PaymentList.Action.REVIEW.value, PaymentList.Action.REVIEW.label),
        ]
    )
    comment = serializers.CharField(max_length=COMMENT_MAX_LENGTH, required=False, allow_blank=True)


class PaymentPlanBulkAuthorizationResultSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    unicef_id = serializers.CharField(allow_null=True)
    name = serializers.CharField()
    program_code = serializers.CharField()
    currency_vision_code = serializers.CharField(allow_null=True)
    custom_exchange_rate = serializers.BooleanField()
    authorization_rate_update = AuthorizationRateUpdateSerializer(allow_null=True)
    authorization_rate_lookup_failed = serializers.BooleanField()


class PaymentPlanBulkAuthorizationResponseSerializer(serializers.Serializer):
    results = PaymentPlanBulkAuthorizationResultSerializer(many=True)


class TargetPopulationDetailSerializer(AdminUrlSerializerMixin, PaymentListListSerializer):
    start_date = UTCDateField(read_only=True, allow_null=True)
    end_date = UTCDateField(read_only=True, allow_null=True)
    background_action_status = serializers.CharField(source="get_background_action_status_display")
    program = ProgramSmallSerializer(read_only=True, source="program_cycle.program")
    program_cycle = ProgramCycleSmallSerializer()
    rules = TargetingCriteriaRuleSerializer(many=True, read_only=True)
    steficon_rule_targeting = RuleCommitSerializer(read_only=True)
    delivery_mechanism = DeliveryMechanismSerializer(read_only=True)
    financial_service_provider = FinancialServiceProviderSerializer(read_only=True)
    failed_wallet_validation_collectors_ids = serializers.SerializerMethodField()
    screen_beneficiary = serializers.BooleanField(source="program_cycle.program.screen_beneficiary", read_only=True)
    payment_plan_purposes = PaymentPlanPurposeSerializer(many=True, read_only=True)
    is_purposes_editable = serializers.SerializerMethodField()
    payment_plan = PaymentPlanSmallSerializer(read_only=True, allow_null=True)

    class Meta(PaymentListListSerializer.Meta):
        fields = PaymentListListSerializer.Meta.fields + (  # type: ignore
            "background_action_status",
            "status",
            "start_date",
            "end_date",
            "program",
            "program_cycle",
            "exclusion_reason",
            "male_children_count",
            "female_children_count",
            "male_adults_count",
            "female_adults_count",
            "rules",
            "steficon_rule_targeting",
            "vulnerability_score_min",
            "vulnerability_score_max",
            "delivery_mechanism",
            "financial_service_provider",
            "failed_wallet_validation_collectors_ids",
            "version",
            "admin_url",
            "screen_beneficiary",
            "flag_exclude_if_on_sanction_list",
            "flag_exclude_if_active_adjudication_ticket",
            "build_status",
            "payment_plan_purposes",
            "is_purposes_editable",
            "payment_plan",
        )

    @staticmethod
    def get_is_purposes_editable(obj: PaymentList) -> bool:
        return not PaymentList.objects.filter(
            program_cycle=obj.program_cycle,
            created_at__gt=obj.created_at,
        ).exists()

    @staticmethod
    def get_failed_wallet_validation_collectors_ids(obj: PaymentList) -> list[str | None]:
        fsp = getattr(obj, "financial_service_provider", None)
        dm = getattr(obj, "delivery_mechanism", None)
        if not fsp or not dm:
            return []
        return list(
            obj.payment_items.select_related("collector")
            .filter(
                has_valid_wallet=False,
            )
            .values_list("collector__unicef_id", flat=True)
        )

    @staticmethod
    def get_status_display(obj: PaymentList) -> str:
        return obj.get_status_display().upper() if obj.status in PaymentList.PRE_PAYMENT_LIST_STATUSES else "ASSIGNED"


class PaymentVerificationDetailsSerializer(AdminUrlSerializerMixin, serializers.ModelSerializer):
    payment_verification_plan_unicef_id = serializers.CharField(source="payment_verification_plan.unicef_id")
    verification_channel = serializers.CharField(source="payment_verification_plan.verification_channel")

    class Meta:
        model = PaymentVerification
        fields = (
            "id",
            "received_amount",
            "status",
            "payment_verification_plan_unicef_id",
            "verification_channel",
            "admin_url",
            "version",
            "is_manually_editable",
        )


# Served from /api/rest/choices/payments/ - keys must not depend on the business area.
class PaymentChoicesSerializer(serializers.Serializer):
    status_choices = serializers.SerializerMethodField()

    def get_status_choices(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"name": label, "value": value} for value, label in Payment.STATUS_CHOICE]


class PaymentRowSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(read_only=True)
    parent_id = serializers.UUIDField(read_only=True)
    parent_unicef_id = serializers.CharField(source="parent.unicef_id")
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)
    household_id = serializers.UUIDField(read_only=True)
    collector_id = serializers.UUIDField(read_only=True)
    household_unicef_id = serializers.CharField(source="household.unicef_id")
    household_size = serializers.IntegerField(source="household.size")
    household_status = serializers.SerializerMethodField()
    hoh_id = serializers.SerializerMethodField()
    hoh_unicef_id = serializers.SerializerMethodField()
    hoh_full_name = serializers.SerializerMethodField()
    hoh_phone_no = serializers.SerializerMethodField()
    hoh_phone_no_alternative = serializers.SerializerMethodField()
    collector_phone_no = serializers.SerializerMethodField()
    collector_phone_no_alt = serializers.SerializerMethodField()
    snapshot_collector_full_name = serializers.SerializerMethodField(help_text="Get from Household Snapshot")
    snapshot_alternate_collector_full_name = serializers.SerializerMethodField(
        help_text="Get from Snapshot Alternate Collector Full Name"
    )
    snapshot_collector_full_name_latin = serializers.SerializerMethodField(
        help_text="Get from Household Snapshot Latin Name"
    )
    snapshot_alternate_collector_full_name_latin = serializers.SerializerMethodField(
        help_text="Get from Snapshot Alternate Collector Full Name Latin"
    )
    snapshot_alternate_collector_id = serializers.SerializerMethodField(
        help_text="Get from Snapshot Alternate Collector ID"
    )
    fsp_name = serializers.SerializerMethodField()
    fsp_auth_code = serializers.SerializerMethodField()
    verification = serializers.SerializerMethodField()
    payment_list_hard_conflicted = serializers.SerializerMethodField()
    payment_list_hard_conflicted_data = serializers.SerializerMethodField()
    payment_list_soft_conflicted = serializers.SerializerMethodField()
    payment_list_soft_conflicted_data = serializers.SerializerMethodField()
    people_individual = IndividualListSerializer(read_only=True)
    program_name = serializers.CharField(source="parent.program.name")
    program_code = serializers.CharField(source="parent.program.code")
    payment_list_cycle = serializers.CharField(source="parent.program_cycle.title", read_only=True)
    payment_plan = serializers.CharField(source="parent.payment_plan.name", read_only=True, allow_null=True)
    payment_plan_purposes = serializers.SerializerMethodField()
    delivery_date = UTCDateField(read_only=True, allow_null=True)

    status_display = serializers.CharField(
        source="get_status_display",  # <- metoda modelu
        read_only=True,
    )
    collector_type_display = serializers.CharField(
        source="get_collector_type_display",
        read_only=True,
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._fsp_auth_code_cache: dict[int, bool] = {}

    class Meta:
        model = Payment
        fields: tuple[str, ...] = (
            "id",
            "unicef_id",
            "parent_id",
            "parent_unicef_id",
            "household_id",
            "household_unicef_id",
            "household_size",
            "household_admin2",
            "household_status",
            "hoh_phone_no",
            "hoh_phone_no_alternative",
            "snapshot_collector_full_name",
            "snapshot_alternate_collector_full_name",
            "snapshot_collector_full_name_latin",
            "snapshot_alternate_collector_full_name_latin",
            "snapshot_alternate_collector_id",
            "fsp_name",
            "entitlement_quantity",
            "entitlement_quantity_usd",
            "delivered_quantity",
            "delivered_quantity_usd",
            "delivery_date",
            "delivery_type",
            "status",
            "status_display",
            "currency",
            "currency_vision_code",
            "fsp_auth_code",
            "hoh_id",
            "hoh_unicef_id",
            "hoh_full_name",
            "collector_id",
            "collector_phone_no",
            "collector_phone_no_alt",
            "verification",
            "payment_list_hard_conflicted",
            "payment_list_hard_conflicted_data",
            "payment_list_soft_conflicted",
            "payment_list_soft_conflicted_data",
            "people_individual",
            "program_name",
            "program_code",
            "collector_type_display",
            "payment_list_cycle",
            "payment_plan",
            "payment_plan_purposes",
        )

    @classmethod
    def get_collector_field(cls, payment: "Payment", field_name: str, collector_type: str | None = None) -> dict | None:
        """Return primary_collector or alternate_collector field value or None.

        return data based on collector_type or payment.collector_type.
        """
        household_snapshot = getattr(payment, "household_snapshot", None)
        if not household_snapshot:
            return None

        data = household_snapshot.snapshot_data or {}

        if collector_type:
            # based on arg 'collector_type'
            collector = f"{collector_type}_collector".lower()
        else:
            # based on payment.collector_type
            collector = f"{payment.collector_type}_collector".lower()

        collector_data = data.get(collector) or None
        if not isinstance(collector_data, dict):
            return None
        return collector_data.get(field_name)

    def get_snapshot_collector_full_name(self, obj: Payment) -> Any:
        return PaymentRowSerializer.get_collector_field(
            obj,
            "full_name",
        )

    def get_snapshot_alternate_collector_full_name(self, obj: Payment) -> Any:
        return PaymentRowSerializer.get_collector_field(obj, "full_name", ROLE_ALTERNATE)

    def get_snapshot_collector_full_name_latin(self, obj: Payment) -> Any:
        return PaymentRowSerializer.get_collector_field(obj, "full_name_latin")

    def get_snapshot_alternate_collector_full_name_latin(self, obj: Payment) -> Any:
        return PaymentRowSerializer.get_collector_field(obj, "full_name_latin", ROLE_ALTERNATE)

    def get_snapshot_alternate_collector_id(self, obj: Payment) -> Any:
        return PaymentRowSerializer.get_collector_field(obj, "id", ROLE_ALTERNATE)

    def get_fsp_name(self, obj: Payment) -> str:
        return obj.financial_service_provider.name if obj.financial_service_provider else ""

    def get_fsp_auth_code(self, obj: Payment) -> str:
        if not self._can_view_fsp_auth_code(obj.program):
            return ""
        return obj.fsp_auth_code or ""

    def _can_view_fsp_auth_code(self, program: Program) -> bool:
        program_id = program.id
        if program_id not in self._fsp_auth_code_cache:
            request = self.context.get("request")
            can_view = bool(request) and bool(request.user.has_perm(Permissions.PM_VIEW_FSP_AUTH_CODE.value, program))
            self._fsp_auth_code_cache[program_id] = can_view
        return self._fsp_auth_code_cache[program_id]

    @extend_schema_field(PaymentVerificationDetailsSerializer)
    def get_verification(self, obj: Payment) -> dict[str, Any]:
        # TODO: only one Verification per Payment?
        return PaymentVerificationDetailsSerializer(obj.payment_verifications.first()).data

    def get_household_status(self, obj: Payment) -> str:
        return STATUS_ACTIVE if not obj.household.withdrawn else STATUS_INACTIVE

    def get_payment_list_hard_conflicted(self, obj: Payment) -> bool:
        return obj.parent.status == PaymentList.Status.OPEN and getattr(obj, "payment_list_hard_conflicted", False)

    def get_payment_list_soft_conflicted(self, obj: Payment) -> bool:
        return obj.parent.status == PaymentList.Status.OPEN and getattr(obj, "payment_list_soft_conflicted", False)

    def get_payment_list_hard_conflicted_data(self, obj: Payment) -> list[Any]:
        if obj.parent.status != PaymentList.Status.OPEN:
            return []
        conflicts_data = getattr(obj, "payment_list_hard_conflicted_data", [])
        return [json.loads(conflict) for conflict in conflicts_data]

    def get_payment_list_soft_conflicted_data(self, obj: Payment) -> list[Any]:
        if obj.parent.status != PaymentList.Status.OPEN:
            return []
        conflicts_data = getattr(obj, "payment_list_soft_conflicted_data", [])
        return [json.loads(conflict) for conflict in conflicts_data]

    def _safe_get(self, obj: Payment, path: str, default: Any = None) -> Any:
        cur: Any = obj
        for attr in path.split("."):
            if cur is None:
                return default
            cur = getattr(cur, attr, None)
        return cur

    def get_hoh_id(self, obj: Payment) -> Any:
        return self._safe_get(obj, "head_of_household.id")

    def get_hoh_unicef_id(self, obj: Payment) -> Any:
        return self._safe_get(obj, "head_of_household.unicef_id")

    def get_hoh_full_name(self, obj: Payment) -> Any:
        return self._safe_get(obj, "head_of_household.full_name")

    def get_hoh_phone_no(self, obj: Payment) -> str:
        return str(self._safe_get(obj, "head_of_household.phone_no"))

    def get_hoh_phone_no_alternative(self, obj: Payment) -> str:
        return str(self._safe_get(obj, "head_of_household.phone_no_alternative"))

    def get_collector_phone_no(self, obj: Payment) -> str:
        return str(self._safe_get(obj, "collector.phone_no"))

    def get_collector_phone_no_alt(self, obj: Payment) -> str:
        return str(self._safe_get(obj, "collector.phone_no_alternative"))

    def get_payment_plan_purposes(self, obj: Payment) -> list[str]:
        # Sorted in Python so the parent__payment_plan_purposes prefetch is not discarded.
        return sorted(purpose.name for purpose in obj.parent.payment_plan_purposes.all())


class NotEligiblePaymentRowSerializer(PaymentRowSerializer):
    class Meta(PaymentRowSerializer.Meta):
        fields = PaymentRowSerializer.Meta.fields + (
            "conflicted",
            "excluded",
            "has_valid_wallet",
        )


class PaymentDetailParentSerializer(serializers.ModelSerializer):
    delivery_mechanism = DeliveryMechanismSerializer(read_only=True)
    is_payment_gateway = serializers.BooleanField(read_only=True)
    payment_verification_plans = PaymentVerificationPlanSerializer(many=True, read_only=True)

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
            "name",
            "status",
            "plan_type",
            "is_payment_gateway",
            "delivery_mechanism",
            "payment_verification_plans",
        )


class PaymentDetailSerializer(AdminUrlSerializerMixin, PaymentRowSerializer):
    parent = PaymentDetailParentSerializer()
    source_payment = PaymentRowSerializer()
    household = HouseholdDetailSerializer()
    delivery_mechanism = DeliveryMechanismSerializer(source="parent.delivery_mechanism")
    collector = IndividualDetailSerializer()
    snapshot_collector_account_data = serializers.SerializerMethodField()
    extra_fields = serializers.SerializerMethodField()
    fsp_extra_fields = serializers.SerializerMethodField()

    class Meta(PaymentRowSerializer.Meta):
        fields = PaymentRowSerializer.Meta.fields + (
            "parent",
            "admin_url",
            "source_payment",
            "household",
            "delivery_mechanism",
            "collector",
            "reason_for_unsuccessful_payment",
            "additional_document_number",
            "additional_document_type",
            "additional_collector_name",
            "transaction_reference_id",
            "snapshot_collector_account_data",
            "extra_fields",
            "fsp_extra_fields",
            "sent_to_fsp_date",
        )

    def get_snapshot_collector_account_data(self, obj: Payment) -> dict | None:
        return PaymentRowSerializer.get_collector_field(obj, "account_data")

    @extend_schema_field(serializers.DictField())
    def get_extra_fields(self, obj: Payment) -> dict[str, object]:
        return obj.extra_fields

    @extend_schema_field(serializers.DictField())
    def get_fsp_extra_fields(self, obj: Payment) -> dict[str, object]:
        return obj.fsp_extra_fields


class PaymentListSmallSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentList
        fields = (
            "id",
            "unicef_id",
        )


class PaymentSmallSerializer(serializers.ModelSerializer):
    verification = serializers.SerializerMethodField()
    parent = PaymentListSmallSerializer(read_only=True)

    class Meta:
        model = Payment
        fields = (
            "id",
            "unicef_id",
            "entitlement_quantity",
            "delivered_quantity",
            "parent",
            "verification",
        )

    def get_verification(self, obj: Payment) -> str | None:
        verification = obj.payment_verifications.first()
        return getattr(verification, "id", None)


class FullListSerializer(serializers.Serializer):
    excluded_admin_areas = serializers.ListField(child=serializers.CharField())


class AgeSerializer(serializers.Serializer):
    min = serializers.IntegerField()
    max = serializers.IntegerField()


class RandomSamplingSerializer(serializers.Serializer):
    confidence_interval = serializers.FloatField()
    margin_of_error = serializers.FloatField()
    excluded_admin_areas = serializers.ListField(child=serializers.CharField())
    age = AgeSerializer(allow_null=True)
    sex = serializers.CharField(allow_null=True)


class RapidProSerializer(serializers.Serializer):
    flow_id = serializers.CharField()


class PaymentVerificationPlanCreateSerializer(serializers.Serializer):
    sampling = serializers.CharField()
    verification_channel = serializers.CharField()
    full_list_arguments = FullListSerializer(allow_null=True)
    random_sampling_arguments = RandomSamplingSerializer(allow_null=True)
    rapid_pro_arguments = RapidProSerializer(allow_null=True)


class PaymentVerificationSampleSizeSerializer(serializers.Serializer):
    number_of_recipients = serializers.IntegerField(read_only=True)
    sample_size = serializers.IntegerField(read_only=True)


class PaymentVerificationPlanActivateSerializer(serializers.Serializer):
    version = serializers.IntegerField(required=False)


class PaymentVerificationPlanImportSerializer(serializers.Serializer):
    file = serializers.FileField(use_url=False)
    version = serializers.IntegerField(required=False)

    def validate_file(self, file: UploadedFile) -> UploadedFile:
        allowed_extensions = ["xlsx"]
        extension = file.name.split(".")[-1].lower()
        if extension not in allowed_extensions:
            raise serializers.ValidationError(f"Unsupported file type ({extension}).")
        return file


class PaymentVerificationUpdateSerializer(serializers.Serializer):
    received_amount = serializers.FloatField(required=False)
    received = serializers.BooleanField()
    version = serializers.IntegerField(required=False)


class PendingPaymentSerializer(serializers.ModelSerializer):
    household_unicef_id = serializers.CharField(source="household.unicef_id")
    head_of_household = serializers.SerializerMethodField()
    household_size = serializers.IntegerField(source="household.size")
    household_id = serializers.CharField(source="household.id")

    class Meta:
        model = Payment
        fields = (
            "id",
            "household_id",
            "household_unicef_id",
            "head_of_household",
            "household_size",
            "household_admin2",
            "vulnerability_score",
        )

    def get_head_of_household(self, obj: Payment) -> Any:
        return IndividualIdNameSerializer(obj.head_of_household).data if obj.head_of_household else None


class TargetPopulationCreateSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(read_only=True)
    name = serializers.CharField()
    program_cycle_id = serializers.UUIDField()
    rules = TargetingCriteriaRuleSerializer(many=True)
    excluded_ids = serializers.CharField(required=False, allow_blank=True)
    exclusion_reason = serializers.CharField(required=False, allow_blank=True)
    payment_plan_id = serializers.UUIDField()
    delivery_mechanism_code = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    vulnerability_score_min = serializers.DecimalField(required=False, max_digits=6, decimal_places=3)
    vulnerability_score_max = serializers.DecimalField(required=False, max_digits=6, decimal_places=3)
    version = serializers.IntegerField(required=False, read_only=True)
    flag_exclude_if_on_sanction_list = serializers.BooleanField()
    flag_exclude_if_active_adjudication_ticket = serializers.BooleanField()
    payment_plan_purposes = serializers.PrimaryKeyRelatedField(
        queryset=PaymentPlanPurpose.objects.all(),
        many=True,
    )

    class Meta:
        model = PaymentList
        fields = (
            "id",
            "version",
            "name",
            "program_cycle_id",
            "payment_plan_id",
            "rules",
            "excluded_ids",
            "exclusion_reason",
            "delivery_mechanism_code",
            "vulnerability_score_min",
            "vulnerability_score_max",
            "flag_exclude_if_on_sanction_list",
            "flag_exclude_if_active_adjudication_ticket",
            "payment_plan_purposes",
        )

    def validate_payment_plan_purposes(self, purposes: list) -> list:
        if not purposes:
            raise serializers.ValidationError("At least one Payment Plan Purpose is required.")
        submitted_ids = {p.pk for p in purposes}
        if self.get_program().payment_plan_purposes.filter(id__in=submitted_ids).count() != len(submitted_ids):
            raise serializers.ValidationError("All purposes must be assigned to the payment list's program.")
        return purposes

    def validate(self, data: dict) -> dict:
        if "payment_plan_purposes" in data and self.instance:
            is_latest = not PaymentList.objects.filter(
                program_cycle=self.instance.program_cycle,
                created_at__gt=self.instance.created_at,
            ).exists()
            if not is_latest:
                raise serializers.ValidationError(
                    {"payment_plan_purposes": "Purposes can only be edited on the latest plan in a cycle."}
                )
        return data

    def get_program(self) -> Program:
        request = self.context["request"]
        business_area_slug = request.parser_context["kwargs"]["business_area_slug"]
        program_code = request.parser_context["kwargs"]["program_code"]
        return get_object_or_404(Program, business_area__slug=business_area_slug, code=program_code)

    @transaction.atomic
    def create(self, data: dict) -> PaymentList:
        request = self.context["request"]
        program = self.get_program()
        data["program"] = program
        data["created_by"] = request.user

        payment_list = PaymentListService.create(input_data=data, user=request.user, program=program)
        log_create(
            mapping=PaymentList.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=str(program.pk),
            new_object=payment_list,
        )
        return payment_list

    @transaction.atomic
    def update(self, payment_list: PaymentList, validated_data: dict) -> PaymentList:
        request = self.context["request"]
        check_concurrency_version_in_mutation(validated_data.get("version"), payment_list)
        old_payment_list = copy_model_object(payment_list)
        payment_list = PaymentListService(payment_list=payment_list).update(input_data=validated_data)
        log_create(
            mapping=PaymentList.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=payment_list.program.pk,
            old_object=old_payment_list,
            new_object=payment_list,
        )
        return payment_list


class TargetPopulationCopySerializer(serializers.Serializer):
    name = serializers.CharField()
    target_population_id = serializers.CharField()
    program_cycle_id = serializers.CharField()
    payment_plan_id = serializers.UUIDField()
    payment_plan_purposes = serializers.PrimaryKeyRelatedField(
        queryset=PaymentPlanPurpose.objects.all(),
        many=True,
    )

    def validate_payment_plan_purposes(self, purposes: list) -> list:
        if not purposes:
            raise serializers.ValidationError("At least one Payment Plan Purpose is required.")
        submitted_ids = {p.pk for p in purposes}
        request = self.context["request"]
        business_area_slug = request.parser_context["kwargs"]["business_area_slug"]
        program_code = request.parser_context["kwargs"]["program_code"]
        program = get_object_or_404(Program, business_area__slug=business_area_slug, code=program_code)
        if program.payment_plan_purposes.filter(id__in=submitted_ids).count() != len(submitted_ids):
            raise serializers.ValidationError("All purposes must be assigned to the payment list's program.")
        return purposes


class ApplyEngineFormulaSerializer(serializers.Serializer):
    engine_formula_rule_id = serializers.CharField()
    version = serializers.IntegerField(required=False)


class ApplyFlatAmountEntitlementSerializer(serializers.Serializer):
    flat_amount_value = serializers.DecimalField(max_digits=15, decimal_places=2, required=True)
    version = serializers.IntegerField(required=False)


class ApplyCustomExchangeRateSerializer(serializers.Serializer):
    unore_exchange_rate = serializers.DecimalField(
        max_digits=15, decimal_places=8, min_value=Decimal("0.00000001"), required=False
    )
    custom_exchange_rate = serializers.DecimalField(
        max_digits=15, decimal_places=8, min_value=Decimal("0.00000001"), required=False
    )
    version = serializers.IntegerField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if ("unore_exchange_rate" in attrs) == ("custom_exchange_rate" in attrs):
            raise serializers.ValidationError(
                {api_settings.NON_FIELD_ERRORS_KEY: ["Choose UNORE or provide a positive custom exchange rate."]}
            )
        return attrs


class FspChoiceSerializer(serializers.ModelSerializer):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = FinancialServiceProvider
        fields = ("id", "name")


class FspChoicesSerializer(serializers.Serializer):
    delivery_mechanism = DeliveryMechanismSerializer()
    fsps = FspChoiceSerializer(many=True)


class FinancialInstitutionChoiceSerializer(serializers.ModelSerializer):
    value = serializers.IntegerField(source="id")

    class Meta:
        model = FinancialInstitution
        fields = ("name", "value")


class FSPXlsxTemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = FinancialServiceProviderXlsxTemplate
        fields = (
            "id",
            "name",
        )


class AssignFundsCommitmentsSerializer(serializers.Serializer):
    funds_commitment_numbers = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=False,
    )


class PaymentPlanAbortSerializer(serializers.Serializer):
    abort_comment = serializers.CharField(max_length=COMMENT_MAX_LENGTH, required=False)


class PaymentPlanCloseSerializer(serializers.Serializer):
    closure_comment = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class PaymentPlanListSerializer(serializers.ModelSerializer):
    cycle = ProgramCycleSmallSerializer()
    financial_service_provider = FinancialServiceProviderSerializer(read_only=True, allow_null=True)
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)
    source_payment_plan = PaymentPlanSmallSerializer(read_only=True, allow_null=True)

    class Meta:
        model = PaymentPlan
        fields = [
            "id",
            "unicef_id",
            "name",
            "cycle",
            "status",
            "plan_type",
            "source_payment_plan",
            "financial_service_provider",
            "currency",
            "currency_vision_code",
            "dispersion_start_date",
            "dispersion_end_date",
            "created_at",
        ]


class PaymentPlanManagerialSerializer(AdminUrlSerializerMixin, serializers.ModelSerializer):
    """Row of the managerial console: the payment plan with its programme, totals and the last approval step."""

    status_display = serializers.CharField(source="get_status_display")
    program = serializers.CharField(source="cycle.program.name")
    program_id = serializers.UUIDField(source="cycle.program.id")
    program_code = serializers.CharField(source="cycle.program.code")
    cycle_title = serializers.CharField(source="cycle.title")
    financial_service_provider = serializers.CharField(
        source="financial_service_provider.name", read_only=True, allow_null=True
    )
    currency = serializers.SlugRelatedField(slug_field="code", read_only=True, allow_null=True)
    currency_vision_code = serializers.CharField(source="currency.vision_code", read_only=True, allow_null=True)
    payment_lists_count = serializers.IntegerField(read_only=True)
    total_households_count = serializers.IntegerField(source="households_total", read_only=True)
    total_entitled_quantity_usd = serializers.DecimalField(
        source="entitled_usd_total", max_digits=15, decimal_places=2, read_only=True
    )
    last_approval_process_date = serializers.DateTimeField(read_only=True)
    last_approval_process_by = serializers.SerializerMethodField()
    vision_managed = serializers.SerializerMethodField()
    has_payments_reconciliation_overdue = serializers.BooleanField(read_only=True)
    reconciliation_window_in_days = serializers.IntegerField(
        source="cycle.program.reconciliation_window_in_days", read_only=True
    )

    class Meta:
        model = PaymentPlan
        fields = (
            "id",
            "unicef_id",
            "name",
            "status",
            "status_display",
            "program",
            "program_id",
            "program_code",
            "cycle_title",
            "financial_service_provider",
            "currency",
            "currency_vision_code",
            "payment_lists_count",
            "total_households_count",
            "total_entitled_quantity_usd",
            "last_approval_process_date",
            "last_approval_process_by",
            "vision_managed",
            "has_payments_reconciliation_overdue",
            "reconciliation_window_in_days",
            "admin_url",
        )

    @staticmethod
    def get_last_approval_process_by(obj: PaymentPlan) -> str | None:
        return str(obj.last_approval_process_by) if obj.last_approval_process_by else None

    @cached_property
    def vision_integration_active(self) -> bool:
        return flag_state("VISION_INTEGRATION_ACTIVE")

    def get_vision_managed(self, obj: PaymentPlan) -> bool:
        return obj.calculate_vision_managed(
            vision_integration_active=self.vision_integration_active,
            has_payment_lists=obj.payment_lists_count > 0,
        )


class PaymentPlanConfigurationMixin(serializers.Serializer):
    financial_service_provider = ScopedRelatedField(
        queryset=FinancialServiceProvider.objects.all(),
        scope="business_area",
        scope_path="allowed_business_areas",
        required=False,
        allow_null=True,
    )


class PaymentPlanCreateSerializer(PaymentPlanConfigurationMixin, serializers.ModelSerializer):
    cycle = ScopedRelatedField(queryset=ProgramCycle.objects.all(), scope="program")
    currency = CurrencySlugRelatedField(
        on_unchanged_code=OnUnchangedCode.ALWAYS_ACTIVE, required=False, allow_null=True
    )

    class Meta:
        model = PaymentPlan
        fields = [
            "id",
            "unicef_id",
            "name",
            "cycle",
            "financial_service_provider",
            "currency",
            "dispersion_start_date",
            "dispersion_end_date",
        ]
        read_only_fields = ["id", "unicef_id"]
        validators = []

    def validate(self, attrs: dict) -> dict:
        name = attrs["name"]
        cycle = attrs["cycle"]
        if PaymentPlan.objects.filter(cycle=cycle, name=name).exists():
            raise serializers.ValidationError({"name": f"A payment plan named '{name}' already exists in this cycle."})
        PaymentPlanService.validate_dispersion_dates(
            attrs.get("dispersion_start_date"), attrs.get("dispersion_end_date")
        )
        return attrs


class PaymentPlanUpdateSerializer(PaymentPlanConfigurationMixin, serializers.ModelSerializer):
    currency = CurrencySlugRelatedField(
        on_unchanged_code=OnUnchangedCode.KEEP_CURRENT_ROW, required=False, allow_null=True
    )
    version = serializers.IntegerField(required=False, write_only=True)

    class Meta:
        model = PaymentPlan
        fields = [
            "id",
            "unicef_id",
            "name",
            "financial_service_provider",
            "currency",
            "dispersion_start_date",
            "dispersion_end_date",
            "version",
        ]
        read_only_fields = ["id", "unicef_id"]

    def validate_name(self, value: str) -> str:
        qs = PaymentPlan.objects.filter(cycle=self.instance.cycle, name=value).exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(f"A payment plan named '{value}' already exists in this cycle.")
        return value

    def update(self, instance: PaymentPlan, validated_data: dict) -> PaymentPlan:
        check_concurrency_version_in_mutation(validated_data.pop("version", None), instance)
        had_exchange_rate = instance.exchange_rate is not None
        currency_changed = "currency" in validated_data and validated_data["currency"] != instance.currency
        dates_changed = (
            "dispersion_start_date" in validated_data
            and validated_data["dispersion_start_date"] != instance.dispersion_start_date
        ) or (
            "dispersion_end_date" in validated_data
            and validated_data["dispersion_end_date"] != instance.dispersion_end_date
        )
        service = PaymentPlanService(instance)
        if "financial_service_provider" in validated_data:
            service.assign_financial_service_provider(validated_data.pop("financial_service_provider"))
        if "currency" in validated_data:
            service.assign_currency(validated_data.pop("currency"))
        if "dispersion_start_date" in validated_data or "dispersion_end_date" in validated_data:
            service.assign_dispersion_dates(
                validated_data.pop("dispersion_start_date", instance.dispersion_start_date),
                validated_data.pop("dispersion_end_date", instance.dispersion_end_date),
            )
        payment_plan = super().update(instance, validated_data)
        if (
            had_exchange_rate
            and not currency_changed
            and payment_plan.currency_id
            and dates_changed
            and not payment_plan.custom_exchange_rate
            and payment_plan.payment_lists.exists()
        ):
            if not payment_plan.can_start_background_action:
                raise serializers.ValidationError(
                    "Wait for the current payment plan action to finish before changing the rate"
                )
            payment_plan = cast("PaymentPlan", recalculate_owner_exchange_rate_async_task(payment_plan))
        return payment_plan


class PaymentPlanDetailSerializer(OwnerExchangeRateSerializerMixin, AdminUrlSerializerMixin, PaymentPlanListSerializer):
    exchange_rate = serializers.DecimalField(max_digits=15, decimal_places=8, allow_null=True, read_only=True)
    custom_exchange_rate = serializers.BooleanField(read_only=True)
    vision_managed = serializers.BooleanField(read_only=True)
    has_verification = serializers.BooleanField(read_only=True)
    closure_summary = serializers.SerializerMethodField()
    vision = serializers.SerializerMethodField()
    funds_commitments = serializers.SerializerMethodField()
    available_funds_commitments = serializers.SerializerMethodField()
    can_assign_funds_commitments = serializers.BooleanField(read_only=True)
    approval_process = ApprovalProcessSerializer(read_only=True, many=True)
    supporting_documents = PaymentPlanSupportingDocumentSerializer(many=True, read_only=True, source="documents")
    closed_by = serializers.SerializerMethodField()
    total_entitled_quantity_usd = serializers.SerializerMethodField()
    total_delivered_quantity_usd = serializers.SerializerMethodField()
    total_undelivered_quantity_usd = serializers.SerializerMethodField()
    payment_lists_count = serializers.SerializerMethodField()
    can_send_to_payment_gateway = serializers.SerializerMethodField()
    export_file_delivery = serializers.SerializerMethodField()
    export_file_has_password = serializers.SerializerMethodField()
    delivery_import_file = serializers.SerializerMethodField()
    export_pdf_file_summary = serializers.SerializerMethodField()
    can_export = serializers.SerializerMethodField()
    can_regenerate_export = serializers.SerializerMethodField()
    linked_payment_plans = PaymentPlanLinkedSerializer(read_only=True, many=True)
    can_split = serializers.BooleanField(read_only=True)
    split_choices = serializers.SerializerMethodField()
    can_create_follow_up = serializers.SerializerMethodField()
    can_create_top_up = serializers.SerializerMethodField()
    can_create_top_up_amendment = serializers.SerializerMethodField()

    class Meta(PaymentPlanListSerializer.Meta):
        fields = PaymentPlanListSerializer.Meta.fields + [
            "vision_managed",
            "has_verification",
            "closure_summary",
            "exchange_rate",
            "authorization_rate_update",
            "authorization_rate_lookup_failed",
            "custom_exchange_rate",
            "unore_exchange_rate",
            "unore_exchange_rate_unavailable",
            "version",
            "vision",
            "funds_commitments",
            "available_funds_commitments",
            "can_assign_funds_commitments",
            "admin_url",
            "background_action_status",
            "approval_process",
            "supporting_documents",
            "abort_comment",
            "closure_comment",
            "closed_by",
            "status_date",
            "total_entitled_quantity_usd",
            "total_delivered_quantity_usd",
            "total_undelivered_quantity_usd",
            "payment_lists_count",
            "can_send_to_payment_gateway",
            "export_file_delivery",
            "export_file_has_password",
            "delivery_import_file",
            "export_pdf_file_summary",
            "can_export",
            "can_regenerate_export",
            "linked_payment_plans",
            "can_split",
            "split_choices",
            "can_create_follow_up",
            "can_create_top_up",
            "can_create_top_up_amendment",
        ]

    @extend_schema_field(VisionStateSerializer)
    def get_vision(self, obj: PaymentPlan) -> dict[str, Any]:
        data = obj.vision_data
        return {
            "status": obj.vision_status,
            "vision_id": data.get("vision_id"),
            "fc_numbers": data.get("fc_numbers", []),
            "error_code": data.get("error_code"),
        }

    @extend_schema_field(FundsCommitmentSerializer(many=True))
    def get_funds_commitments(self, obj: PaymentPlan) -> list[dict[str, Any]]:
        headers = (
            obj.funds_commitment_source_payment_plan.funds_commitment_headers.with_derived_fields().prefetch_related(
                Prefetch("funds_commitment_items", queryset=FundsCommitmentItem.objects.select_related("office"))
            )
        )
        return [dict(FundsCommitmentSerializer(header).data) for header in headers]

    @extend_schema_field(FundsCommitmentSerializer(many=True))
    def get_available_funds_commitments(self, obj: PaymentPlan) -> list[dict[str, Any]]:
        if not obj.can_assign_funds_commitments:
            return []
        headers = (
            FundsCommitmentHeader.objects.with_derived_fields()
            .filter(funds_commitment_items__office_id=obj.cycle.program.business_area_id)
            .distinct()
            .prefetch_related(
                Prefetch("funds_commitment_items", queryset=FundsCommitmentItem.objects.select_related("office"))
            )
        )
        return [dict(FundsCommitmentSerializer(header).data) for header in headers]

    @staticmethod
    def get_split_choices(obj: PaymentPlan) -> list[dict[str, Any]]:
        return to_choice_object(PaymentListSplit.SplitType.choices)

    @staticmethod
    def get_can_create_follow_up(obj: PaymentPlan) -> bool:
        return obj.has_payment_lists_qualifying_for_linked_payment_plan(PaymentList.PlanType.FOLLOW_UP)

    @staticmethod
    def get_can_create_top_up(obj: PaymentPlan) -> bool:
        return obj.has_payment_lists_qualifying_for_linked_payment_plan(PaymentList.PlanType.TOP_UP)

    @staticmethod
    def get_can_create_top_up_amendment(obj: PaymentPlan) -> bool:
        return obj.has_payment_lists_qualifying_for_linked_payment_plan(PaymentList.PlanType.TOP_UP_AMENDMENT)

    @staticmethod
    def get_closed_by(obj: PaymentPlan) -> str | None:
        return f"{obj.closed_by.first_name} {obj.closed_by.last_name}" if obj.closed_by_id else None

    @staticmethod
    def get_export_file_delivery(obj: PaymentPlan) -> str | None:
        if obj.export_file_delivery_id is None:
            return None
        return reverse("download-payment-plan-xlsx", args=[str(obj.id)])

    @staticmethod
    def get_export_file_has_password(obj: PaymentPlan) -> bool:
        return obj.export_file_delivery_id is not None and obj.export_file_delivery.password is not None

    @staticmethod
    def get_can_export(obj: PaymentPlan) -> bool:
        return obj.can_export

    @staticmethod
    def get_can_regenerate_export(obj: PaymentPlan) -> bool:
        return obj.can_regenerate_export

    @extend_schema_field(
        inline_serializer(
            name="PaymentPlanClosureSummary",
            fields={
                "total_households_count": serializers.IntegerField(),
                "total_individuals_count": serializers.IntegerField(),
                "number_of_payments": serializers.IntegerField(),
                "delivered_fully": serializers.IntegerField(),
                "delivered_partially": serializers.IntegerField(),
                "not_delivered": serializers.IntegerField(),
                "verified": serializers.IntegerField(),
                "received": serializers.IntegerField(),
                "not_received": serializers.IntegerField(),
                "received_with_problems": serializers.IntegerField(),
            },
        )
    )
    def get_closure_summary(self, obj: PaymentPlan) -> dict[str, int]:
        """Coverage, delivery and verification figures across every payment list, shown before closing."""
        coverage = obj.payment_lists.aggregate(
            total_households_count=Coalesce(Sum("total_households_count"), 0),
            total_individuals_count=Coalesce(Sum("total_individuals_count"), 0),
        )
        delivery = (
            Payment.objects.filter(parent__payment_plan=obj)
            .eligible()
            .aggregate(
                number_of_payments=Count("id"),
                delivered_fully=Count("id", filter=Q(status=Payment.STATUS_DISTRIBUTION_SUCCESS)),
                delivered_partially=Count("id", filter=Q(status=Payment.STATUS_DISTRIBUTION_PARTIAL)),
                not_delivered=Count("id", filter=Q(status=Payment.STATUS_NOT_DISTRIBUTED)),
            )
        )
        verification = PaymentVerificationPlan.objects.filter(payment_list__payment_plan=obj).aggregate(
            verified=Coalesce(Sum("responded_count"), 0),
            received=Coalesce(Sum("received_count"), 0),
            not_received=Coalesce(Sum("not_received_count"), 0),
            received_with_problems=Coalesce(Sum("received_with_problems_count"), 0),
        )
        return {**coverage, **delivery, **verification}

    def get_total_entitled_quantity_usd(self, obj: PaymentPlan) -> Decimal:
        result = obj.payment_lists.aggregate(total=Sum("total_entitled_quantity_usd"))
        return result["total"] or Decimal(0.0)

    def get_total_delivered_quantity_usd(self, obj: PaymentPlan) -> Decimal:
        result = obj.payment_lists.aggregate(total=Sum("total_delivered_quantity_usd"))
        return result["total"] or Decimal(0.0)

    def get_total_undelivered_quantity_usd(self, obj: PaymentPlan) -> Decimal:
        result = obj.payment_lists.aggregate(total=Sum("total_undelivered_quantity_usd"))
        return result["total"] or Decimal(0.0)

    def get_payment_lists_count(self, obj: PaymentPlan) -> int:
        return obj.payment_lists.count()

    def get_delivery_import_file(self, obj: PaymentPlan) -> str | None:
        if obj.delivery_import_file_id and obj.delivery_import_file.file:
            return obj.delivery_import_file.file.url
        return None

    def get_export_pdf_file_summary(self, obj: PaymentPlan) -> str | None:
        if obj.export_pdf_file_summary_id and obj.export_pdf_file_summary.file:
            return reverse("download-payment-plan-summary-pdf", args=[str(obj.id)])
        return None

    def get_can_send_to_payment_gateway(self, obj: PaymentPlan) -> bool:
        return obj.sendable_to_payment_gateway_plans().exists()

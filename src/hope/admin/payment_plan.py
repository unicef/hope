from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

from admin_extra_buttons.decorators import button
from admin_extra_buttons.mixins import confirm_action
from adminfilters.autocomplete import AutoCompleteFilter
from adminfilters.filters import ChoicesFieldComboFilter, ValueFilter
from advanced_filters.admin import AdminAdvancedFiltersMixin
from django.contrib import admin, messages
from django.contrib.admin import FieldListFilter
from django.contrib.admin.options import get_content_type_for_model
from django.db.models import Model, Prefetch, QuerySet
from django.db.models.fields.related import ManyToManyField
from django.forms import ModelForm, ModelMultipleChoiceField
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from hope.admin.utils import (
    FieldPkCursorPaginatorAdmin,
    HOPEModelAdminBase,
    PaymentListCeleryTasksMixin,
    ViewOnUiMixin,
)
from hope.apps.account.actor_snapshot import actor_display, build_actor_snapshot
from hope.apps.activity_log.utils import copy_model_object, create_diff
from hope.apps.payment.celery_tasks import recalculate_owner_exchange_rate_async_task
from hope.apps.payment.forms import GroupReexportForm, VisionFundsCommitmentHeaderAssignmentForm
from hope.apps.payment.services.payment_gateway import PaymentGatewayAPI
from hope.apps.payment.services.payment_list_services import PaymentListService
from hope.apps.payment.services.payment_plan_services import PaymentPlanService
from hope.apps.payment.xlsx.xlsx_payment_list_delivery_import_service import (
    NULL_DELIVERY_POLICY_OPTION,
    NULL_DELIVERY_POLICY_RESET,
    OVERRIDE_OPTION,
)
from hope.apps.utils.security import is_root
from hope.contrib.vision.choices import VisionStatus
from hope.contrib.vision.models import FundsCommitmentHeader
from hope.contrib.vision.services import FundsCommitmentAssignmentError, VisionService
from hope.contrib.vision.tasks import (
    notify_payment_plan_closure_to_vision_async_task,
    send_payment_plan_to_vision_async_task,
)
from hope.models import (
    Approval,
    ApprovalProcess,
    AsyncJob,
    Payment,
    PaymentHouseholdSnapshot,
    PaymentList,
    PaymentListSplit,
    PaymentPlan,
    PaymentPlanSupportingDocument,
    log_create,
)

if TYPE_CHECKING:
    from uuid import UUID


def _with_approval_actors(queryset: QuerySet[ApprovalProcess]) -> QuerySet[ApprovalProcess]:
    """Load the actors and approvals needed to display an approval process in one go."""
    return queryset.select_related(
        "sent_for_approval_by",
        "sent_for_authorization_by",
        "sent_for_finance_release_by",
    ).prefetch_related(
        Prefetch("approvals", queryset=Approval.objects.select_related("created_by").order_by("created_at"))
    )


class ApprovalInline(admin.TabularInline):
    model = Approval
    extra = 0
    can_delete = False
    verbose_name = "Approval"
    verbose_name_plural = "Approvals"
    fields = readonly_fields = (
        "created_at",
        "type",
        "created_by_display",
        "comment",
        "approval_process_link",
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet[Approval]:
        return super().get_queryset(request).select_related("created_by", "approval_process")

    @admin.display(description="Created by")
    def created_by_display(self, obj: Approval) -> str:
        return actor_display(obj, "created_by")

    @admin.display(description="Approval process")
    def approval_process_link(self, obj: Approval) -> str:
        url = reverse("admin:payment_approvalprocess_change", args=[obj.approval_process_id])
        return format_html('<a href="{}">{}</a>', url, obj.approval_process_id)

    def has_add_permission(self, request: HttpRequest, obj: ApprovalProcess | None = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: ApprovalProcess | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: ApprovalProcess | None = None) -> bool:
        return False


@admin.register(ApprovalProcess)
class ApprovalProcessAdmin(HOPEModelAdminBase):
    list_display = (
        "id",
        "payment_plan",
        "payment_list",
        "created_at",
        "sent_for_approval_date",
        "sent_for_authorization_date",
        "sent_for_finance_release_date",
    )
    list_filter = (("payment_plan", AutoCompleteFilter), ("payment_list", AutoCompleteFilter))
    search_fields = ("id", "payment_plan__unicef_id", "payment_list__unicef_id")
    raw_id_fields = ("payment_plan", "payment_list", "follow_up_instruction")
    inlines = [ApprovalInline]
    readonly_fields = (
        "created_at",
        "updated_at",
        "payment_plan",
        "payment_list",
        "follow_up_instruction",
        "sent_for_approval_date",
        "sent_for_approval_by",
        "sent_for_approval_by_name",
        "sent_for_approval_by_job_title",
        "sent_for_approval_by_job_title_source",
        "sent_for_authorization_date",
        "sent_for_authorization_by",
        "sent_for_authorization_by_name",
        "sent_for_authorization_by_job_title",
        "sent_for_authorization_by_job_title_source",
        "sent_for_finance_release_date",
        "sent_for_finance_release_by",
        "sent_for_finance_release_by_name",
        "sent_for_finance_release_by_job_title",
        "sent_for_finance_release_by_job_title_source",
        "approval_number_required",
        "authorization_number_required",
        "finance_release_number_required",
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet[ApprovalProcess]:
        return _with_approval_actors(super().get_queryset(request)).select_related(
            "payment_plan__cycle", "payment_list"
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: ApprovalProcess | None = None) -> bool:
        return is_root(request)


class FundsCommitmentHeaderInline(admin.TabularInline):
    model = FundsCommitmentHeader.payment_plans.through
    extra = 0
    can_delete = False
    fields = readonly_fields = (
        "funds_commitment_number",
        "vendor_id",
        "posting_date",
        "document_reference",
        "fc_status",
        "total_amount_usd",
        "total_amount_local",
        "currency",
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return (
            super()
            .get_queryset(request)
            .prefetch_related(
                Prefetch(
                    "fundscommitmentheader",
                    queryset=FundsCommitmentHeader.objects.with_derived_fields(),
                )
            )
        )

    @staticmethod
    def _header(obj: Model) -> FundsCommitmentHeader:
        return cast("FundsCommitmentHeader", getattr(obj, "fundscommitmentheader"))  # noqa: B009

    @admin.display(description="Funds Commitment Number")
    def funds_commitment_number(self, obj: Model) -> str:
        header = self._header(obj)
        url = reverse("admin:vision_fundscommitmentheader_change", args=[header.pk])
        return format_html('<a href="{}">{}</a>', url, header.funds_commitment_number)

    @admin.display(description="Vendor")
    def vendor_id(self, obj: Model) -> str | None:
        return self._header(obj).vendor_id

    @admin.display(description="Posting Date")
    def posting_date(self, obj: Model) -> date | None:
        return self._header(obj).posting_date

    @admin.display(description="Document Reference")
    def document_reference(self, obj: Model) -> str | None:
        return self._header(obj).document_reference

    @admin.display(description="Status")
    def fc_status(self, obj: Model) -> str | None:
        return self._header(obj).fc_status

    @admin.display(description="Total Amount USD")
    def total_amount_usd(self, obj: Model) -> Decimal | None:
        return cast("Decimal | None", getattr(self._header(obj), "total_amount_usd", None))

    @admin.display(description="Total Amount Local")
    def total_amount_local(self, obj: Model) -> Decimal | None:
        return cast("Decimal | None", getattr(self._header(obj), "total_amount_local", None))

    @admin.display(description="Currency")
    def currency(self, obj: Model) -> str | None:
        return self._header(obj).currency

    def has_add_permission(self, request: HttpRequest, obj: PaymentList | None = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: PaymentList | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: PaymentList | None = None) -> bool:
        return False


class PaymentInstructionInline(admin.TabularInline):
    model = PaymentListSplit
    extra = 0
    can_delete = False
    common_fields = (
        "id",
        "order",
        "split_type",
    )
    payment_gateway_fields = (
        "sent_to_payment_gateway",
        "download_link",
    )
    fields = readonly_fields = (*common_fields, *payment_gateway_fields)
    verbose_name_plural = "Payment Instructions"

    def get_fields(self, request: HttpRequest, obj: PaymentList | None = None) -> tuple[str, ...]:
        if obj and obj.is_payment_gateway:
            return (*self.common_fields, *self.payment_gateway_fields)
        return self.common_fields

    def get_readonly_fields(self, request: HttpRequest, obj: PaymentList | None = None) -> tuple[str, ...]:
        if obj and obj.is_payment_gateway:
            return (*self.common_fields, *self.payment_gateway_fields)
        return self.common_fields

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        self._request = request
        return super().get_queryset(request).order_by("order")

    def download_link(self, obj: PaymentListSplit) -> str:
        request = getattr(self, "_request", None)
        if not obj.payment_list.is_payment_gateway or not obj.sent_to_payment_gateway or request is None:
            return "-"
        if not has_payment_instruction_download_permission(request):
            return "-"
        url = PaymentGatewayAPI().get_download_payment_instruction_url(str(obj.id))
        return format_html('<a href="{}" target="_blank">Download</a>', url)

    download_link.short_description = "Download"

    def has_add_permission(self, request: HttpRequest, obj: PaymentList | None = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: PaymentList | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: PaymentList | None = None) -> bool:
        return False


def can_send_to_vision(payment_plan: PaymentPlan) -> bool:
    return payment_plan.can_send_to_vision


def can_send_closure_to_vision(payment_plan: PaymentPlan) -> bool:
    """Return whether the admin may (re)send the plan's closure notification to Vision.

    True for a closed plan that was sent to Vision and whose latest closure notification
    failed or was never attempted; see ``VisionService.can_notify_vision_of_closure``.
    """
    return VisionService.can_notify_vision_of_closure(payment_plan)


def can_recover_vision_funds_commitment_payment_plan(payment_plan: PaymentPlan) -> bool:
    return VisionService.can_recover_payment_plan_with_funds_commitment_headers(payment_plan)


def can_sync_with_payment_gateway(payment_list: PaymentList) -> bool:
    return payment_list.is_payment_gateway and payment_list.status in [
        PaymentList.Status.ACCEPTED,
        PaymentList.Status.FINISHED,
    ]


def can_retry_payment_gateway_send(payment_list: PaymentList) -> bool:
    return (
        payment_list.background_action_status == PaymentList.BackgroundActionStatus.SEND_TO_PAYMENT_GATEWAY_ERROR
        and payment_list.can_send_to_payment_gateway
    )


def has_payment_instruction_download_permission(request: HttpRequest) -> bool:
    permission = "payment.download_payment_instruction"
    return request.user.has_perm(permission)


class BasePaymentListAdmin(ViewOnUiMixin, HOPEModelAdminBase):
    list_display: tuple[str, ...] = (
        "unicef_id",
        "name",
        "business_area",
        "program_cycle",
        "status",
        "build_status",
    )
    list_filter: tuple[str | tuple[str, type[FieldListFilter]], ...] = (
        ("business_area", AutoCompleteFilter),
        ("program_cycle__program", AutoCompleteFilter),
        ("program_cycle__program__id", ValueFilter),
        ("payment_plan__currency", AutoCompleteFilter),
        ("status", ChoicesFieldComboFilter),
        ("build_status", ChoicesFieldComboFilter),
        ("created_by", AutoCompleteFilter),
    )
    search_fields = ("id", "unicef_id", "name")
    date_hierarchy = "updated_at"
    filter_horizontal = ("payment_plan_purposes",)
    inlines = [PaymentInstructionInline]
    raw_id_fields = (
        "imported_file",
        "export_file_entitlement",
        "reconciliation_import_file",
    )
    readonly_fields: tuple[str, ...] = (
        "is_removed",
        "id",
        "created_at",
        "updated_at",
        "version",
        "unicef_id",
        "internal_data",
        "business_area",
        "program_cycle",
        "payment_plan",
        "steficon_rule",
        "steficon_rule_targeting",
        "created_by",
        "closed_by",
        "closed_by_name",
        "closed_by_job_title",
        "closed_by_job_title_source",
        "closure_comment",
        "source_payment_list",
        "follow_up_instruction",
        "name",
        "start_date",
        "end_date",
        "currency",
        "dispersion_start_date",
        "dispersion_end_date",
        "excluded_ids",
        "exclusion_reason",
        "vulnerability_score_min",
        "vulnerability_score_max",
        "abort_comment",
        "flat_amount_value",
        "built_at",
        "exchange_rate",
        "custom_exchange_rate",
        "custom_exchange_rate_set_by",
        "female_children_count",
        "male_children_count",
        "female_adults_count",
        "male_adults_count",
        "total_households_count",
        "total_individuals_count",
        "imported_file_date",
        "total_entitled_quantity",
        "total_entitled_quantity_usd",
        "total_entitled_quantity_revised",
        "total_entitled_quantity_revised_usd",
        "total_delivered_quantity",
        "total_delivered_quantity_usd",
        "total_undelivered_quantity",
        "total_undelivered_quantity_usd",
        "steficon_targeting_applied_date",
        "steficon_applied_date",
        "exclude_household_error",
        "status_date",
    )

    def get_form(self, request: HttpRequest, obj: Any = None, change: bool = False, **kwargs: Any) -> type[ModelForm]:
        request._payment_list_obj = obj
        return super().get_form(request, obj, change, **kwargs)

    def formfield_for_manytomany(
        self, db_field: ManyToManyField, request: HttpRequest, **kwargs: Any
    ) -> ModelMultipleChoiceField | None:
        if db_field.name == "payment_plan_purposes":
            obj = getattr(request, "_payment_list_obj", None)
            if obj is not None:
                kwargs["queryset"] = obj.program_cycle.program.payment_plan_purposes.all()
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    def save_model(self, request: HttpRequest, obj: PaymentList, form: Any, change: bool) -> None:
        old_payment_list = copy_model_object(PaymentList.objects.get(pk=obj.pk)) if change and obj.pk else None
        super().save_model(request, obj, form, change)
        # skip a no-op log when an edit touched only fields outside ACTIVITY_LOG_MAPPING
        if old_payment_list is not None and not create_diff(old_payment_list, obj, PaymentList.ACTIVITY_LOG_MAPPING):
            return
        log_create(
            mapping=PaymentList.ACTIVITY_LOG_MAPPING,
            business_area_field="business_area",
            user=request.user,
            programs=obj.program.pk,
            old_object=old_payment_list,
            new_object=obj,
        )

    def frontend_url(self, obj: PaymentList) -> str:
        raise NotImplementedError

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any | None = None) -> bool:
        return is_root(request)


@admin.register(PaymentList)
class PaymentListAdmin(BasePaymentListAdmin, PaymentListCeleryTasksMixin):
    list_display = BasePaymentListAdmin.list_display + (
        "background_action_status",
        "use_payment_gateway",
        "plan_type",
    )
    list_filter = BasePaymentListAdmin.list_filter + (
        ("background_action_status", ChoicesFieldComboFilter),
        "payment_plan__use_payment_gateway",
        ("plan_type", ChoicesFieldComboFilter),
    )
    readonly_fields = BasePaymentListAdmin.readonly_fields + ("status", "plan_type", "use_payment_gateway")
    list_select_related = ("business_area", "program_cycle", "payment_plan", "follow_up_instruction")
    inlines = [PaymentInstructionInline]

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return super().get_queryset(request).exclude(status__in=PaymentList.PRE_PAYMENT_LIST_STATUSES)

    @button(permission="payment.view_paymentlist")
    def western_union_reports(self, request: HttpRequest, pk: "UUID") -> HttpResponseRedirect:
        url = reverse("admin:payment_westernunionpaymentlistreport_changelist")
        return HttpResponseRedirect(f"{url}?payment_list__id__exact={pk}")

    def frontend_url(self, obj: PaymentList) -> str:
        base = f"/{obj.business_area.slug}/programs/{obj.program.code}"
        if obj.status in PaymentList.PRE_PAYMENT_LIST_STATUSES:
            return f"{base}/target-population/{obj.id}"
        if obj.plan_type == PaymentList.PlanType.FOLLOW_UP:
            return f"{base}/payment-module/followup-payment-lists/{obj.id}"
        if obj.plan_type in (PaymentList.PlanType.TOP_UP, PaymentList.PlanType.TOP_UP_AMENDMENT):
            return f"{base}/payment-module/top-up-payment-lists/{obj.id}"
        return f"{base}/payment-module/payment-lists/{obj.id}"

    @button(
        visible=lambda btn: can_sync_with_payment_gateway(btn.original),
        permission="payment.pm_sync_payment_list_with_pg",
    )
    def sync_with_payment_gateway(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        if request.method == "POST":
            from hope.apps.payment.services.payment_gateway import PaymentGatewayService

            payment_list = PaymentList.objects.get(pk=pk)
            PaymentGatewayService(user_id=str(request.user.pk)).sync_payment_list(payment_list)

            return redirect(reverse("admin:payment_paymentlist_change", args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.sync_with_payment_gateway,
            message="Do you confirm to Sync with Payment Gateway?",
        )

    @button(
        visible=lambda btn: can_sync_with_payment_gateway(btn.original),
        permission="payment.pm_sync_payment_list_with_pg",
    )
    def sync_missing_records_with_payment_gateway(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        if request.method == "POST":
            from hope.apps.payment.services.payment_gateway import PaymentGatewayService

            payment_list = PaymentList.objects.get(pk=pk)
            PaymentGatewayService(user_id=str(request.user.pk)).add_missing_records_to_payment_instructions(
                payment_list
            )

            return redirect(reverse("admin:payment_paymentlist_change", args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.sync_missing_records_with_payment_gateway,
            message="Do you confirm to Sync with Payment Gateway missing Records?",
        )

    @button(permission="payment.view_paymentlist")
    def related_configs(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        obj = PaymentList.objects.get(pk=pk)
        url = reverse("admin:payment_deliverymechanismconfig_changelist")
        if not obj.delivery_mechanism or not obj.financial_service_provider:
            self.message_user(
                request,
                "This payment list has no delivery mechanism or financial service provider assigned.",
                level="warning",
            )
            return HttpResponseRedirect(url)
        flt = f"delivery_mechanism__exact={obj.delivery_mechanism.id}&fsp__exact={obj.financial_service_provider.id}"
        return HttpResponseRedirect(f"{url}?{flt}")

    @button(permission="payment.view_paymentlist")
    def payment_records(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        url = reverse("admin:payment_payment_changelist")
        filter_by_parent = f"&parent__exact={str(pk)}"
        return HttpResponseRedirect(f"{url}?{filter_by_parent}")

    @button(
        visible=lambda btn: can_retry_payment_gateway_send(btn.original),
        permission="payment.pm_sync_payment_list_with_pg",
    )
    def retry_payment_gateway_send(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        if request.method == "POST":
            payment_list = PaymentList.objects.select_related("program_cycle").get(pk=pk)
            program_id = payment_list.program_cycle.program_id
            old_payment_list = copy_model_object(payment_list)
            payment_list = PaymentListService(payment_list).execute_update_status_action(
                input_data={"action": PaymentList.Action.SEND_TO_PAYMENT_GATEWAY},
                user=request.user,
                as_manager=True,
            )
            log_create(
                mapping=PaymentList.ACTIVITY_LOG_MAPPING,
                business_area_field="business_area",
                user=request.user,
                programs=program_id,
                old_object=old_payment_list,
                new_object=payment_list,
            )
            self.message_user(request, "Payment Gateway send retry started", level="success")
            return redirect(reverse("admin:payment_paymentlist_change", args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.retry_payment_gateway_send,
            message="Do you confirm retrying the Payment Gateway send for this Payment List?",
        )


@admin.register(PaymentPlan)
class PaymentPlanAdmin(ViewOnUiMixin, HOPEModelAdminBase):
    list_display = (
        "unicef_id",
        "name",
        "cycle",
        "status",
        "background_action_status",
        "plan_type",
        "use_payment_gateway",
    )
    search_fields = ("name", "unicef_id")
    list_filter = (
        ("cycle__program__business_area", AutoCompleteFilter),
        ("cycle__program", AutoCompleteFilter),
        ("status", ChoicesFieldComboFilter),
        ("background_action_status", ChoicesFieldComboFilter),
        ("plan_type", ChoicesFieldComboFilter),
        "use_payment_gateway",
    )
    list_select_related = ("cycle",)
    inlines = [FundsCommitmentHeaderInline]

    readonly_fields = (
        "id",
        "created_at",
        "updated_at",
        "version",
        "unicef_id",
        "cycle",
        "name",
        "status",
        "status_date",
        "last_approval_process_date",
        "last_approval_process_by",
        "plan_type",
        "source_payment_plan",
        "financial_service_provider",
        "currency",
        "internal_data",
        "dispersion_start_date",
        "dispersion_end_date",
        "exchange_rate",
        "exchange_rate_last_changed_on",
        "custom_exchange_rate",
        "custom_exchange_rate_set_by",
        "created_by",
        "abort_comment",
        "closure_comment",
        "closed_by",
        "closed_by_name",
        "closed_by_job_title",
        "closed_by_job_title_source",
        "export_file_delivery",
        "delivery_import_file",
        "export_pdf_file_summary",
        "approvals_list",
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet[PaymentPlan]:
        queryset = super().get_queryset(request)
        match = request.resolver_match
        # Extra buttons load the object through get_queryset() too; approvals are only
        # needed where the workflow summary is displayed.
        if match is not None and match.url_name not in {
            "payment_paymentplan_changelist",
            "payment_paymentplan_change",
        }:
            return queryset
        return queryset.prefetch_related(
            Prefetch("approval_process", queryset=_with_approval_actors(ApprovalProcess.objects.all()))
        )

    def save_model(self, request: HttpRequest, obj: PaymentPlan, form: Any, change: bool) -> None:
        old_payment_plan = copy_model_object(PaymentPlan.objects.get(pk=obj.pk)) if change and obj.pk else None
        super().save_model(request, obj, form, change)
        if old_payment_plan is not None and not create_diff(old_payment_plan, obj, PaymentPlan.ACTIVITY_LOG_MAPPING):
            return
        log_create(
            mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
            business_area_field="cycle.program.business_area",
            user=request.user,
            programs=obj.cycle.program.pk,
            old_object=old_payment_plan,
            new_object=obj,
        )

    def frontend_url(self, obj: PaymentPlan) -> str | None:
        program = obj.cycle.program
        return f"/{program.business_area.slug}/programs/{program.code}/payment-module/payment-plans/{obj.id}"

    def get_fieldsets(self, request: HttpRequest, obj: PaymentPlan | None = None) -> Any:
        fieldsets: list[Any] = []
        for name, opts in super().get_fieldsets(request, obj):
            fields = [f for f in opts.get("fields", []) if f != "approvals_list"]
            if fields:
                fieldsets.append((name, {**opts, "fields": fields}))
        return [*fieldsets, (None, {"fields": ("approvals_list",)})]

    @admin.display(description="Approvals")
    def approvals_list(self, obj: PaymentPlan | None) -> str:
        if not obj or not obj.pk:
            return "-"
        approvals = (
            Approval.objects.filter(approval_process__payment_plan=obj)
            .select_related("created_by", "approval_process")
            .order_by("created_at")
        )
        rows = list(approvals)
        if not rows:
            return "-"
        body = format_html_join(
            "",
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>",
            (
                (
                    approval.created_at.strftime("%Y-%m-%d %H:%M"),
                    approval.get_type_display(),
                    actor_display(approval, "created_by"),
                    approval.comment or "-",
                    format_html(
                        '<a href="{}">{}</a>',
                        reverse("admin:payment_approvalprocess_change", args=[approval.approval_process_id]),
                        approval.approval_process_id,
                    ),
                )
                for approval in rows
            ),
        )
        return format_html(
            "<table style='width:100%'><thead><tr>"
            "<th>Created at</th><th>Type</th><th>Created by</th><th>Comment</th><th>Approval process</th>"
            "</tr></thead><tbody>{}</tbody></table>",
            body,
        )

    @button(permission="payment.view_paymentlist")
    def payment_lists(self, request: HttpRequest, pk: "UUID") -> HttpResponseRedirect:
        url = reverse("admin:payment_paymentlist_changelist")
        return HttpResponseRedirect(f"{url}?payment_plan__id__exact={pk}")

    @button(
        label="Retry USD recalculation",
        visible=lambda btn: (
            btn.original.background_action_status == PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR
        ),
        permission="payment.recalculate_exchange_rate",
    )
    def retry_usd_recalculation(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        if request.method == "POST":
            payment_plan = PaymentPlan.objects.get(pk=pk)
            if payment_plan.background_action_status != PaymentPlan.BackgroundActionStatus.RECALCULATING_ERROR:
                self.message_user(request, "A failed payment plan USD recalculation is required", level=messages.ERROR)
            else:
                recalculate_owner_exchange_rate_async_task(payment_plan, str(request.user.pk), fetch_unore_rate=True)
                self.message_user(request, "Payment Plan USD recalculation retry queued", level=messages.SUCCESS)
            return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.retry_usd_recalculation,
            message="Retry USD recalculation for every Payment List in this payment plan?",
        )

    @button(
        visible=lambda btn: can_send_to_vision(btn.original),
        permission="payment.pm_manage_vision_workflow",
    )
    def send_to_vision(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        if request.method == "POST":
            payment_plan = PaymentPlan.objects.get(pk=pk)
            send_payment_plan_to_vision_async_task(payment_plan, str(request.user.pk))
            self.message_user(request, "Sending Payment Plan to Vision started", level="success")
            return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.send_to_vision,
            message="Do you confirm sending this Payment Plan to Vision?",
        )

    @button(
        visible=lambda btn: can_send_closure_to_vision(btn.original),
        permission="payment.pm_manage_vision_workflow",
        label="Send Closure to Vision",
    )
    def send_closure_to_vision(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        """Re-queue the closure reconciliation notification to Vision for a closed plan.

        Used when the automatic notification at closure time failed (or never ran): the attempt
        and its response are recorded in the plan's ``internal_data`` Vision log, and this action
        makes the retry possible without reopening the plan.
        """
        if request.method == "POST":
            payment_plan = PaymentPlan.objects.get(pk=pk)
            if not can_send_closure_to_vision(payment_plan):
                self.message_user(request, "Closure notification is no longer available for this plan", level="warning")
                return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))
            notify_payment_plan_closure_to_vision_async_task(payment_plan, str(request.user.pk))
            self.message_user(request, "Sending closure notification to Vision started", level="success")
            return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.send_closure_to_vision,
            message="Do you confirm to send this payment plan closure to Vision?",
        )

    @button(
        visible=lambda btn: can_recover_vision_funds_commitment_payment_plan(btn.original),
        permission="payment.pm_manage_vision_workflow",
        label="Assign Vision FC Headers",
    )
    def assign_vision_funds_commitment_headers(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        payment_plan = PaymentPlan.objects.select_related("cycle__program__business_area", "created_by").get(pk=pk)
        form = VisionFundsCommitmentHeaderAssignmentForm(
            data=request.POST or None,
            payment_plan=payment_plan,
        )
        if request.method == "POST" and form.is_valid():
            # Take the release actor from AD before locking the payment plan, only while it can still be released.
            actor_snapshot = (
                build_actor_snapshot(PaymentPlanService.vision_release_actor(payment_plan))
                if VisionService.can_recover_payment_plan_with_funds_commitment_headers(payment_plan)
                else None
            )
            try:
                VisionService.recover_payment_plan_with_funds_commitment_headers(
                    payment_plan, form.cleaned_data["funds_commitment_headers"], actor_snapshot
                )
            except FundsCommitmentAssignmentError as error:
                if error.status == VisionStatus.FC_NOT_FOUND:
                    form.add_error("funds_commitment_headers", "Select one or more available Funds Commitment Headers.")
                else:
                    form.add_error(
                        None, "The payment plan's Vision recovery is no longer available. Refresh and try again."
                    )
            else:
                self.message_user(
                    request,
                    "Funds Commitment Headers assigned and the Payment Plan released.",
                    level=messages.SUCCESS,
                )
                return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "original": payment_plan,
            "payment_plan": payment_plan,
            "vision_receipt_unconfirmed": not payment_plan.sent_to_vision,
            "form": form,
            "title": "Assign Vision Funds Commitment Headers",
        }
        return render(request, "admin/payment/assign_vision_funds_commitment_items.html", context)

    @button(permission="payment.view_paymentlist")
    def target_populations(self, request: HttpRequest, pk: "UUID") -> HttpResponseRedirect:
        url = reverse("admin:payment_targetpopulation_changelist")
        return HttpResponseRedirect(f"{url}?payment_plan__id__exact={pk}")

    @button(permission="payment.restart_exporting_payment_list")
    def reexport_payment_list(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        from hope.apps.payment.celery_tasks import (
            export_payment_plan_delivery_xlsx_async_task,
        )

        payment_plan = PaymentPlan.objects.get(pk=pk)
        if request.method == "POST":
            form = GroupReexportForm(request.POST)
            if form.is_valid():
                if not (payment_plan.can_regenerate_export and payment_plan.can_start_background_action):
                    messages.error(request, "The payment list cannot be re-exported: no stored export file.")
                    return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))
                template_obj = form.cleaned_data.get("template")
                fsp_xlsx_template_id = str(template_obj.id) if template_obj else None
                old_payment_plan = copy_model_object(payment_plan)
                payment_plan.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING
                payment_plan.save(update_fields=["background_action_status", "version"])
                log_create(
                    mapping=PaymentPlan.ACTIVITY_LOG_MAPPING,
                    business_area_field="cycle.program.business_area",
                    user=request.user,
                    programs=payment_plan.cycle.program.pk,
                    old_object=old_payment_plan,
                    new_object=payment_plan,
                )
                export_payment_plan_delivery_xlsx_async_task(payment_plan, str(request.user.pk), fsp_xlsx_template_id)
                messages.success(request, "Re-export of the payment list started.")
                return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))
        else:
            form = GroupReexportForm()

        return render(
            request,
            "admin/payment/reexport_payment_plan_form.html",
            {"form": form, "payment_plan": payment_plan, "title": "Re-export the payment list"},
        )

    @button(
        visible=lambda btn: btn.original.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_EXPORTING,
        permission="payment.restart_exporting_payment_list",
    )
    def restart_exporting_delivery_xlsx(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        from hope.apps.payment.celery_tasks import (
            export_payment_plan_delivery_xlsx_async_task,
        )

        if request.method == "POST":
            payment_plan = PaymentPlan.objects.get(pk=pk)

            active_jobs = [
                job
                for job in AsyncJob.objects.filter(
                    content_type=get_content_type_for_model(payment_plan),
                    object_id=str(payment_plan.pk),
                    job_name="export_payment_plan_delivery_xlsx_async_task",
                )
                if job.task_status in job.ACTIVE_STATUSES
            ]

            if not active_jobs:
                messages.error(request, "There is no active export job for this payment plan.")
                return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))

            user_id = str(request.user.pk)
            for job in active_jobs:
                config = job.config
                job.terminate()
                export_payment_plan_delivery_xlsx_async_task(
                    payment_plan,
                    user_id,
                    config.get("fsp_xlsx_template_id"),
                )

            messages.success(request, "Successfully restarted delivery XLSX export.")
            return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))

        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.restart_exporting_delivery_xlsx,
            message="Do you confirm to restart exporting delivery XLSX file task?",
        )

    @button(
        visible=lambda btn: (
            btn.original.background_action_status
            in {
                PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION,
                PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR,
            }
        ),
        permission="payment.restart_importing_reconciliation_xlsx_file",
    )
    def restart_importing_reconciliation_xlsx_file(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        from hope.apps.payment.celery_tasks import import_payment_plan_delivery_from_xlsx_async_task

        if request.method == "POST":
            payment_plan = PaymentPlan.objects.get(pk=pk)
            if not payment_plan.delivery_import_file:
                messages.error(request, "There is no import file for this payment plan.")
                return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))

            task_name = "import_payment_plan_delivery_from_xlsx_async_task"
            active_jobs = [
                job
                for job in AsyncJob.objects.filter(
                    content_type=get_content_type_for_model(payment_plan),
                    object_id=str(payment_plan.pk),
                    job_name=task_name,
                )
                if job.task_status in job.ACTIVE_STATUSES
            ]

            can_restart_failed_import = (
                payment_plan.background_action_status == PaymentPlan.BackgroundActionStatus.XLSX_IMPORT_ERROR
            )
            if active_jobs or can_restart_failed_import:
                for job in active_jobs:
                    job.terminate()
                import_options = payment_plan.delivery_import_file.extras
                payment_plan.background_action_status = PaymentPlan.BackgroundActionStatus.XLSX_IMPORTING_RECONCILIATION
                payment_plan.save(update_fields=["background_action_status", "updated_at", "version"])
                original_uploader_id = payment_plan.delivery_import_file.created_by_id
                import_payment_plan_delivery_from_xlsx_async_task(
                    payment_plan,
                    str(request.user.pk),
                    override=import_options.get(OVERRIDE_OPTION, False),
                    null_delivery_policy=import_options.get(
                        NULL_DELIVERY_POLICY_OPTION,
                        NULL_DELIVERY_POLICY_RESET,
                    ),
                    notification_user_id=str(original_uploader_id) if original_uploader_id else str(request.user.pk),
                )
                messages.success(request, "Successfully restarted reconciliation import.")
            else:
                messages.error(request, f"There is no current {task_name} for this payment plan.")

            return redirect(reverse("admin:payment_paymentplan_change", args=[pk]))

        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.restart_importing_reconciliation_xlsx_file,
            message="Do you confirm to restart importing reconciliation XLSX file task?",
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


class PaymentHouseholdSnapshotInline(admin.StackedInline):
    model = PaymentHouseholdSnapshot
    readonly_fields = ("snapshot_data", "household_id", "payment")


@admin.register(Payment)
class PaymentAdmin(ViewOnUiMixin, FieldPkCursorPaginatorAdmin, AdminAdvancedFiltersMixin, HOPEModelAdminBase):
    search_fields = ("unicef_id",)
    list_display = (
        "unicef_id",
        "household",
        "business_area",
        "program",
        "delivery_type",
        "status",
        "parent",
        "entitlement_quantity",
        "delivered_quantity",
        "transaction_reference_id",
        "conflicted",
        "excluded",
        "is_follow_up",
        "is_cash_assist",
    )
    list_filter = (
        ("status", ChoicesFieldComboFilter),
        ("business_area", AutoCompleteFilter),
        ("program", AutoCompleteFilter),
        ("parent", AutoCompleteFilter),
        ("delivery_type", AutoCompleteFilter),
        ("financial_service_provider", AutoCompleteFilter),
        ("currency", AutoCompleteFilter),
    )
    advanced_filter_fields = (
        "status",
        "delivery_date",
        ("financial_service_provider__name", "Service Provider"),
        ("parent", "Payment List"),
    )
    cursor_ordering_field = "-created_at"
    inlines = [PaymentHouseholdSnapshotInline]
    exclude = (
        "delivery_type_choice",
        "parent",
    )
    readonly_fields = (
        "is_removed",
        "id",
        "created_at",
        "updated_at",
        "unicef_id",
        "signature_hash",
        "internal_data",
        "parent_link",
        "parent_split",
        "business_area",
        "program",
        "household",
        "head_of_household",
        "delivery_type",
        "financial_service_provider",
        "collector",
        "collector_type",
        "source_payment",
        "is_follow_up",
        "status_date",
        "currency",
        "entitlement_quantity",
        "entitlement_quantity_usd",
        "entitlement_date",
        "delivered_quantity",
        "delivered_quantity_usd",
        "delivery_date",
        "transaction_reference_id",
        "transaction_status_blockchain_link",
        "conflicted",
        "excluded",
        "has_valid_wallet",
        "reason_for_unsuccessful_payment",
        "order_number",
        "token_number",
        "additional_collector_name",
        "additional_document_type",
        "additional_document_number",
        "fsp_auth_code",
        "extras",
        "vulnerability_score",
        "is_cash_assist",
        "sent_to_fsp_date",
    )

    show_full_result_count = False

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return (
            super()
            .get_queryset(request)
            .select_related(
                "household",
                "business_area",
                "program",
                "delivery_type",
                "parent",
            )
            .only(
                "id",
                "unicef_id",
                "status",
                "entitlement_quantity",
                "delivered_quantity",
                "transaction_reference_id",
                "conflicted",
                "excluded",
                "is_follow_up",
                "is_cash_assist",
                "household__unicef_id",
                "business_area__name",
                "program__name",
                "delivery_type__name",
                "parent__unicef_id",
            )
        )

    def has_delete_permission(self, request: HttpRequest, obj: Any | None = None) -> bool:
        return False

    def frontend_url(self, obj: Payment) -> str | None:
        return f"/{obj.business_area.slug}/programs/{obj.program.code}/payment-module/payments/{obj.id}"

    @admin.display(description="Parent")
    def parent_link(self, obj: Payment) -> str:
        return format_html('<a href="{}">{}</a>', obj.parent.admin_url, obj.parent)

    @button(
        visible=lambda btn: can_sync_with_payment_gateway(btn.original.parent),
        permission="payment.pm_sync_payment_with_pg",
    )
    def sync_with_payment_gateway(self, request: HttpRequest, pk: "UUID") -> HttpResponse:
        if request.method == "POST":
            from hope.apps.payment.services.payment_gateway import PaymentGatewayService

            payment = Payment.objects.get(pk=pk)
            PaymentGatewayService(user_id=str(request.user.pk)).sync_record(payment)

            return redirect(reverse("admin:payment_payment_change", args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.sync_with_payment_gateway,
            message="Do you confirm to Sync with Payment Gateway?",
        )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


@admin.register(PaymentPlanSupportingDocument)
class PaymentPlanSupportingDocumentAdmin(HOPEModelAdminBase):
    search_fields = ("title",)
    list_display = ("title", "payment_plan", "follow_up_instruction", "created_by", "uploaded_at")
    list_filter = (("created_by", AutoCompleteFilter),)
    readonly_fields = (
        "uploaded_at",
        "created_by",
        "payment_plan",
        "follow_up_instruction",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

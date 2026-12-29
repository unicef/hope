from io import BytesIO
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from uuid import UUID

    from django.core.files.uploadedfile import UploadedFile
import zipfile

from admin_extra_buttons.buttons import StandardButton
from admin_extra_buttons.decorators import button, choice
from admin_extra_buttons.mixins import confirm_action
from adminfilters.autocomplete import AutoCompleteFilter
from adminfilters.filters import ChoicesFieldComboFilter
from adminfilters.mixin import AdminAutoCompleteSearchMixin
from django import forms
from django.contrib import admin, messages
from django.contrib.admin.options import get_content_type_for_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q, QuerySet
from django.db.models.fields.related import ForeignKey
from django.forms import CheckboxSelectMultiple, ModelChoiceField, formset_factory
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html
from mptt.forms import TreeNodeMultipleChoiceField

from hope.admin.utils import (
    HOPEModelAdminBase,
    LastSyncDateResetMixin,
    SoftDeletableAdminMixin,
    ViewOnUiMixin,
)
from hope.apps.household.celery_tasks import rebuild_program_indexes_async_task
from hope.apps.household.forms import CreateTargetPopulationTextForm
from hope.apps.household.services.index_management import check_program_indexes
from hope.apps.program.collision_detectors import NoopCollisionDetector
from hope.apps.targeting.celery_tasks import create_tp_from_list_async_task
from hope.models import (
    AdminAreaLimitedTo,
    Area,
    AsyncJob,
    FileTemp,
    Individual,
    Partner,
    PayeeType,
    PaymentList,
    PaymentPlan,
    PaymentPlanPurpose,
    Program,
    ProgramCycle,
    RegistrationDataImport,
)


@admin.register(ProgramCycle)
class ProgramCycleAdmin(ViewOnUiMixin, LastSyncDateResetMixin, HOPEModelAdminBase):
    list_display = (
        "title",
        "program",
        "status",
        "start_date",
        "end_date",
        "created_by",
    )
    date_hierarchy = "start_date"
    list_filter = (
        ("program__business_area", AutoCompleteFilter),
        ("program", AutoCompleteFilter),
        ("created_by", AutoCompleteFilter),
        ("status", ChoicesFieldComboFilter),
    )
    search_fields = ("title", "program__name")
    exclude = ("unicef_id",)

    def frontend_url(self, obj: ProgramCycle) -> str | None:
        return f"/{obj.program.business_area.slug}/programs/{obj.program.code}/payment-module/program-cycles/{obj.id}"

    @button(permission="payment.view_paymentplan")
    def payment_plans(self, request: HttpRequest, pk: "UUID") -> HttpResponseRedirect:
        url = reverse("admin:payment_paymentplan_changelist")
        return HttpResponseRedirect(f"{url}?cycle__id__exact={pk}")


class ProgramCycleAdminInline(admin.TabularInline):
    model = ProgramCycle
    extra = 0
    fields = readonly_fields = (
        "unicef_id",
        "title",
        "status",
        "start_date",
        "end_date",
        "created_at",
        "updated_at",
        "created_by",
    )
    ordering = ["-start_date"]


class PaymentPlanPurposeInline(admin.TabularInline):
    model = Program.payment_plan_purposes.through
    extra = 0
    verbose_name = "Payment Plan Purpose"
    verbose_name_plural = "Payment Plan Purposes"

    def get_formset(self, request: HttpRequest, obj: Any = None, **kwargs: Any) -> type[BaseInlineFormSet]:
        request._program_obj = obj
        return super().get_formset(request, obj, **kwargs)

    def formfield_for_foreignkey(
        self, db_field: ForeignKey, request: HttpRequest, **kwargs: Any
    ) -> ModelChoiceField | None:
        if db_field.name == "paymentplanpurpose":
            obj = getattr(request, "_program_obj", None)
            if obj is not None:
                kwargs["queryset"] = PaymentPlanPurpose.objects.filter(
                    Q(limit_to__isnull=True) | Q(limit_to__slug=obj.business_area.slug)
                ).distinct()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class PartnerAreaLimitForm(forms.Form):
    partner = forms.ModelChoiceField(queryset=Partner.objects.all(), required=True)
    areas = TreeNodeMultipleChoiceField(
        queryset=Area.objects.filter(area_type__area_level__lte=3),
        widget=CheckboxSelectMultiple(),
        required=True,
    )


class BulkUploadIndividualsPhotosForm(forms.Form):
    file = forms.FileField(widget=forms.ClearableFileInput(attrs={"accept": ".zip"}))

    def clean_file(self) -> "UploadedFile":
        file = self.cleaned_data["file"]

        if not file.name.lower().endswith(".zip"):
            raise ValidationError("The uploaded file must be a .zip archive.")

        if not zipfile.is_zipfile(file):
            raise ValidationError("The uploaded file is not a valid ZIP archive.")

        return file


class ProgramAdminForm(forms.ModelForm):
    class Meta:
        model = Program
        fields = (
            "data_collecting_type",
            "beneficiary_group",
            "business_area",
            "admin_areas",
            "name",
            "code",
            "status",
            "description",
            "start_date",
            "end_date",
            "sector",
            "budget",
            "frequency_of_payments",
            "scope",
            "partner_access",
            "cash_plus",
            "population_goal",
            "administrative_areas_of_implementation",
            "biometric_deduplication_enabled",
            "collision_detector",
            "identification_key_individual_label",
            "is_visible",
            "household_count",
            "individual_count",
            "is_removed",
            "last_sync_at",
            "version",
            "sanction_lists",
            "reconciliation_window_in_days",
            "send_reconciliation_window_expiry_notifications",
        )


def is_cw_merge_queue_retry_enabled(btn: StandardButton) -> bool:
    program = btn.original
    return (
        program.business_area.is_rdi_ingest_source_country_workspace_only
        and RegistrationDataImport.objects.filter(
            program=program,
            status__in=(RegistrationDataImport.MERGE_ERROR, RegistrationDataImport.IMPORT_ERROR),
            country_workspace_id__isnull=False,
        ).exists()
    )


@admin.register(Program)
class ProgramAdmin(
    SoftDeletableAdminMixin,
    LastSyncDateResetMixin,
    AdminAutoCompleteSearchMixin,
    HOPEModelAdminBase,
    ViewOnUiMixin,
):
    form = ProgramAdminForm
    list_display = (
        "name",
        "code",
        "status",
        "start_date",
        "end_date",
        "business_area",
        "data_collecting_type",
        "payee_type",
        "beneficiary_group",
        "sector",
        "scope",
        "frequency_of_payments",
        "partner_access",
        "biometric_deduplication_enabled",
        "cash_plus",
        "is_visible",
    )
    date_hierarchy = "start_date"
    list_filter = (
        ("status", ChoicesFieldComboFilter),
        ("business_area", AutoCompleteFilter),
        ("data_collecting_type", AutoCompleteFilter),
        ("data_collecting_type__payee_type", AutoCompleteFilter),
        ("beneficiary_group", AutoCompleteFilter),
        ("scope", ChoicesFieldComboFilter),
        ("sector", ChoicesFieldComboFilter),
        "frequency_of_payments",
        ("partner_access", ChoicesFieldComboFilter),
        "biometric_deduplication_enabled",
        "cash_plus",
        "is_visible",
    )
    filter_horizontal = ("sanction_lists",)
    search_fields = ("name", "code")

    inlines = (ProgramCycleAdminInline, PaymentPlanPurposeInline)
    ordering = ("name",)

    def get_queryset(self, request: HttpRequest) -> QuerySet[Program]:
        return cast(
            "QuerySet[Program]",
            super()
            .get_queryset(request)
            .select_related("data_collecting_type__payee_type", "business_area", "beneficiary_group"),
        )

    @admin.display(description="Payee Type", ordering="data_collecting_type__payee_type__name")
    def payee_type(self, obj: Program) -> PayeeType | None:
        return obj.data_collecting_type.payee_type

    def frontend_url(self, obj: Program) -> str | None:
        return f"/{obj.business_area.slug}/programs/{obj.code}/details/{obj.code}"

    def get_readonly_fields(self, request: HttpRequest, obj: Program | None = None) -> tuple[str, ...]:
        readonly_fields = tuple(super().get_readonly_fields(request, obj))
        if obj and obj.business_area.is_rdi_ingest_source_all_except_country_workspace:
            readonly_fields += ("biometric_deduplication_enabled",)
        # A detector left on when the business area switched to Country Workspace only can still be switched off.
        if (
            obj
            and obj.business_area.is_rdi_ingest_source_country_workspace_only
            and isinstance(obj.collision_detector, NoopCollisionDetector)
        ):
            readonly_fields += ("collision_detector",)
        return readonly_fields

    @button(
        label="Retry CW merge queue",
        permission="registration_data.rerun_rdi",
        enabled=is_cw_merge_queue_retry_enabled,
    )
    def retry_cw_merge_queue(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        from hope.apps.registration_data.celery_tasks import rdi_dispatcher_task

        program = self.get_object(request, pk)
        if program is None:
            self.message_user(request, "Program not found", messages.ERROR)
            return None
        if not program.business_area.is_rdi_ingest_source_country_workspace_only:
            self.message_user(
                request,
                "Retry CW merge queue is only available for Country Workspace business areas.",
                messages.ERROR,
            )
            return None
        with transaction.atomic():
            rdi = (
                RegistrationDataImport.objects.select_for_update(skip_locked=True)
                .filter(
                    program=program,
                    status__in=(RegistrationDataImport.MERGE_ERROR, RegistrationDataImport.IMPORT_ERROR),
                    country_workspace_id__isnull=False,
                )
                .order_by("import_date", "id")
                .first()
            )
            if rdi is None:
                self.message_user(request, "No failed RDI to retry for this programme", messages.WARNING)
                return None
            rdi.status = RegistrationDataImport.MERGE_SCHEDULED
            rdi.error_message = ""
            rdi.sentry_id = ""
            rdi.save(update_fields=["status", "error_message", "sentry_id"])
        transaction.on_commit(lambda: rdi_dispatcher_task(program))
        self.message_user(request, "CW merge queue retry scheduled")
        return None

    @button(
        permission="payment.add_paymentlist",
    )
    def create_target_population_from_list(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        context = self.get_common_context(request, title="Create TargetPopulation")
        program = Program.objects.get(pk=pk)
        business_area = program.business_area

        payment_plans_by_cycle: dict[str, list[dict]] = {}
        for payment_plan in PaymentPlan.objects.filter(
            cycle__program=program,
            status=PaymentPlan.Status.OPEN,
            plan_type=PaymentList.PlanType.REGULAR,
        ).values("pk", "name", "cycle_id"):
            payment_plans_by_cycle.setdefault(str(payment_plan["cycle_id"]), []).append(
                {"id": str(payment_plan["pk"]), "name": payment_plan["name"]}
            )
        context["payment_plans_by_cycle_json"] = json.dumps(payment_plans_by_cycle)

        if "apply" in request.POST:
            form = CreateTargetPopulationTextForm(request.POST, read_only=True, program=program)
            if request.POST["criteria"] and form.is_valid():
                context["ba_name"] = business_area.name
                context["programme_name"] = program.name
                context["total"] = len(form.cleaned_data["criteria"])

        elif "confirm" in request.POST:
            create_tp_from_list_async_task(request.POST.dict(), str(request.user.pk), str(program.pk))
            message = format_html("Creation of target population <b>{}</b> scheduled.", request.POST["name"])
            messages.success(request, message)
            url = reverse("admin:payment_targetpopulation_changelist")
            return HttpResponseRedirect(url)

        else:
            form = CreateTargetPopulationTextForm(
                initial={
                    "action": "create_tp_from_list_async_task",
                },
                program=program,
            )

        context["form"] = form
        return TemplateResponse(
            request,
            "admin/program/program/create_target_population_from_text.html",
            context,
        )

    @button(permission="account.can_change_area_limits")
    def area_limits(self, request: HttpRequest, pk: int) -> TemplateResponse | HttpResponseRedirect:
        context = self.get_common_context(request, pk, title="Admin Area Limits")
        program: Program = context["original"]
        is_editable = program.partner_access == Program.SELECTED_PARTNERS_ACCESS
        PartnerAreaLimitFormSet = formset_factory(PartnerAreaLimitForm, extra=0, can_delete=True)  # noqa

        if request.method == "POST" and is_editable:
            partner_area_form_set = PartnerAreaLimitFormSet(request.POST, prefix="program_areas")
            if partner_area_form_set.is_valid():
                partners_for_limits_to_update = []
                partners_for_limits_to_delete = []

                for partner_area_form in partner_area_form_set:
                    form_data = partner_area_form.cleaned_data
                    if not form_data:
                        continue

                    partner = form_data["partner"]
                    if form_data.get("DELETE"):
                        partners_for_limits_to_delete.append(partner)
                    else:
                        areas = list(form_data["areas"])
                        partners_for_limits_to_update.append((partner, areas))

                if partners_for_limits_to_delete:
                    AdminAreaLimitedTo.objects.filter(
                        partner__in=partners_for_limits_to_delete, program=program
                    ).delete()

                for partner, areas in partners_for_limits_to_update:
                    program_partner, _ = AdminAreaLimitedTo.objects.get_or_create(
                        partner=partner,
                        program=program,
                    )
                    program_partner.areas.set(areas)

                return HttpResponseRedirect(reverse("admin:program_program_area_limits", args=[pk]))

        admin_area_limits = program.admin_area_limits.select_related("partner").prefetch_related("areas")
        partner_area_data = [
            {
                "partner": area_limit.partner,
                "areas": [str(area.id) for area in area_limit.areas.all()],
            }
            for area_limit in admin_area_limits
        ]

        partner_area_form_set = PartnerAreaLimitFormSet(initial=partner_area_data, prefix="program_areas")

        context["program_area_formset"] = partner_area_form_set
        context["business_area"] = program.business_area
        context["areas"] = Area.objects.filter(
            area_type__country__business_areas__id=program.business_area.id, area_type__area_level__lte=3
        ).select_related("area_type__country")

        # it's only possible to create area limits for partners that have a role in this program
        context["partners"] = (
            Partner.objects.filter(
                Q(role_assignments__program=program)
                | (Q(role_assignments__business_area=program.business_area) & Q(role_assignments__program__isnull=True))
            )
            .exclude(parent__name="UNICEF")
            .select_related("parent")
            .order_by("name")
            .distinct()
        )
        context["program"] = program

        if is_editable:
            return TemplateResponse(request, "admin/program/program/program_area_limits.html", context)
        return TemplateResponse(request, "admin/program/program/program_area_limits_readonly.html", context)

    # Looks unused, but admin_extra_buttons renders it as the "ES Index" dropdown with check_index and reindex_program.
    @choice(permission="account.can_reindex_programs", label="ES Index", change_list=False)
    def es_index_menu(self, button: Any) -> None:
        button.choices = [self.check_index, self.reindex_program]

    @button(permission="account.can_reindex_programs", label="Check Index", visible=False)
    def check_index(self, request: HttpRequest, pk: int) -> HttpResponseRedirect:
        program = Program.objects.get(pk=pk)
        ok, msg = check_program_indexes(str(program.id))
        level = messages.SUCCESS if ok else messages.WARNING
        messages.add_message(request, level, f"{msg}")
        return HttpResponseRedirect(reverse("admin:program_program_change", args=[pk]))

    @button(permission="account.can_reindex_programs", label="Rebuild Index", visible=False)
    def reindex_program(self, request: HttpRequest, pk: int) -> HttpResponse:
        program = Program.objects.get(pk=pk)

        def _rebuild(request: HttpRequest) -> HttpResponseRedirect:
            job = rebuild_program_indexes_async_task(str(program.id), owner=request.user)
            if job is None:
                messages.add_message(
                    request, messages.WARNING, "A rebuild for this program is already running - not queued again."
                )
            else:
                messages.add_message(request, messages.SUCCESS, f"Rebuild scheduled [{job.pk}]AsyncJob")
            return HttpResponseRedirect(reverse("admin:program_program_change", args=[pk]))

        return confirm_action(
            self,
            request,
            _rebuild,
            message="""<h1>DESTRUCTIVE: rebuilds the LIVE Elasticsearch indexes of this program</h1>
            <h3>The current indexes are DELETED first — search and deduplication return empty results
            until repopulation finishes (runs in the background as an AsyncJob). This does NOT touch
            aliases/versions; for mapping changes use the blue-green reindex tooling instead.</h3>
            """,
            pk=pk,
        )

    @button(label="Bulk Upload Individual Photos", permission="program.can_bulk_upload_individual_photos")
    def bulk_upload_individuals_photos(self, request: HttpRequest, pk: int) -> TemplateResponse:
        program = Program.objects.get(pk=pk)
        context: dict = self.get_common_context(request, processed=False)
        context["pk"] = pk
        if request.method == "GET":
            form = BulkUploadIndividualsPhotosForm()
            context["form"] = form
        else:
            form = BulkUploadIndividualsPhotosForm(data=request.POST, files=request.FILES)
            if form.is_valid():
                try:
                    zip_file = form.cleaned_data["file"]
                    file_temp = FileTemp.objects.create(
                        object_id=program.pk,
                        content_type=get_content_type_for_model(program),
                        file=zip_file,
                    )
                    job = AsyncJob.queue_task(
                        job_name=bulk_upload_individuals_photos_action.__name__,
                        program=program,
                        owner=request.user,
                        action="hope.admin.program.bulk_upload_individuals_photos_action",
                        config={"file_id": str(file_temp.pk)},
                        group_key="program",
                        description=f"Bulk upload individuals photos for program {program.pk}",
                    )
                    self.message_user(
                        request,
                        f"Photos import task scheduled [{job.pk}]AsyncJob",
                        messages.SUCCESS,
                    )
                except Exception as e:  # noqa
                    self.message_user(request, f"Error scheduling task: {e}", messages.ERROR)

            else:
                self.message_user(request, "Form validation error", messages.ERROR)
                context["form"] = form
        return TemplateResponse(request, "admin/program/program/bulk_upload_individuals_photos.html", context)


def _collect_zip_entries(data: bytes, job: "AsyncJob") -> tuple[list[tuple[str, str, str]], set[str], list[str]]:
    entries: list[tuple[str, str, str]] = []
    individual_unicef_ids: set[str] = set()
    invalid_filenames: list[str] = []

    try:
        with zipfile.ZipFile(BytesIO(data)) as zf:
            for name in zf.namelist():
                if name.endswith("/"):
                    continue

                filename = Path(name).name
                stem, ext = os.path.splitext(filename)

                if ext.lower() not in (".jpg", ".jpeg"):
                    continue

                individual_unicef_id = stem.strip()
                if not individual_unicef_id.startswith("IND-"):
                    invalid_filenames.append(filename)
                    continue

                entries.append((name, filename, individual_unicef_id))
                individual_unicef_ids.add(individual_unicef_id)
    except zipfile.BadZipFile as exc:
        job.errors = {"file": f"Invalid ZIP archive: {exc}"}
        job.save(update_fields=["errors"])
        raise ValueError(f"Invalid ZIP archive: {exc}") from exc

    return entries, individual_unicef_ids, invalid_filenames


def bulk_upload_individuals_photos_action(job: "AsyncJob") -> int:
    """Update individual photos from the ZIP attached to this job.

    - Collect all JPEG filenames (IND-...*.jpg) from job.file.file.
    - Bulk-load Individuals by their unicef_id (or your ID field).
    - Save each image into individual.photo.
    - Store errors in job.errors.
    """
    job.errors = {}

    file_id = job.config.get("file_id")
    file = FileTemp.objects.filter(pk=file_id).first()
    if not file:
        job.errors = {"file": "This job requires the file."}
        job.save(update_fields=["errors"])
        raise ValueError("BulkUploadIndividualsPhotosJob requires a file.")

    file_field = file.file
    missing_individuals: list[str] = []
    updated_count = 0

    # read ZIP once into memory
    with file_field.open("rb") as f:
        data = f.read()

    entries, individual_unicef_ids, invalid_filenames = _collect_zip_entries(data, job)

    if not entries:
        job.errors = {"file": "No valid JPEG files found in archive."}
        job.save(update_fields=["errors"])
        return 0

    individuals = (
        Individual.objects.filter(program=job.program, unicef_id__in=individual_unicef_ids)
        .select_related("program__business_area")
        .only("id", "unicef_id", "photo", "program")
    )

    individuals_by_unicef_id = {ind.unicef_id: ind for ind in individuals}

    with zipfile.ZipFile(BytesIO(data)) as zf:
        for member_name, filename, individual_id in entries:
            individual = individuals_by_unicef_id.get(individual_id)
            if not individual:
                missing_individuals.append(filename)
                continue

            with zf.open(member_name) as img_fp:
                img_bytes = img_fp.read()

            individual.photo.save(
                filename,
                ContentFile(img_bytes),
                save=True,
            )
            updated_count += 1

    if invalid_filenames:
        job.errors["invalid_filenames"] = sorted(set(invalid_filenames))
    if missing_individuals:
        job.errors["missing_individuals"] = sorted(set(missing_individuals))
    job.save(update_fields=["errors"])

    if not updated_count:
        raise ValueError(f"None photos matched to an individual: {job.errors}")
    return updated_count

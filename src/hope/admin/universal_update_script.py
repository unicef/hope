from typing import Any, Iterator

from admin_extra_buttons.buttons import StandardButton
from admin_extra_buttons.decorators import button
from adminfilters.autocomplete import AutoCompleteFilter
from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import AutocompleteSelect, FilteredSelectMultiple
from django.contrib.postgres.forms import SimpleArrayField
from django.db.models import Q, QuerySet
from django.db.models.fields.related import ForeignKey
from django.forms import ModelChoiceField
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse

from hope.admin.utils import HOPEModelAdminBase
from hope.apps.universal_update_script.celery_tasks import (
    generate_universal_individual_update_template_async_task,
    run_universal_individual_update_async_task,
)
from hope.apps.universal_update_script.universal_individual_update_service.all_updatable_fields import (
    household_fields,
    individual_fields,
)
from hope.models import AccountType, DocumentType, FlexibleAttribute, Program, UniversalUpdate

PROGRAM_AUTOCOMPLETE_URL_SUFFIX = "program_autocomplete"
CountryFilter = AutoCompleteFilter.factory(title="Country")


def format_flex_field_label(name: str, label: dict[str, Any] | None) -> str:
    english_label = (label or {}).get("English(EN)")
    if english_label:
        return f"{english_label} ({name})"
    return name


def format_program_label(program: Program) -> str:
    """Disambiguate same-named programmes across business areas."""
    return f"{program.name} — {program.business_area.name} ({program.code})"


class ProgramAutocompleteSelect(AutocompleteSelect):
    """Program autocomplete scoped to UniversalUpdateAdmin.

    The stock admin autocomplete is served by ProgramAdmin, which lists removed
    programmes (SoftDeletableAdminMixin uses ``all_objects``) — picking one then
    fails save validation. This widget targets a UniversalUpdateAdmin-local
    endpoint backed by ``Program.objects``, so only saveable programmes appear.
    """

    def get_url(self) -> str:
        meta = UniversalUpdate._meta
        return reverse(f"admin:{meta.app_label}_{meta.model_name}_{PROGRAM_AUTOCOMPLETE_URL_SUFFIX}")


class ProgramChoiceField(forms.ModelChoiceField):
    """Programme choice field whose option labels carry the business area."""

    def label_from_instance(self, obj: Any) -> str:
        return format_program_label(obj)


class ArrayFieldFilteredSelectMultiple(FilteredSelectMultiple):
    def format_value(self, value: str | tuple | list) -> list[str]:
        """Return selected values as a list."""
        if value is None and self.allow_multiple_selected:
            return []
        if self.allow_multiple_selected:
            value = value.split(",")

        if not isinstance(value, tuple | list):
            value = [value]

        return [str(v) if v is not None else "" for v in value]


class UniversalUpdateAdminForm(forms.ModelForm):
    individual_fields = SimpleArrayField(
        base_field=forms.CharField(max_length=255),
        widget=ArrayFieldFilteredSelectMultiple("Individual Fields", is_stacked=False),
        required=False,
    )
    individual_flex_fields_fields = SimpleArrayField(
        base_field=forms.CharField(max_length=255),
        widget=ArrayFieldFilteredSelectMultiple("Individual Flex Fields", is_stacked=False),
        required=False,
    )

    household_flex_fields_fields = SimpleArrayField(
        base_field=forms.CharField(max_length=255),
        widget=ArrayFieldFilteredSelectMultiple("Household Flex Fields", is_stacked=False),
        required=False,
    )
    household_fields = SimpleArrayField(
        base_field=forms.CharField(max_length=255),
        widget=ArrayFieldFilteredSelectMultiple("Household Fields", is_stacked=False),
        required=False,
    )

    class Meta:
        model = UniversalUpdate
        fields = (
            "individual_fields",
            "individual_flex_fields_fields",
            "household_fields",
            "household_flex_fields_fields",
            "document_types",
            "account_types",
            "template_file",
            "update_file",
            "program",
            "backup_snapshot",
            "saved_logs",
            "unicef_ids",
        )
        widgets = {
            "document_types": FilteredSelectMultiple("Document Types", is_stacked=False),
            "account_types": FilteredSelectMultiple("Account Types", is_stacked=False),
        }

    def __init__(self, *args: list[Any], **kwargs: dict[Any, Any]) -> None:
        super().__init__(*args, **kwargs)  # type: ignore
        self.fields["individual_fields"].widget.choices = list(self.get_dynamic_individual_fields_choices())
        self.fields["individual_flex_fields_fields"].widget.choices = list(
            self.get_dynamic_individual_flex_fields_choices()
        )
        self.fields["household_flex_fields_fields"].widget.choices = list(
            self.get_dynamic_household_flex_fields_choices()
        )
        self.fields["household_fields"].widget.choices = list(self.get_dynamic_household_fields_choices())
        self.fields["document_types"].queryset = self.get_dynamic_document_types_queryset()
        self.fields["account_types"].queryset = self.get_dynamic_account_types_queryset()

    def get_dynamic_individual_fields_choices(self) -> Iterator[tuple[str, str]]:
        for field_data in individual_fields.values():
            yield (field_data[0], field_data[0])

    def _get_flex_field_choices(self, associated_with: int) -> Iterator[tuple[str, str]]:
        choices: dict[str, str] = {}
        for name, label in (
            FlexibleAttribute.objects.filter(associated_with=associated_with)
            .exclude(type__in=[FlexibleAttribute.IMAGE, FlexibleAttribute.PDU])
            .values_list("name", "label")
        ):
            choices[name] = format_flex_field_label(name, label)
        yield from choices.items()

    def get_dynamic_individual_flex_fields_choices(self) -> Iterator[tuple[str, str]]:
        return self._get_flex_field_choices(FlexibleAttribute.ASSOCIATED_WITH_INDIVIDUAL)

    def get_dynamic_household_fields_choices(self) -> Iterator[tuple[str, str]]:
        for column_name, field_data in household_fields.items():
            yield (field_data[0], column_name)

    def get_dynamic_household_flex_fields_choices(self) -> Iterator[tuple[str, str]]:
        return self._get_flex_field_choices(FlexibleAttribute.ASSOCIATED_WITH_HOUSEHOLD)

    def get_dynamic_document_types_queryset(self) -> QuerySet[DocumentType]:
        return DocumentType.objects.all()

    def get_dynamic_account_types_queryset(self) -> QuerySet[AccountType]:
        return AccountType.objects.all()


@admin.register(UniversalUpdate)
class UniversalUpdateAdmin(HOPEModelAdminBase):
    form = UniversalUpdateAdminForm
    filter_horizontal = (
        "document_types",
        "account_types",
    )
    list_display = ("id", "program", "update_file", "created_at", "updated_at")
    list_filter = (("program__business_area", CountryFilter), "created_at")
    date_hierarchy = "created_at"
    ordering = ("-created_at",)
    list_select_related = ("program", "program__business_area")
    readonly_fields = (
        "saved_logs",
        "logs_property",
        "backup_snapshot",
        "task_statuses",
        "template_file",
        "celery_tasks_results_ids",
    )
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "program",
                    "template_file",
                    "update_file",
                ),
            },
        ),
        (
            "Field Configuration",
            {
                "fields": (
                    "individual_fields",
                    "individual_flex_fields_fields",
                    "household_flex_fields_fields",
                    "household_fields",
                    "document_types",
                    "account_types",
                ),
            },
        ),
        (
            "Unicef IDs (Template Filter)",
            {
                "classes": ("collapse",),
                "fields": ("unicef_ids",),
            },
        ),
        (
            "Logs",
            {
                "classes": ("collapse",),
                "fields": ("logs_property",),
            },
        ),
        (
            "Backup",
            {
                "classes": ("collapse",),
                "fields": ("backup_snapshot",),
            },
        ),
        (
            "Diagnostics",
            {
                "classes": ("collapse",),
                "fields": (
                    "task_statuses",
                    "celery_tasks_results_ids",
                ),
            },
        ),
    )

    def formfield_for_foreignkey(
        self, db_field: ForeignKey, request: HttpRequest, **kwargs: Any
    ) -> ModelChoiceField | None:
        if db_field.name == "program":
            kwargs["queryset"] = Program.objects.select_related("business_area")
            kwargs["widget"] = ProgramAutocompleteSelect(db_field, self.admin_site)
            kwargs["form_class"] = ProgramChoiceField
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_urls(self) -> list[Any]:
        info = self.model._meta.app_label, self.model._meta.model_name
        custom_urls = [
            path(
                "program-autocomplete/",
                self.admin_site.admin_view(self.program_autocomplete_view),
                name=f"{info[0]}_{info[1]}_{PROGRAM_AUTOCOMPLETE_URL_SUFFIX}",
            ),
        ]
        return custom_urls + super().get_urls()

    def program_autocomplete_view(self, request: HttpRequest) -> JsonResponse:
        # Backed by Program.objects (excludes removed/invisible) so the picker
        # only ever offers programmes that will pass save validation.
        page_size = 20
        programs = Program.objects.select_related("business_area").order_by("business_area__name", "name", "code")
        if term := request.GET.get("term"):
            # AND the words, OR across name / code / business area — mirrors the
            # multi-word behaviour of the stock admin autocomplete search.
            for word in term.split():
                programs = programs.filter(
                    Q(name__icontains=word) | Q(code__icontains=word) | Q(business_area__name__icontains=word)
                )
        try:
            page = max(int(request.GET.get("page", 1)), 1)
        except (TypeError, ValueError):
            page = 1
        start = (page - 1) * page_size
        chunk = list(programs[start : start + page_size + 1])
        results = [{"id": str(program.pk), "text": format_program_label(program)} for program in chunk[:page_size]]
        return JsonResponse({"results": results, "pagination": {"more": len(chunk) > page_size}})

    def logs_property(self, obj: UniversalUpdate) -> str:
        return obj.logs or "-"

    logs_property.short_description = "Live Logs"

    def task_statuses(self, obj: UniversalUpdate) -> dict:
        return {job.job_name: job.task_status for job in obj.async_jobs}

    task_statuses.short_description = "Task Statuses"

    def celery_tasks_results_ids(self, obj: UniversalUpdate) -> dict:
        return {
            job.job_name: job.curr_async_result_id for job in obj.async_jobs.exclude(curr_async_result_id__isnull=True)
        }

    celery_tasks_results_ids.short_description = "Async Result IDs"

    @staticmethod
    def start_universal_update_task_visible(btn: StandardButton) -> bool:
        universal_update = get_object_or_404(UniversalUpdate, pk=btn.request.resolver_match.kwargs["object_id"])
        return bool(universal_update.update_file)

    @button(
        label="Generate Excel Template",
        permission="universal_update_script.can_generate_universal_update_template",
    )
    def generate_xlsx_template(self, request: HttpRequest, pk: str) -> None:
        generate_universal_individual_update_template_async_task(pk)
        self.message_user(request, "Generating Excel Template Task Scheduled")

    @button(
        label="Start Universal Update Task",
        permission="universal_update_script.can_run_universal_update",
        visible=start_universal_update_task_visible,
        html_attrs={"style": "background-color:#44AA44;color:black"},
    )
    def start_universal_update_task(self, request: HttpRequest, pk: str) -> None:
        run_universal_individual_update_async_task(pk)
        self.message_user(request, "Universal individual update task scheduled")

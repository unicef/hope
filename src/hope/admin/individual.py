import logging
from typing import Any, Iterable
from uuid import UUID

from admin_extra_buttons.decorators import button
from adminfilters.autocomplete import AutoCompleteFilter, LinkedAutoCompleteFilter
from adminfilters.combo import ChoicesFieldComboFilter
from adminfilters.depot.widget import DepotManager
from adminfilters.querystring import QueryStringFilter
from adminfilters.value import ValueFilter
from django.contrib import admin, messages
from django.db import Error, transaction
from django.db.models import Count, QuerySet
from django.db.models.fields.related import ForeignKey
from django.forms import ModelChoiceField
from django.http import HttpRequest, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from smart_admin.mixins import FieldsetMixin as SmartFieldsetMixin

from hope.admin.utils import (
    AutocompleteForeignKeyMixin,
    BusinessAreaForIndividualCollectionListFilter,
    CountryWorkspaceGuardedActionsMixin,
    FieldPkCursorPaginatorAdmin,
    HOPEModelAdminBase,
    LastSyncDateResetMixin,
    LinkedObjectsManagerMixin,
    RdiMergeStatusAdminMixin,
    SoftDeletableAdminMixin,
    UnicefIdSearchMixin,
    ViewOnUiMixin,
)
from hope.apps.household.celery_tasks import revalidate_phone_number_async_task
from hope.apps.household.services.household_recalculate_data import (
    RECALCULATION_INDIVIDUAL_FIELDS,
    recalculate_data,
)
from hope.apps.program.signals import adjust_program_size
from hope.apps.registration_data.services.hde_individual_sync import (
    BIOGRAPHIC_FIELDS,
    belong_to_country_workspace,
    notify_individuals_deleted,
    notify_individuals_updated,
)
from hope.apps.utils.security import is_root
from hope.models import (
    Account,
    BusinessArea,
    Household,
    Individual,
    IndividualCollection,
    IndividualIdentity,
    IndividualRoleInHousehold,
)

logger = logging.getLogger(__name__)


class IndividualAccountInline(AutocompleteForeignKeyMixin, admin.TabularInline):
    model = Account
    extra = 0
    fields = ("account_type", "financial_institution", "number", "data", "view_link")

    readonly_fields = ("view_link",)

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return Account.all_objects.select_related("financial_institution")

    def view_link(self, obj: Any) -> str:
        if obj.pk:
            url = reverse("admin:payment_account_change", args=[obj.pk])
            return format_html('<a href="{}" target="_blank">View</a>', url)
        return ""

    view_link.short_description = "View"


@admin.register(Individual)
class IndividualAdmin(
    CountryWorkspaceGuardedActionsMixin,
    UnicefIdSearchMixin,
    ViewOnUiMixin,
    SoftDeletableAdminMixin,
    LastSyncDateResetMixin,
    LinkedObjectsManagerMixin,
    SmartFieldsetMixin,
    RdiMergeStatusAdminMixin,
    FieldPkCursorPaginatorAdmin,
    HOPEModelAdminBase,
):
    # Custom template to merge AdminAdvancedFiltersMixin and ExtraButtonsMixin
    advanced_change_list_template = "admin/household/advanced_filters_extra_buttons_change_list.html"
    cursor_ordering_field = "unicef_id"
    unicef_id_search_map = {"IND": "unicef_id", "HH": "household__unicef_id"}

    list_display = (
        "unicef_id",
        "given_name",
        "family_name",
        "sex",
        "relationship",
        "birth_date",
        "marital_status",
        "duplicate",
        "withdrawn",
        "household",
        "business_area",
        "program",
        "registration_data_import",
        "rdi_merge_status",
    )
    advanced_filter_fields = (
        "updated_at",
        "last_sync_at",
        "deduplication_golden_record_status",
        "deduplication_batch_status",
        "duplicate",
        ("business_area__name", "business area"),
    )

    search_fields = (
        "family_name",
        "unicef_id",
        "household__unicef_id",
        "given_name",
        "family_name",
        "full_name",
    )
    readonly_fields = ("created_at", "updated_at", "registration_data_import", "detail_id", "originating_id")
    exclude = ("created_at", "updated_at")
    list_filter = (
        DepotManager,
        QueryStringFilter,
        ("deduplication_golden_record_status", ChoicesFieldComboFilter),
        ("deduplication_batch_status", ChoicesFieldComboFilter),
        ("business_area", LinkedAutoCompleteFilter.factory(parent=None)),
        ("program", LinkedAutoCompleteFilter.factory(parent="business_area")),
        (
            "registration_data_import",
            LinkedAutoCompleteFilter.factory(parent="program"),
        ),
        "sex",
        "relationship",
        "marital_status",
        "duplicate",
        "withdrawn",
        "updated_at",
        "last_sync_at",
    )
    fieldsets = [
        (
            None,
            {
                "fields": (
                    (
                        "full_name",
                        "withdrawn",
                        "duplicate",
                        "is_removed",
                    ),
                    ("sex", "birth_date", "marital_status"),
                    ("unicef_id",),
                    ("household", "relationship"),
                    ("program", "business_area"),
                )
            },
        ),
        (
            "Dates",
            {
                "classes": ("collapse",),
                "fields": (
                    ("created_at", "updated_at"),
                    "last_sync_at",
                    "removed_date",
                    "withdrawn_date",
                    "duplicate_date",
                ),
            },
        ),
        (
            "Registration",
            {
                "classes": ("collapse",),
                "fields": (
                    "registration_data_import",
                    "first_registration_date",
                    "last_registration_date",
                    "detail_id",
                    "originating_id",
                ),
            },
        ),
        ("Others", {"classes": ("collapse",), "fields": ("__others__",)}),
    ]
    actions = [
        "count_queryset",
        "revalidate_phone_number_sync",
        "revalidate_phone_number_async",
    ]
    country_workspace_guarded_actions = ("mass_update", "bulk_update", "byrows_update", "merge")
    inlines = [IndividualAccountInline]
    show_full_result_count = False
    show_query_result_count = False

    def get_readonly_fields(self, request: HttpRequest, obj: Individual | None = None) -> tuple[str, ...]:
        readonly_fields = tuple(super().get_readonly_fields(request, obj))
        if obj and belong_to_country_workspace(Individual.all_objects.filter(pk=obj.pk)):
            # HDE keeps the individual under the program, and only merged ones. It is not told when these change.
            readonly_fields += ("program", "business_area", "rdi_merge_status")
            if obj.is_removed:
                # HDE gets no updates of soft-deleted individuals, not even once they are restored.
                readonly_fields += tuple(sorted(BIOGRAPHIC_FIELDS))
        return readonly_fields

    def save_model(self, request: HttpRequest, obj: Individual, form: Any, change: bool) -> None:
        recalculation_needed = bool(RECALCULATION_INDIVIDUAL_FIELDS.intersection(form.changed_data))
        super().save_model(request, obj, form, change)
        if BIOGRAPHIC_FIELDS.intersection(form.changed_data):
            notify_individuals_updated(Individual.objects.filter(pk=obj.pk))
        if not recalculation_needed:
            return
        if obj.household:
            recalculate_data(obj.household)
        adjust_program_size(obj.program)

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet) -> None:
        # The admin action opens no transaction. Unit tests don't show that: the `db` fixture is already in one.
        with transaction.atomic():
            notify_individuals_deleted(queryset)
            super().delete_queryset(request, queryset)

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return (
            super()
            .get_queryset(request)
            .select_related(
                "household",
                "registration_data_import",
                "individual_collection",
                "program__data_collecting_type",
                "business_area",
            )
        )

    def frontend_url(self, obj: Individual) -> str | None:
        section = "people" if obj.program.is_social_worker_program else "individuals"
        return f"/{obj.business_area.slug}/programs/{obj.program.code}/population/{section}/{obj.id}"

    def formfield_for_foreignkey(
        self, db_field: ForeignKey, request: HttpRequest, **kwargs: Any
    ) -> ModelChoiceField | None:
        if db_field.name == "household":
            kwargs["queryset"] = Household.all_objects.all()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @button(permission="household.view_individual")
    def household_members(self, request: HttpRequest, pk: UUID) -> HttpResponseRedirect:
        obj = Individual.all_merge_status_objects.get(pk=pk)
        url = reverse("admin:household_individual_changelist")
        if obj.household is None:
            self.message_user(request, "This individual is not assigned to any household.", level="warning")
            return HttpResponseRedirect(url)
        return HttpResponseRedirect(f"{url}?household__id__exact={obj.household.id}")

    @button(
        html_attrs={"class": "aeb-green"},
        permission=lambda request, obj, handler: (
            is_root(request) and request.user.has_perm("household.individual_sanity_check")
        ),
    )
    def sanity_check(self, request: HttpRequest, pk: UUID) -> TemplateResponse:
        context = self.get_common_context(request, pk, title="Sanity Check")
        obj = context["original"]
        context["roles"] = obj.households_and_roles(manager="all_objects").all()
        context["duplicates"] = Individual.all_objects.filter(unicef_id=obj.unicef_id)

        return TemplateResponse(request, "admin/household/individual/sanity_check.html", context)

    def revalidate_phone_number_sync(self, request: HttpRequest, queryset: QuerySet) -> None:
        try:
            ids = list(queryset.values_list("id", flat=True))
            revalidate_phone_number_async_task(ids)
            self.message_user(request, f"Updated {len(ids)} records", messages.SUCCESS)
        except Error as e:
            self.message_user(request, str(e), messages.ERROR)

    revalidate_phone_number_sync.short_description = "Re-validate phone number (sync)"

    def revalidate_phone_number_async(self, request: HttpRequest, queryset: QuerySet) -> None:
        revalidate_phone_number_async_task(list(queryset.values_list("id", flat=True)))
        self.message_user(request, "Updating in progress", messages.SUCCESS)

    revalidate_phone_number_async.short_description = "Re-validate phone number (async)"


class InputFilter(admin.SimpleListFilter):
    template: str = "admin/household/individual/business_area_slug_input_filter.html"

    def lookups(self, request: HttpRequest, model_admin: Any) -> Iterable[tuple[Any, str]] | None:
        return [(None, "")]


class BusinessAreaSlugFilter(InputFilter):
    parameter_name: str = "individual__business_area_slug"
    title: str = str(_("Business Area Slug"))

    def queryset(self, request: HttpRequest, queryset: QuerySet) -> QuerySet:
        if self.value() is not None:
            return queryset.filter(individual__business_area__slug=self.value())
        return queryset


@admin.register(IndividualRoleInHousehold)
class IndividualRoleInHouseholdAdmin(
    UnicefIdSearchMixin,
    SoftDeletableAdminMixin,
    LastSyncDateResetMixin,
    FieldPkCursorPaginatorAdmin,
    HOPEModelAdminBase,
    RdiMergeStatusAdminMixin,
):
    cursor_ordering_field = "pk"
    search_fields = ("individual__unicef_id", "household__unicef_id")
    unicef_id_search_map = {"IND": "individual__unicef_id", "HH": "household__unicef_id"}
    list_display = ("individual", "household", "role", "is_removed")
    list_filter = (
        DepotManager,
        QueryStringFilter,
        BusinessAreaSlugFilter,
        "role",
    )
    show_full_result_count = False
    show_query_result_count = False

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return (
            super()
            .get_queryset(request)
            .select_related("individual", "household")
            .only(
                "id",
                "role",
                "is_removed",
                "individual__unicef_id",
                "household__unicef_id",
            )
        )

    def formfield_for_foreignkey(
        self, db_field: ForeignKey, request: HttpRequest, **kwargs: Any
    ) -> ModelChoiceField | None:
        if db_field.name == "individual":
            kwargs["queryset"] = Individual.all_objects.all()
        if db_field.name == "household":
            kwargs["queryset"] = Household.all_objects.all()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(IndividualIdentity)
class IndividualIdentityAdmin(
    UnicefIdSearchMixin, FieldPkCursorPaginatorAdmin, HOPEModelAdminBase, RdiMergeStatusAdminMixin
):
    list_display = (
        "number",
        "partner",
        "individual",
    )
    list_filter = (
        ("individual__unicef_id", ValueFilter.factory(label="Individual's UNICEF Id")),
        ("partner", AutoCompleteFilter),
    )
    cursor_ordering_field = "pk"
    search_fields = ("number", "individual__unicef_id")
    unicef_id_search_map = {"IND": "individual__unicef_id"}
    id_like_search_fields = ("number",)
    show_query_result_count = False

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return super().get_queryset(request).select_related("individual", "partner", "copied_from", "country")

    def formfield_for_foreignkey(
        self, db_field: ForeignKey, request: HttpRequest, **kwargs: Any
    ) -> ModelChoiceField | None:
        if db_field.name == "individual":
            kwargs["queryset"] = Individual.all_objects.all()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class IndividualRepresentationInline(admin.TabularInline):
    model = Individual
    extra = 0
    fields = ("unicef_id", "program")
    readonly_fields = ("unicef_id", "program")
    show_change_link = True
    can_delete = False
    verbose_name_plural = "Individual representations"

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return (
            Individual.all_objects.select_related("program").all().only("unicef_id", "copied_from", "program__name")
        )  # pragma: no cover

    def has_add_permission(self, request: HttpRequest, obj: Individual | None = None) -> bool:
        return False  # Disable adding new individual representations inline


@admin.register(IndividualCollection)
class IndividualCollectionAdmin(CountryWorkspaceGuardedActionsMixin, AutocompleteForeignKeyMixin, admin.ModelAdmin):
    list_display = (
        "unicef_id",
        "business_area",
        "number_of_representations",
    )
    search_fields = ("unicef_id",)
    list_filter = [BusinessAreaForIndividualCollectionListFilter]
    # Both can delete a collection, and its individuals are hard-deleted with it.
    country_workspace_guarded_actions = ("delete_selected", "merge")
    inlines = [IndividualRepresentationInline]
    show_full_result_count = False

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return super().get_queryset(request).annotate(representations_count=Count("individuals"))

    def get_individuals_changed_by_action(self, queryset: QuerySet) -> QuerySet[Individual]:
        return Individual.all_objects.filter(individual_collection__in=queryset)

    def has_delete_permission(self, request: HttpRequest, obj: IndividualCollection | None = None) -> bool:
        if obj and belong_to_country_workspace(Individual.all_objects.filter(individual_collection=obj)):
            return False
        return super().has_delete_permission(request, obj)

    def number_of_representations(self, obj: Any) -> int:
        return obj.representations_count

    def business_area(self, obj: IndividualCollection) -> BusinessArea | None:
        return obj.business_area

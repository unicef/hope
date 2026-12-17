from typing import Any

from adminfilters.autocomplete import AutoCompleteFilter
from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from hope.admin.utils import (
    AutocompleteForeignKeyMixin,
    FieldPkCursorPaginatorAdmin,
    HOPEModelAdminBase,
    UnicefIdSearchMixin,
)
from hope.models import (
    Account,
    AccountAttachment,
    AccountType,
    BusinessArea,
    DeliveryMechanism,
    DeliveryMechanismConfig,
    Program,
)


class AccountAttachmentInline(AutocompleteForeignKeyMixin, admin.TabularInline):
    model = AccountAttachment
    extra = 0
    fields = ("title", "file", "extra", "uploaded_at", "created_by", "view_link")

    readonly_fields = ("uploaded_at", "created_by", "view_link")

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return AccountAttachment.objects.select_related("created_by")

    def view_link(self, obj: Any) -> str:
        if obj.pk:
            url = reverse("admin:payment_accountattachment_change", args=[obj.pk])
            return format_html('<a href="{}" target="_blank">View</a>', url)
        return ""

    view_link.short_description = "View"


@admin.register(Account)
class AccountAdmin(UnicefIdSearchMixin, FieldPkCursorPaginatorAdmin, HOPEModelAdminBase):
    cursor_ordering_field = "-created_at"
    list_display = (
        "individual",
        "number",
        "get_business_area",
        "get_program",
        "account_type",
        "is_unique",
        "rdi_merge_status",
    )
    readonly_fields = (
        "id",
        "rdi_merge_status",
        "created_at",
        "updated_at",
        "signature_hash",
        "individual",
        "account_type",
        "financial_institution",
        "number",
        "data",
        "unique_key",
        "is_unique",
    )
    search_fields = (
        "number",
        "individual__unicef_id",
    )
    unicef_id_search_map = {"IND": "individual__unicef_id"}
    id_like_search_fields = ("number",)
    list_filter = (
        ("individual__program__business_area", AutoCompleteFilter),
        ("individual__program", AutoCompleteFilter),
        ("individual", AutoCompleteFilter),
        ("financial_institution", AutoCompleteFilter),
        ("account_type", AutoCompleteFilter),
        "is_unique",
        "rdi_merge_status",
    )
    show_full_result_count = False
    show_query_result_count = False
    inlines = (AccountAttachmentInline,)

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return (
            self.model.all_objects.get_queryset()
            .select_related("individual__program__business_area", "account_type")
            .only(
                "id",
                "number",
                "is_unique",
                "individual__unicef_id",
                "individual__program__name",
                "individual__program__business_area__name",
                "account_type__key",
            )
        )

    def get_business_area(self, obj: Account) -> BusinessArea:
        return obj.individual.program.business_area

    def get_program(self, obj: Account) -> Program:
        return obj.individual.program

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


@admin.register(DeliveryMechanism)
class DeliveryMechanismAdmin(HOPEModelAdminBase):
    list_display = ("code", "name", "is_active", "transfer_type", "account_type")
    search_fields = ("code", "name")
    list_filter = ("is_active", "transfer_type")
    readonly_fields = (
        "id",
        "created_at",
        "updated_at",
        "payment_gateway_id",
        "code",
        "name",
        "is_active",
        "transfer_type",
        "account_type",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


@admin.register(AccountType)
class AccountTypeAdmin(HOPEModelAdminBase):
    list_display = ("key", "unique_fields", "payment_gateway_id")
    search_fields = ("key", "payment_gateway_id")
    readonly_fields = ("key",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


@admin.register(DeliveryMechanismConfig)
class DeliveryMechanismConfigAdmin(HOPEModelAdminBase):
    list_display = (
        "id",
        "delivery_mechanism",
        "fsp",
        "country",
    )
    search_fields = ("code",)
    list_filter = (
        ("delivery_mechanism", AutoCompleteFilter),
        ("fsp", AutoCompleteFilter),
        ("country", AutoCompleteFilter),
    )
    readonly_fields = ("required_fields", "fsp", "delivery_mechanism", "country")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

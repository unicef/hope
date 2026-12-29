from __future__ import annotations

from functools import wraps
import json
import re
from typing import TYPE_CHECKING, Any, NamedTuple, TypeVar, override

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID

    from admin_extra_buttons.buttons import StandardButton
    from django.contrib.admin.options import ActionLocation
    from django.core.paginator import Paginator
    from django.db.models.fields import Field
    from django.forms.fields import Field as FormField
    from django.http import HttpRequest, HttpResponse

from admin_cursor_paginator import CursorPaginatorAdmin
from admin_cursor_paginator.cursor import Cursor, decode_cursor, encode_value
from admin_cursor_paginator.paginator import AdminCursorPage, AdminCursorPaginator
from admin_extra_buttons.decorators import button, link
from admin_extra_buttons.mixins import ExtraButtonsMixin, confirm_action
from adminactions.helpers import AdminActionPermMixin
from adminfilters.mixin import AdminFiltersMixin
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.options import get_content_type_for_model
from django.contrib.admin.views.main import PAGE_VAR, SEARCH_VAR
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Model, OneToOneRel, Q, QuerySet
from django.db.models.functions import Collate
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.functional import cached_property
from jsoneditor.forms import JSONEditor
from smart_admin.mixins import DisplayAllMixin as SmartDisplayAllMixin

from hope.apps.administration.widgets import JsonWidget
from hope.apps.payment.utils import generate_cache_key, get_link
from hope.apps.registration_data.services.hde_individual_sync import belong_to_country_workspace
from hope.apps.utils.security import is_root
from hope.models import AsyncJob, BusinessArea, Individual, PaymentList

if TYPE_CHECKING:
    from django.contrib.admin import ModelAdmin
    from django.contrib.admin.options import _FieldGroups


class SoftDeletableAdminMixin(admin.ModelAdmin):
    def get_queryset(self, request: HttpRequest) -> QuerySet:
        qs = self.model.all_objects.get_queryset()
        ordering = self.get_ordering(request)
        if ordering:
            qs = qs.order_by(*ordering)
        return qs

    def get_list_filter(self, request: HttpRequest) -> tuple:
        return tuple(list(super().get_list_filter(request)) + ["is_removed"])


class RdiMergeStatusAdminMixin(admin.ModelAdmin):
    def get_list_filter(self, request: HttpRequest) -> tuple:
        return tuple(list(super().get_list_filter(request)) + ["rdi_merge_status"])


class JSONWidgetMixin:
    json_enabled = False

    def formfield_for_dbfield(self, db_field: Field, request: HttpRequest, **kwargs: Any) -> FormField | None:
        if db_field.get_internal_type() == "JSONField":
            if is_root(request) or settings.DEBUG or self.json_enabled:
                kwargs = {"widget": JSONEditor}
            else:
                kwargs = {"widget": JsonWidget}
            return db_field.formfield(**kwargs)
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class LastSyncDateResetMixin:
    @button(
        permission=lambda request, obj, handler: (
            is_root(request) and request.user.has_perm(f"{handler.model_admin.model._meta.app_label}.reset_sync_date")
        )
    )
    def reset_sync_date(self, request: HttpRequest) -> HttpResponse | None:
        if request.method == "POST":
            self.get_queryset(request).update(last_sync_at=None)
        else:
            return confirm_action(
                self,
                request,
                self.reset_sync_date,
                message="Continuing will reset all records last_sync_date field.",
                success_message="Successfully executed",
                title="aaaaa",
            )
        return None

    @button(
        label="reset sync date",
        permission=lambda request, obj, handler: (
            is_root(request) and (obj is not None and request.user.has_perm(f"{obj._meta.app_label}.reset_sync_date"))
        ),
    )
    def reset_sync_date_single(self, request: HttpRequest, pk: UUID) -> HttpResponse | None:
        if request.method == "POST":
            self.get_queryset(request).filter(id=pk).update(last_sync_at=None)
        else:
            return confirm_action(
                self,
                request,
                self.reset_sync_date,
                message="Continuing will reset last_sync_date field.",
                success_message="Successfully executed",
            )
        return None


class HopeModelAdminMixin(ExtraButtonsMixin, SmartDisplayAllMixin, AdminActionPermMixin, AdminFiltersMixin):
    pass


_ModelT = TypeVar("_ModelT", bound=Model)


class AutocompleteForeignKeyMixin:
    """Automatically use autocomplete widgets for all ForeignKey (and M2M) fields.

    - Related model admin has ``search_fields`` → autocomplete widget.
    - Related model admin exists but has no ``search_fields`` → raw id widget.
    - Fields already handled by ``filter_horizontal`` / ``filter_vertical`` are
      left untouched so they keep their multi-select widget.

    Set ``autocomplete_exclude_fields`` to field names that must stay as plain
    ``<select>`` widgets — useful when ``formfield_for_foreignkey`` or ``get_form``
    restricts a queryset that the autocomplete widget would bypass.
    """

    autocomplete_exclude_fields: tuple[str, ...] = ()

    def _related_admin_fields(self, request: HttpRequest) -> tuple[set[str], set[str]]:
        """Return (autocomplete_fields, raw_id_fields) computed from FK/M2M relations."""
        autocomplete: set[str] = set()
        raw_id: set[str] = set()
        filter_h = set(getattr(self, "filter_horizontal", ()) or ())
        filter_v = set(getattr(self, "filter_vertical", ()) or ())
        for field in self.model._meta.get_fields():
            if field.auto_created:
                continue
            if not hasattr(field, "related_model") or not field.related_model:
                continue
            if field.one_to_many:
                continue
            if field.many_to_many and field.name in (filter_h | filter_v):
                continue
            model_admin = self.admin_site._registry.get(field.related_model)
            if model_admin is None:
                continue
            if getattr(model_admin, "search_fields", None):
                autocomplete.add(field.name)
            elif not field.many_to_many:
                # M2M without search_fields can't use raw_id_fields — skip
                raw_id.add(field.name)
        return autocomplete, raw_id

    def get_autocomplete_fields(self, request: HttpRequest) -> list[str]:
        result = set(super().get_autocomplete_fields(request))
        autocomplete, _ = self._related_admin_fields(request)
        result.update(autocomplete)
        return list(result - set(self.autocomplete_exclude_fields))

    def get_raw_id_fields(self, request: HttpRequest) -> list[str]:
        result = set(getattr(self, "raw_id_fields", ()) or ())
        _, raw_id = self._related_admin_fields(request)
        result.update(raw_id)
        return list(result)


class HOPEModelAdminBase(AutocompleteForeignKeyMixin, HopeModelAdminMixin, JSONWidgetMixin, admin.ModelAdmin[_ModelT]):
    list_per_page = 50

    def get_fields(self, request: HttpRequest, obj: Any | None = None) -> "_FieldGroups":
        return super().get_fields(request, obj)

    def get_actions(self, request: HttpRequest, action_location: ActionLocation | None = None) -> dict:
        actions = super().get_actions(
            request, **({"action_location": action_location} if action_location is not None else {})
        )
        if "delete_selected" in actions and not is_root(request):
            del actions["delete_selected"]
        return actions

    def count_queryset(self, request: HttpRequest, queryset: QuerySet) -> None:
        count = queryset.count()
        self.message_user(request, f"Selection contains {count} records")


class CountryWorkspaceGuardedActionsMixin(admin.ModelAdmin):
    """Refuse actions that change individuals without notifying HDE when any of them belongs to Country Workspace.

    The check runs on every request of the action, so on submit too, not only when its form opens.
    """

    country_workspace_guarded_actions: tuple[str, ...] = ()

    def get_individuals_changed_by_action(self, queryset: QuerySet) -> QuerySet[Individual]:
        return queryset

    def get_actions(self, request: HttpRequest, action_location: ActionLocation | None = None) -> dict:
        actions: dict[str, Any] = super().get_actions(
            request, **({"action_location": action_location} if action_location is not None else {})
        )
        for name in actions.keys() & set(self.country_workspace_guarded_actions):
            func, *rest = actions[name]
            actions[name] = (self._guard_action(func), *rest)
        return actions

    def _guard_action(self, func: Callable) -> Callable:
        @wraps(func)
        def guarded(modeladmin: Any, request: HttpRequest, queryset: QuerySet) -> HttpResponse | None:
            if belong_to_country_workspace(self.get_individuals_changed_by_action(queryset)):
                self.message_user(
                    request,
                    "This action is not available for individuals from Country Workspace: the Deduplication Engine "
                    "would not be notified. Nothing was changed.",
                    messages.ERROR,
                )
                return None
            return func(modeladmin, request, queryset)

        return guarded


class ViewOnUiMixin:
    """Add a "View on UI" button that links to the object page on the frontend.

    Subclasses must implement :meth:`frontend_url` returning the frontend path
    (without protocol/host) for the given object, or ``None`` when not available.
    """

    @link(
        label="View on UI",
        html_attrs={"target": "_blank", "class": "aeb-green"},
        change_list=False,
    )
    def view_on_ui(self, button: Any) -> None:
        button.href = None
        obj = button.original
        if self is None or obj is None:
            return
        path = self.frontend_url(obj)
        if not path:
            return
        button.href = get_link(path)

    def frontend_url(self, obj: Any) -> str | None:
        raise NotImplementedError


class BusinessAreaForCollectionsListFilter(admin.SimpleListFilter):
    model_filter_field = "households__business_area__id"
    title = "business area"
    parameter_name = "business_area__exact"
    template = "adminfilters/combobox.html"

    def lookups(self, request: HttpRequest, model_admin: ModelAdmin) -> list[tuple[Any, str]]:
        return list(BusinessArea.objects.all().values_list("id", "name"))

    def queryset(self, request: HttpRequest, queryset: QuerySet) -> QuerySet:
        if self.value():
            return queryset.filter(**{self.model_filter_field: self.value()}).distinct()
        return queryset


class BusinessAreaForHouseholdCollectionListFilter(BusinessAreaForCollectionsListFilter):
    model_filter_field = "households__business_area__id"


class BusinessAreaForIndividualCollectionListFilter(BusinessAreaForCollectionsListFilter):
    model_filter_field = "individuals__business_area__id"


def is_enabled(btn: StandardButton) -> bool:
    return btn.request.user.is_superuser


def is_payment_list_in_status(btn: StandardButton, status: str) -> bool:
    return btn.original.status == status


def is_background_action_in_status(btn: StandardButton, background_status: str) -> bool:
    return btn.original.background_action_status == background_status


def is_preparing_payment_list(btn: StandardButton) -> bool:
    return is_payment_list_in_status(btn, PaymentList.Status.OPEN)


def is_locked_payment_list(btn: StandardButton) -> bool:
    return is_payment_list_in_status(btn, PaymentList.Status.LOCKED)


def is_importing_entitlements_xlsx_file(btn: StandardButton) -> bool:
    return is_background_action_in_status(btn, PaymentList.BackgroundActionStatus.XLSX_IMPORTING_ENTITLEMENTS)


def is_exporting_xlsx_file(btn: StandardButton) -> bool:
    return is_background_action_in_status(btn, PaymentList.BackgroundActionStatus.XLSX_EXPORTING)


class PaymentListCeleryTasksMixin:
    prepare_payment_list_async_task = "prepare_payment_list_async_task"
    import_payment_list_from_xlsx_async_task = "import_payment_list_from_xlsx_async_task"
    create_payment_list_xlsx_async_task = "create_payment_list_xlsx_async_task"

    url = "admin:payment_paymentlist_change"

    def _get_active_payment_list_jobs(self, payment_list: PaymentList, task_name: str) -> list[AsyncJob]:
        jobs = AsyncJob.objects.filter(
            content_type=get_content_type_for_model(payment_list),
            object_id=str(payment_list.pk),
            job_name=task_name,
        ).order_by("-datetime_queued", "-pk")
        return [job for job in jobs if job.task_status in job.ACTIVE_STATUSES]

    def _terminate_active_payment_list_jobs(self, payment_list: PaymentList, task_name: str) -> bool:
        jobs = self._get_active_payment_list_jobs(payment_list, task_name)
        if not jobs:
            return False

        for job in jobs:
            job.terminate()
        return True

    @button(
        visible=is_preparing_payment_list,
        enabled=is_enabled,
        permission=lambda request, obj, handler: (
            is_root(request) and request.user.has_perm("payment.restart_preparing_payment_list")
        ),
    )
    def restart_preparing_payment_list(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        """Prepare Payment List."""
        from hope.apps.payment.celery_tasks import prepare_payment_list_async_task

        payment_list = PaymentList.objects.get(pk=pk)
        if payment_list.status != PaymentList.Status.OPEN:
            messages.add_message(
                request,
                messages.ERROR,
                f"The Payment List must has the status {PaymentList.Status.OPEN}",
            )
            return redirect(reverse(self.url, args=[pk]))
        # check if no task in a queue
        cache_key = generate_cache_key(
            {
                "task_name": "prepare_payment_list_async_task",
                "payment_list_id": pk,
            }
        )
        if cache.get(cache_key):
            messages.add_message(
                request,
                messages.ERROR,
                f"Task is already running for Payment List {payment_list.unicef_id}.",
            )
            return redirect(reverse(self.url, args=[pk]))

        if request.method == "POST":
            prepare_payment_list_async_task(payment_list)
            messages.add_message(
                request,
                messages.SUCCESS,
                f"Task restarted for Payment List: {payment_list.unicef_id}",
            )

            return redirect(reverse(self.url, args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.restart_preparing_payment_list,
            message="Do you confirm to restart preparing Payment List task?",
        )

    @button(
        visible=lambda btn: is_exporting_xlsx_file(btn) and is_locked_payment_list(btn),
        enabled=is_enabled,
        permission="payment.restart_exporting_template_for_entitlement",
    )
    def restart_exporting_template_for_entitlement(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        """Export template for entitlement."""
        from hope.apps.payment.celery_tasks import create_payment_list_xlsx_async_task

        if request.method == "POST":
            task_name = self.create_payment_list_xlsx_async_task
            payment_list = PaymentList.objects.get(pk=pk)
            if self._terminate_active_payment_list_jobs(payment_list, task_name):
                create_payment_list_xlsx_async_task(payment_list, str(request.user.id))
                messages.add_message(request, messages.INFO, "Successfully executed.")
            else:
                messages.add_message(
                    request,
                    messages.ERROR,
                    f"There is no current {task_name} for this payment list",
                )

            return redirect(reverse(self.url, args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.restart_exporting_template_for_entitlement,
            message="Do you confirm to restart exporting xlsx file task?",
        )

    @button(
        visible=lambda btn: is_importing_entitlements_xlsx_file(btn) and is_locked_payment_list(btn),
        enabled=is_enabled,
        permission="payment.restart_importing_entitlements_xlsx_file",
    )
    def restart_importing_entitlements_xlsx_file(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        """Import entitlement file."""
        from hope.apps.payment.celery_tasks import (
            import_payment_list_from_xlsx_async_task,
        )

        if request.method == "POST":
            task_name = self.import_payment_list_from_xlsx_async_task
            payment_list = PaymentList.objects.get(pk=pk)
            if self._terminate_active_payment_list_jobs(payment_list, task_name):
                import_payment_list_from_xlsx_async_task(payment_list, str(request.user.pk))

                messages.add_message(request, messages.INFO, "Successfully executed.")
            else:
                messages.add_message(
                    request,
                    messages.ERROR,
                    f"There is no current {task_name} for this payment list",
                )

            return redirect(reverse(self.url, args=[pk]))
        return confirm_action(
            modeladmin=self,
            request=request,
            action=self.restart_importing_entitlements_xlsx_file,
            message="Do you confirm to restart importing entitlements xlsx file task?",
        )


class LinkedObjectsManagerMixin:
    """Override 'LinkedObjectsMixin' from 'smart_admin', to call overridden method 'get_related'."""

    linked_objects_template = None
    linked_objects_hide_empty = True
    linked_objects_max_records = 200
    linked_objects_ignore = []
    linked_objects_link_to_changelist = True

    def get_ignored_linked_objects(self, request: HttpRequest) -> list[str]:
        return self.linked_objects_ignore

    @button(permission=lambda request, obj, handler: request.user.has_perm(f"{obj._meta.app_label}.see_linked_objects"))
    def linked_objects(self, request: HttpRequest, pk: int) -> TemplateResponse:
        ignored = self.get_ignored_linked_objects(request)
        opts = self.model._meta
        app_label = opts.app_label
        context = self.get_common_context(request, pk, title="linked objects")
        reverse = [
            f for f in self.model._meta.get_fields() if f.auto_created and not f.concrete and f.name not in ignored
        ]
        linked = []
        empty = []
        for f in reverse:
            info = self.get_related(
                context["original"],
                f,
                "all_merge_status_objects",
                max_records=self.linked_objects_max_records,
            )
            if info["count"] == 0 and self.linked_objects_hide_empty:
                empty.append(info)
            else:
                linked.append(info)

        context["empty"] = sorted(empty, key=lambda x: x["related_name"].lower())
        context["linked"] = sorted(linked, key=lambda x: x["related_name"].lower())
        context["reverse"] = reverse

        return TemplateResponse(
            request,
            self.linked_objects_template
            or [
                f"admin/{app_label}/{opts.model_name}/linked_objects.html",
                "admin/%s/linked_objects.html" % app_label,
                "smart_admin/linked_objects.html",
            ],
            context,
        )

    def get_related(self, user: Model, field: Any, manager: str, max_records: int = 200) -> dict[str, Any]:
        """Override 'get_related' from 'smart_admin', to take related objects with a custom manager."""
        info: dict[str, Any] = {
            "owner": user,
            "to": field.model._meta.model_name,
            "field_name": field.name,
            "count": 0,
            "link": self.admin_urlbasename(field.related_model._meta, "changelist"),
            "filter": "",
        }
        try:
            info["related_name"] = field.related_model._meta.verbose_name
            if field.related_name:
                related_attr = getattr(user, field.related_name)
                if hasattr(field.related_model, manager):
                    related_attr = getattr(field.related_model, manager).filter(**{field.field.name: user.pk})
            elif isinstance(field, OneToOneRel):
                related_attr = getattr(user, field.name)
            else:
                related_attr = getattr(user, f"{field.name}_set")
            info["filter"] = f"{field.field.name}={user.pk}"
            if hasattr(related_attr, "all") and callable(related_attr.all):
                related = related_attr.all()[: max_records or 200]
                count = related_attr.all().count()
            else:
                related = [related_attr]
                count = 1
            info["data"] = related
            info["count"] = count
        except ObjectDoesNotExist:
            info["data"] = []
            info["related_name"] = field.related_model._meta.verbose_name

        return info

    def admin_urlbasename(self, value: Any, arg: str) -> str:
        return "%s_%s_%s" % (value.app_label, value.model_name, arg)


class FieldPkCursorPaginator(AdminCursorPaginator):
    """Order and page by `(ordering_field, pk)`, so rows sharing the field value at a page boundary are not skipped.

    The cursor value is the JSON pair `[field value, pk]`.
    """

    @staticmethod
    def cursor_value(field_value: Any, pk: Any) -> str:
        return json.dumps([encode_value(field_value), str(pk)])

    # A copy of the library's 0.1.7 `current_page` with `pk` added to the ORDER BY; pyproject pins `<0.2` for it.
    @cached_property
    @override
    def current_page(self) -> AdminCursorPage:
        encoded_cursor = self.request.GET.get(PAGE_VAR, "")
        cursor = self._decode_cursor(encoded_cursor)
        cur_number = cursor.number if cursor else 1
        is_reverse = bool(cursor and cursor.is_reverse)

        ordering_field = self.ordering_field
        if is_reverse:
            ordering_field = self._reverse_ordering(ordering_field)

        pk_ordering = "-pk" if ordering_field.startswith("-") else "pk"
        qs = self.queryset.order_by(ordering_field, pk_ordering)
        if cursor:
            qs = self._apply_filter(qs, cursor)

        object_list = list(qs[: self.per_page + 1])
        has_more = len(object_list) > self.per_page
        if has_more:
            object_list = object_list[:-1]
        if is_reverse:
            object_list.reverse()

        prev_cursor = None
        if object_list and cur_number > 2:
            prev_cursor = Cursor(
                value=self._get_value_from_instance(object_list[0]),
                is_reverse=1,
                number=cur_number - 1,
            )

        next_cursor = None
        if object_list and (is_reverse or has_more):
            next_cursor = Cursor(
                value=self._get_value_from_instance(object_list[-1]),
                is_reverse=0,
                number=cur_number + 1,
            )

        return AdminCursorPage(object_list, self, cur_number, prev_cursor, next_cursor)

    @override
    def _apply_filter(self, qs: QuerySet, cursor: Cursor) -> QuerySet:
        field_value, pk = cursor.value
        direction = "gt" if cursor.is_reverse == self.ordering_field.startswith("-") else "lt"
        inclusive = {"gt": "gte", "lt": "lte"}[direction]
        field = self.ordering_field_name
        return qs.filter(
            # An OR can't drive an index scan; the line below is redundant, but it lets the scan walk the field's
            # index in order and filter the OR row by row.
            Q(**{f"{field}__{inclusive}": field_value}),
            Q(**{f"{field}__{direction}": field_value}) | Q(**{field: field_value, f"pk__{direction}": pk}),
        )

    @override
    def _get_value_from_instance(self, instance: Model) -> str:
        return self.cursor_value(super()._get_value_from_instance(instance), instance.pk)

    @staticmethod
    def _decode_cursor(encoded_cursor: str) -> Cursor | None:
        cursor = decode_cursor(encoded_cursor)
        if cursor is None:
            return None
        try:
            field_value, pk = json.loads(cursor.value)
        except (TypeError, ValueError):
            return None
        return cursor._replace(value=(field_value, pk))


class FieldPkCursorPaginatorAdmin(CursorPaginatorAdmin):
    @override
    def get_paginator(
        self,
        request: HttpRequest,
        queryset: QuerySet,
        per_page: int,
        orphans: int = 0,
        allow_empty_first_page: bool = True,
    ) -> AdminCursorPaginator | Paginator:
        paginator = super().get_paginator(request, queryset, per_page, orphans, allow_empty_first_page)
        if isinstance(paginator, AdminCursorPaginator):
            return FieldPkCursorPaginator(request, queryset, per_page, self.cursor_ordering_field)
        return paginator


# unicef_id prefixes the admin search knows -> the changelist that searches it, named when another admin gets the id
UNICEF_ID_PREFIXES = {"IND": "Individuals", "HH": "Households"}

# a known prefix followed by a digit, or the bare prefix and dash; a term with a space is several search words
UNICEF_ID_LIKE_RE = re.compile(rf"({'|'.join(UNICEF_ID_PREFIXES)})(-?\d\S*|-)")

# what follows the prefix in the trigger format PREFIX-yy-0000.0000, or any truncation of it down to "-"
UNICEF_ID_SUFFIX_RE = re.compile(r"-(\d{0,2}|\d{2}-\d{0,4}|\d{2}-\d{4}\.\d{0,4})")


class UnicefIdSearch(NamedTuple):
    """An admin search term: prefix-match it on `field`, search `id_like_search_fields`, reject it with `error`.

    None of these set means the default search.
    """

    term: str
    field: str | None = None
    fallback: bool = False
    error: str | None = None


class UnicefIdSearchMixin(admin.ModelAdmin):
    """Prefix-match a pasted unicef_id instead of OR-ing `icontains` over every search field.

    Django turns `search_fields` into `UPPER(col) LIKE UPPER('%term%')` OR-ed together, which no
    index can serve; on `household_individual` that means walking 20M rows. unicef_ids are generated
    uppercase by the `create_*_unicef_id` triggers, so upper-casing the term lets a plain `startswith`
    use the `unicef_id` index in collation "C" (the database collation gives `LIKE 'x%'` no index range).
    That index serves the cursor paginator's ORDER BY only in "C" too, so a search on the model's own
    unicef_id adds the `unicef_id_c` annotation for `get_paginator` to order and page by; any other
    search keeps the admin's own paginator. A recognised id skips the other `search_fields`.
    """

    # unicef_id prefix a user may paste -> field to prefix-match on
    unicef_id_search_map: dict[str, str] = {}

    # fields of the model itself whose values may look like an id (e.g. a document number "HH1234567"); a term
    # that looks like an id but is not one this admin prefix-matches is searched in these instead of rejected
    id_like_search_fields: tuple[str, ...] = ()

    def classify_unicef_id_search(self, search_term: str) -> UnicefIdSearch:
        term = search_term.strip().upper()
        looks_like_id = UNICEF_ID_LIKE_RE.fullmatch(term)
        if not looks_like_id:
            return UnicefIdSearch(term)
        prefix, suffix = looks_like_id.groups()
        field = self.unicef_id_search_map.get(prefix)
        if field and UNICEF_ID_SUFFIX_RE.fullmatch(suffix):
            return UnicefIdSearch(term, field=field)
        if self.id_like_search_fields:
            return UnicefIdSearch(term, fallback=True)
        if field is None:
            accepted = " or ".join(self.unicef_id_search_map)
            return UnicefIdSearch(
                term,
                error=f"{prefix} IDs cannot be searched here, only {accepted} IDs. "
                f"Search {prefix} IDs in {UNICEF_ID_PREFIXES[prefix]}.",
            )
        return UnicefIdSearch(
            term,
            error=f"Invalid UNICEF ID format. Expected {prefix}-yy-NNNN.NNNN or its beginning, e.g. {prefix}-23-0003.",
        )

    def get_search_results(self, request: HttpRequest, queryset: QuerySet, search_term: str) -> tuple[QuerySet, bool]:
        search = self.classify_unicef_id_search(search_term)
        if search.error:
            # the default search would OR `icontains` over every search field and scan the table
            return queryset.none(), False
        if search.fallback:
            # an id-like term matches no unicef_id this admin searches, so only the fallback fields can hold it
            lookups = {f"{field}__icontains": search.term for field in self.id_like_search_fields}
            return queryset.filter(Q(**lookups, _connector=Q.OR)), False
        if search.field:
            queryset = queryset.filter(**{f"{search.field}__startswith": search.term})
            if search.field == "unicef_id":
                # get_paginator orders and pages the cursor by this field
                queryset = queryset.annotate(unicef_id_c=Collate("unicef_id", "C"))
            return queryset, False
        return super().get_search_results(request, queryset, search_term)

    def changelist_view(self, request: HttpRequest, extra_context: dict[str, Any] | None = None) -> HttpResponse:
        response = super().changelist_view(request, extra_context)
        # Only on a changelist about to render: a message queued in get_search_results (the autocomplete view
        # calls it too), on a redirect or on a denied request would show up on whatever page the user opens next.
        if isinstance(response, TemplateResponse):
            error = self.classify_unicef_id_search(request.GET.get(SEARCH_VAR, "")).error
            if error:
                self.message_user(request, error, messages.WARNING)
        return response

    def get_paginator(
        self,
        request: HttpRequest,
        queryset: QuerySet,
        per_page: int,
        orphans: int = 0,
        allow_empty_first_page: bool = True,
    ) -> AdminCursorPaginator | Paginator:
        if "unicef_id_c" in queryset.query.annotations:
            return FieldPkCursorPaginator(request, queryset, per_page, "unicef_id_c")
        return super().get_paginator(request, queryset, per_page, orphans, allow_empty_first_page)

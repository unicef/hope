import logging
from typing import cast

from admin_extra_buttons.api import confirm_action
from admin_extra_buttons.buttons import StandardButton
from admin_extra_buttons.decorators import button
from adminfilters.autocomplete import AutoCompleteFilter, LinkedAutoCompleteFilter
from adminfilters.filters import ChoicesFieldComboFilter
from adminfilters.mixin import AdminAutoCompleteSearchMixin
from adminfilters.querystring import QueryStringFilter
from django.contrib import admin, messages
from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db import Error, transaction
from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from kombu.exceptions import OperationalError

from hope.admin.utils import HOPEModelAdminBase, ViewOnUiMixin
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.household.celery_tasks import enroll_households_to_program_async_task
from hope.apps.household.documents import get_household_doc, get_individual_doc
from hope.apps.household.forms import MassEnrollForm
from hope.apps.registration_data.celery_tasks import (
    merge_registration_data_import_async_task,
)
from hope.apps.registration_data.services.hde_individual_sync import notify_individuals_deleted
from hope.apps.utils.elasticsearch_utils import (
    remove_elasticsearch_documents_by_matching_ids,
)
from hope.apps.utils.security import is_root
from hope.models import (
    Household,
    Individual,
    Payment,
    PendingHousehold,
    PendingIndividual,
    Program,
    RegistrationDataImport,
)
from hope.models.business_area import ALL_EXCEPT_CW_INGEST_REJECT_MSG

logger = logging.getLogger(__name__)


def is_non_country_workspace_rdi_merge_retry_enabled(btn: StandardButton) -> bool:
    rdi = btn.original
    return (
        rdi.business_area.is_rdi_ingest_source_all_except_country_workspace
        and rdi.status == RegistrationDataImport.MERGE_ERROR
    )


def is_non_country_workspace_rdi_rerun_enabled(btn: StandardButton) -> bool:
    rdi = btn.original
    return (
        rdi.business_area.is_rdi_ingest_source_all_except_country_workspace
        and rdi.status == RegistrationDataImport.IMPORT_ERROR
    )


@admin.register(RegistrationDataImport)
class RegistrationDataImportAdmin(ViewOnUiMixin, AdminAutoCompleteSearchMixin, HOPEModelAdminBase):
    list_display = (
        "name",
        "business_area",
        "program",
        "status",
        "data_source",
        "import_date",
        "imported_by",
        "number_of_individuals",
        "number_of_households",
        "screen_beneficiary",
        "pull_pictures",
        "excluded",
        "erased",
    )
    search_fields = ("name",)
    list_filter = (
        QueryStringFilter,
        ("status", ChoicesFieldComboFilter),
        ("data_source", ChoicesFieldComboFilter),
        ("business_area", LinkedAutoCompleteFilter.factory(parent=None)),
        ("program", LinkedAutoCompleteFilter.factory(parent="business_area")),
        ("imported_by", AutoCompleteFilter),
        "data_source",
        "screen_beneficiary",
        "pull_pictures",
        "excluded",
        "erased",
    )
    readonly_fields = ("business_area", "program", "imported_by", "import_date", "country_workspace_id")
    date_hierarchy = "updated_at"
    advanced_filter_fields = (
        "status",
        "updated_at",
        ("imported_by__username", "imported by"),
        ("business_area__name", "business area"),
    )

    def get_queryset(self, request: HttpRequest) -> QuerySet:
        return super().get_queryset(request).select_related("business_area", "program", "imported_by")

    def has_delete_permission(self, request: HttpRequest, obj: RegistrationDataImport | None = None) -> bool:
        return False

    def frontend_url(self, obj: RegistrationDataImport) -> str | None:
        return f"/{obj.business_area.slug}/programs/{obj.program.code}/registration-data-import/{obj.id}"

    @button(
        label="Re-run RDI",
        permission="registration_data.rerun_rdi",
        enabled=is_non_country_workspace_rdi_rerun_enabled,
    )
    def rerun_rdi(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        obj = self.get_object(request, pk)
        if obj is None:
            self.message_user(request, "Registration Data Import not found", messages.ERROR)
            return None
        if obj.business_area.is_rdi_ingest_source_country_workspace_only:
            self.message_user(request, ALL_EXCEPT_CW_INGEST_REJECT_MSG, messages.ERROR)
            return None
        try:
            common_kwargs = {
                "registration_data_import": obj,
                "import_data_id": str(obj.import_data_id),
                "business_area_id": str(obj.business_area_id),
                "program_id": str(obj.program_id),
                "requeue": True,
            }
            if obj.data_source == RegistrationDataImport.XLS:
                from hope.apps.registration_data.celery_tasks import registration_xlsx_import_async_task

                registration_xlsx_import_async_task(**common_kwargs)
            elif obj.data_source == RegistrationDataImport.KOBO:
                from hope.apps.registration_data.celery_tasks import registration_kobo_import_async_task

                registration_kobo_import_async_task(**common_kwargs)
            else:
                self.message_user(request, "Cannot rerun RDI if it's not a XLS or KOBO.", messages.ERROR)
                return None

            self.message_user(request, "RDI task has started")
        except OperationalError as e:
            logger.warning(e)
            self.message_user(request, "An error occurred while processing RDI task", messages.ERROR)
        return None

    @button(
        label="Re-run Merging RDI",
        permission="registration_data.rerun_rdi",
        enabled=is_non_country_workspace_rdi_merge_retry_enabled,
    )
    def rerun_merge_rdi(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        try:
            rdi = self.get_object(request, pk)
            if rdi is None:
                self.message_user(request, "Registration Data Import not found", messages.ERROR)
                return None
            merge_registration_data_import_async_task(rdi)
            self.message_user(request, "RDI Merge task has started")
        except OperationalError as e:
            logger.warning(e)
            self.message_user(
                request,
                "An error occurred while processing RDI Merge task",
                messages.ERROR,
            )
        return None

    @staticmethod
    def _delete_rdi(rdi: RegistrationDataImport) -> None:
        pending_individuals_ids = list(
            PendingIndividual.objects.filter(registration_data_import=rdi).values_list("id", flat=True)
        )
        pending_households_ids = list(
            PendingHousehold.objects.filter(registration_data_import=rdi).values_list("id", flat=True)
        )
        pending_hoh_ids = list(
            PendingHousehold.objects.filter(registration_data_import=rdi).values_list("head_of_household_id", flat=True)
        )

        PendingHousehold.objects.filter(registration_data_import=rdi).update(head_of_household=None)
        PendingIndividual.objects.filter(household_id__in=pending_hoh_ids).delete()
        rdi.delete()
        # remove elastic search records linked to individuals and households
        if rdi.program.status == Program.ACTIVE:
            remove_elasticsearch_documents_by_matching_ids(
                list(map(str, pending_individuals_ids)), get_individual_doc(str(rdi.program.id))
            )
            remove_elasticsearch_documents_by_matching_ids(
                list(map(str, pending_households_ids)), get_household_doc(str(rdi.program.id))
            )

    @button(
        permission=lambda request, obj, handler: (
            is_root(request) and request.user.has_perm("registration_data.delete_rdi")
        ),
        enabled=lambda btn: btn.original.status not in [RegistrationDataImport.MERGED, RegistrationDataImport.MERGING],
    )
    def delete_rdi(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        try:
            if request.method == "POST":
                with transaction.atomic():
                    rdi = RegistrationDataImport.objects.get(pk=pk)
                    rdi_name = rdi.name
                    self._delete_rdi(rdi)
                    self.message_user(request, "RDI Deleted")
                    LogEntry.objects.log_action(
                        user_id=cast("int", request.user.pk),
                        content_type_id=ContentType.objects.get_for_model(self.model).pk,
                        object_id=None,
                        object_repr=f"Removed RDI {rdi_name} id: {pk}",
                        action_flag=DELETION,
                        change_message="RDI removed",
                    )
                    return HttpResponseRedirect(reverse("admin:registration_data_registrationdataimport_changelist"))
            else:
                return confirm_action(
                    self,
                    request,
                    self.delete_rdi,
                    title="DO NOT CONTINUE IF YOU ARE NOT SURE WHAT YOU ARE DOING",
                    message="""<p>Deleting this Registration Data Import is permanent and cannot be undone.</p>
                    <p>All households connected to this Registration Data Import will be deleted.</p>
                    """,
                    success_message="Successfully executed",
                    pk=pk,
                )
        except (RegistrationDataImport.DoesNotExist, Error) as e:
            logger.warning(e)
            self.message_user(request, "An error occurred while processing RDI delete", messages.ERROR)
        return None

    @staticmethod
    def delete_merged_rdi_visible(rdi: RegistrationDataImport) -> bool:
        is_correct_status = rdi.status == RegistrationDataImport.MERGED
        is_not_used_by_payment_record = Payment.objects.filter(household__registration_data_import=rdi).count() == 0
        return is_correct_status and is_not_used_by_payment_record

    @staticmethod
    def generate_query_for_all_grievances_tickets(rdi: RegistrationDataImport) -> Q:
        details_related_names = [
            "referral_ticket_details__household",
            "negative_feedback_ticket_details__household",
            "positive_feedback_ticket_details__household",
            "needs_adjudication_ticket_details__golden_records_individual",
            "needs_adjudication_ticket_details__possible_duplicate",
            "system_flagging_ticket_details__golden_records_individual",
            "system_flagging_ticket_details__golden_records_individual",
            "delete_individual_ticket_details__individual",
            "add_individual_ticket_details__household",
            "individual_data_update_ticket_details__individual",
            "household_data_update_ticket_details__household",
            "sensitive_ticket_details__household",
            "sensitive_ticket_details__individual",
            "complaint_ticket_details__household",
            "complaint_ticket_details__individual",
        ]
        query = Q()
        for related_name in details_related_names:
            query |= Q(**{f"{related_name}__registration_data_import": rdi})
        return query

    @staticmethod
    def _delete_merged_rdi(rdi: RegistrationDataImport) -> None:
        individuals_ids = list(Individual.objects.filter(registration_data_import=rdi).values_list("id", flat=True))
        household_ids = list(Household.objects.filter(registration_data_import=rdi).values_list("id", flat=True))
        hoh_ids = list(
            Household.objects.filter(registration_data_import=rdi).values_list("head_of_household_id", flat=True)
        )
        # Everyone `rdi.delete()` removes for good: also soft-deleted people, and people from other RDIs
        # who live in this RDI's households.
        notify_individuals_deleted(
            Individual.all_objects.filter(Q(registration_data_import=rdi) | Q(household__registration_data_import=rdi))
        )

        GrievanceTicket.objects.filter(
            RegistrationDataImportAdmin.generate_query_for_all_grievances_tickets(rdi)
        ).filter(business_area=rdi.business_area).delete()
        Household.objects.filter(registration_data_import=rdi).update(head_of_household=None)
        Individual.objects.filter(id__in=hoh_ids).delete()
        rdi.delete()
        # remove elastic search records linked to individuals and household
        if rdi.program.status == Program.ACTIVE:
            remove_elasticsearch_documents_by_matching_ids(individuals_ids, get_individual_doc(str(rdi.program.id)))
            remove_elasticsearch_documents_by_matching_ids(household_ids, get_household_doc(str(rdi.program.id)))

    @button(
        permission=lambda request, obj, handler: (
            is_root(request) and request.user.has_perm("registration_data.delete_merged_rdi")
        ),
        visible=lambda btn: RegistrationDataImportAdmin.delete_merged_rdi_visible(btn.original),
    )
    def delete_merged_rdi(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        try:
            rdi = RegistrationDataImport.objects.get(pk=pk)
            if request.method == "POST":
                with transaction.atomic():
                    rdi_name = rdi.name
                    self._delete_merged_rdi(rdi)
                    self.message_user(request, "RDI Deleted")
                    LogEntry.objects.log_action(
                        user_id=cast("int", request.user.pk),
                        content_type_id=ContentType.objects.get_for_model(self.model).pk,
                        object_id=None,
                        object_repr=f"Removed RDI {rdi_name} id: {pk}",
                        action_flag=DELETION,
                        change_message="RDI removed",
                    )
                    return HttpResponseRedirect(reverse("admin:registration_data_registrationdataimport_changelist"))
            else:
                number_of_households = rdi.households.count()
                number_of_individuals = rdi.individuals.count()
                number_of_grievance_tickets = (
                    GrievanceTicket.objects.filter(self.generate_query_for_all_grievances_tickets(rdi))
                    .filter(business_area=rdi.business_area)
                    .distinct()
                    .count()
                )
                return confirm_action(
                    self,
                    request,
                    self.delete_merged_rdi,
                    title="DO NOT CONTINUE IF YOU ARE NOT SURE WHAT YOU ARE DOING",
                    pk=pk,
                    message=f"""
                    <p>Deleting this Registration Data Import is permanent and cannot be undone.</p>
                    <p>This will also remove the related households, individuals, and their associated grievance
                    tickets. Any affected households will no longer be part of any Target Population they were
                    previously included in.</p>
                    <p>This action will remove:</p>
                    <ul>
                        <li><strong>{number_of_households}</strong> households</li>
                        <li><strong>{number_of_individuals}</strong> individuals</li>
                        <li><strong>{number_of_grievance_tickets}</strong> grievance tickets</li>
                    </ul>
                    """,
                    success_message="Successfully executed",
                )
        except (RegistrationDataImport.DoesNotExist, Error) as e:
            logger.warning(e)
            self.message_user(request, "An error occurred while processing RDI delete", messages.ERROR)
            return None

    @button(permission="household.view_household")
    def households(self, request: HttpRequest, pk: str) -> HttpResponseRedirect:
        obj = self.get_object(request, pk)
        url = reverse("admin:household_household_changelist")
        return HttpResponseRedirect(f"{url}?&qs=registration_data_import__exact={obj.id}")

    @button(permission="program.enroll_beneficiaries")
    def enroll_to_program(self, request: HttpRequest, pk: str) -> HttpResponse | None:
        url = reverse("admin:registration_data_registrationdataimport_change", args=[pk])
        qs = RegistrationDataImport.objects.filter(pk=pk).first().households.all()
        if not qs.exists():
            self.message_user(request, "No households found in this RDI", level=messages.ERROR)
            return None
        context = self.get_common_context(request, title="Mass enroll households to another program")
        business_area_id = qs.first().business_area_id
        if "apply" in request.POST or "acknowledge" in request.POST:
            form = MassEnrollForm(request.POST, business_area_id=business_area_id, households=qs)
            if form.is_valid():
                program_for_enroll = form.cleaned_data["program_for_enroll"]
                households_ids = list(qs.distinct("unicef_id").values_list("id", flat=True))
                enroll_households_to_program_async_task(
                    households_ids=households_ids,
                    program_for_enroll_id=program_for_enroll,
                    user_id=str(request.user.id),
                )
                self.message_user(
                    request,
                    f"Enrolling households to program: {program_for_enroll}",
                    level=messages.SUCCESS,
                )
                return HttpResponseRedirect(url)
        form = MassEnrollForm(request.POST, business_area_id=business_area_id, households=qs)
        context["form"] = form
        context["action"] = "mass_enroll_to_another_program"
        context["enroll_from"] = "RDI"
        return TemplateResponse(
            request,
            "admin/household/household/enroll_households_to_program_async_task.html",
            context,
        )

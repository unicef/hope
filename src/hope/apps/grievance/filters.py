from functools import cached_property
import logging
from typing import Any
from uuid import UUID

from django.db.models import Count, Exists, F, OuterRef, Q, QuerySet, Window
from django_filters import (
    BooleanFilter,
    CharFilter,
    ChoiceFilter,
    FilterSet,
    MultipleChoiceFilter,
    OrderingFilter,
    UUIDFilter,
    rest_framework as filters,
)

from hope.apps.account.permissions import Permissions
from hope.apps.core.api.filters import OfficeSearchFilterMixin
from hope.apps.grievance.constants import (
    PRIORITY_CHOICES,
    SUBMISSION_CHANNEL_CHOICES,
    URGENCY_CHOICES,
    get_my_tasks_tab_choices,
)
from hope.apps.grievance.models import GrievanceTicket, TicketDeleteHouseholdDetails, TicketNeedsAdjudicationDetails
from hope.apps.grievance.my_tasks import TAB_SCOPES, assignable_tickets_q
from hope.apps.grievance.utils import overdue_q
from hope.apps.grievance.visibility import without_program_q
from hope.apps.household.const import HEAD
from hope.models import BusinessArea, Individual, Program

logger = logging.getLogger(__name__)


def program_with_status_exists(program_status: str) -> Exists:
    through_model = GrievanceTicket.programs.through
    return Exists(through_model.objects.filter(grievanceticket=OuterRef("pk"), program__status=program_status))


def program_with_id_exists(program_id: UUID) -> Exists:
    through_model = GrievanceTicket.programs.through
    return Exists(through_model.objects.filter(grievanceticket=OuterRef("pk"), program__id=program_id))


class GrievanceOrderingFilter(OrderingFilter):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.extra["choices"] += [
            ("linked_tickets", "Linked tickets"),
            ("-linked_tickets", "Linked tickets (descending)"),
        ]

    def filter(self, qs: QuerySet, value: list[str]) -> QuerySet:
        if value and any(v in ["linked_tickets", "-linked_tickets"] for v in value):
            qs = super().filter(qs, value)
            qs = (
                qs.annotate(linked=Count("linked_tickets"))
                .annotate(linked_related=Count("linked_tickets"))
                .annotate(total_linked=F("linked") + F("linked_related"))
                .annotate(
                    household_unicef_id_count=Window(
                        expression=Count("household_unicef_id"),
                        partition_by=[F("household_unicef_id")],
                        order_by=[F("household_unicef_id")],
                    )
                )
                .order_by(F("total_linked") + F("household_unicef_id_count") - 1, "unicef_id")
            )

            if value == ["-linked_tickets"]:
                return qs.reverse()
            return qs
        return super().filter(qs, value)


class GrievanceTicketFilter(FilterSet):
    SEARCH_TICKET_TYPES_LOOKUPS = {
        "complaint_ticket_details": {
            "individual": ("preferred_language",),
        },
        "sensitive_ticket_details": {
            "individual": ("preferred_language",),
        },
        "individual_data_update_ticket_details": {
            "individual": ("preferred_language",),
        },
        "system_flagging_ticket_details": {"golden_records_individual": ("preferred_language",)},
        "needs_adjudication_ticket_details": {"golden_records_individual": ("preferred_language",)},
    }
    TICKET_TYPES_WITH_FSP = (
        ("complaint_ticket_details", "payment__financial_service_provider__name"),
        ("sensitive_ticket_details", "payment__financial_service_provider__name"),
        (
            "payment_verification_ticket_details",
            "payment_verification__payment__financial_service_provider__name",
        ),
    )
    search = CharFilter(method="search_filter")
    document_type = CharFilter(method="document_type_filter")
    document_number = CharFilter(method="document_number_filter")

    status = MultipleChoiceFilter(field_name="status", choices=GrievanceTicket.STATUS_CHOICES)
    fsp = CharFilter(method="fsp_filter")
    cash_plan = CharFilter(
        field_name="payment_verification_ticket_details",
        lookup_expr="payment_verification__payment_verification_plan__payment_plan_id",
    )
    created_at = filters.DateFromToRangeFilter(field_name="created_at")

    issue_type = ChoiceFilter(field_name="issue_type", choices=GrievanceTicket.ALL_ISSUE_TYPES)
    score_min = CharFilter(field_name="needs_adjudication_ticket_details__score_min", lookup_expr="gte")
    score_max = CharFilter(field_name="needs_adjudication_ticket_details__score_max", lookup_expr="lte")
    household = CharFilter(field_name="household_unicef_id")
    preferred_language = CharFilter(method="preferred_language_filter")
    priority = ChoiceFilter(field_name="priority", choices=PRIORITY_CHOICES)
    urgency = ChoiceFilter(field_name="urgency", choices=URGENCY_CHOICES)
    submission_channel = ChoiceFilter(field_name="submission_channel", choices=SUBMISSION_CHANNEL_CHOICES)
    grievance_type = CharFilter(method="filter_grievance_type")
    grievance_status = CharFilter(method="filter_grievance_status")
    program = UUIDFilter(method="filter_by_program")
    is_active_program = BooleanFilter(method="filter_is_active_program")
    is_cross_area = BooleanFilter(method="filter_is_cross_area")
    admin1 = CharFilter(field_name="admin2__parent_id")
    household_id = CharFilter(method="filter_by_household")
    individual_id = CharFilter(method="filter_by_individual")
    payment_record_ids = filters.BaseInFilter(method="filter_by_payment_record")
    overdue = BooleanFilter(method="filter_overdue")
    sensitive = BooleanFilter(method="filter_sensitive")
    unassigned = BooleanFilter(method="filter_unassigned")
    my_tasks_tab = ChoiceFilter(choices=get_my_tasks_tab_choices, method="filter_my_tasks_tab")
    unread = BooleanFilter(method="filter_unread")

    class Meta:
        fields = {
            "id": ["exact", "startswith"],
            "category": ["exact"],
            "area": ["exact", "startswith"],
            "assigned_to": ["exact"],
            "registration_data_import": ["exact"],
            "admin2": ["exact"],
            "created_by": ["exact"],
        }
        model = GrievanceTicket

    order_by = GrievanceOrderingFilter(
        fields=(
            "unicef_id",
            "status",
            "assigned_to__last_name",
            "category",
            "created_at",
            "households_count",
            "user_modified",
            "household_unicef_id",
            "issue_type",
            "priority",
            "urgency",
            "total_days",
        )
    )

    def filter_overdue(self, qs: QuerySet, name: str, value: bool) -> QuerySet:
        # the threshold differs per category, so this cannot be expressed as a plain lookup
        overdue = overdue_q()
        return qs.filter(overdue) if value else qs.exclude(overdue)

    def filter_sensitive(self, qs: QuerySet, name: str, value: bool) -> QuerySet:
        lookup = {"category": GrievanceTicket.CATEGORY_SENSITIVE_GRIEVANCE}
        return qs.filter(**lookup) if value else qs.exclude(**lookup)

    def filter_unassigned(self, qs: QuerySet, name: str, value: bool) -> QuerySet:
        """Unassigned tickets the user could actually assign."""
        if not value:
            return qs.filter(assigned_to__isnull=False)
        return qs.filter(assignable_tickets_q(self.request.user, self.business_area))

    def filter_my_tasks_tab(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        """Narrow the list to the tickets of the given My Tasks tab: needs-assignment, mine or pending-approval."""
        return qs.filter(TAB_SCOPES[value](self.request.user, self.business_area))

    def filter_unread(self, qs: QuerySet, name: str, value: bool) -> QuerySet:
        """Keep (or drop) the rows My Tasks highlights; the viewset annotates `unread` for the list and the count."""
        return qs.filter(unread=value)

    @cached_property
    def business_area(self) -> BusinessArea:
        return BusinessArea.objects.get(slug=self.request.parser_context["kwargs"]["business_area_slug"])

    def filter_by_program(self, qs: QuerySet, name: str, value: UUID) -> QuerySet:
        if value:
            return qs.filter(program_with_id_exists(value))
        return qs

    def preferred_language_filter(self, qs: QuerySet, name: str, value: str) -> QuerySet:  # pragma: no cover
        q_obj = Q()
        for ticket_type, ticket_fields in self.SEARCH_TICKET_TYPES_LOOKUPS.items():
            for field, lookups in ticket_fields.items():
                for lookup in lookups:
                    if lookup == "preferred_language":
                        q_obj |= Q(**{f"{ticket_type}__{field}__{lookup}": value})
        return qs.filter(q_obj)

    def search_filter(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        search = value.strip()
        query = Q()

        values = list(map(str.strip, search.split(",")))
        if len(values) > 1:
            query |= Q(unicef_id__in=values)
        else:
            query |= Q(unicef_id__icontains=search)
            if search.startswith("HH-"):
                return qs.filter(household_unicef_id__istartswith=search)
            if search.startswith("IND-"):
                return qs.filter(
                    Exists(
                        Individual.objects.filter(
                            business_area=self.business_area,
                            unicef_id__istartswith=search,
                            household__unicef_id=OuterRef("household_unicef_id"),
                        )
                    )
                )
            if search.upper().startswith("GRV-"):
                return qs.filter(unicef_id__iexact=search)

        query |= Q(household_unicef_id__icontains=search)
        unicef_ids = (
            Individual.objects.filter(business_area=self.business_area, relationship=HEAD)
            .filter(
                Q(full_name__icontains=search)
                | Q(full_name_latin__icontains=search)
                | Q(detail_id__icontains=search)
                | Q(program_registration_id__icontains=search)
                | Q(phone_no__icontains=search)
                | Q(phone_no_alternative__icontains=search)
                | Q(unicef_id=search)
            )
            .values_list("household__unicef_id", flat=True)
        )
        query |= Q(household_unicef_id__in=unicef_ids)
        return qs.filter(query)

    def document_type_filter(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs

    def document_number_filter(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        document_number = value.strip()
        document_type = self.data.get("document_type")
        unicef_ids = Individual.objects.filter(
            Q(business_area=self.business_area)
            & Q(relationship=HEAD)
            & Q(documents__type__key=document_type)
            & Q(documents__document_number__icontains=document_number)
        ).values_list("household__unicef_id", flat=True)
        return qs.filter(household_unicef_id__in=unicef_ids)

    def fsp_filter(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        if value:
            q_obj = Q()
            for ticket_type, path_to_fsp in self.TICKET_TYPES_WITH_FSP:
                q_obj |= Q(**{f"{ticket_type}__{path_to_fsp}__istartswith": value})

            return qs.filter(q_obj)
        return qs

    def filter_grievance_type(self, qs: QuerySet, name: Any, val: str) -> QuerySet:
        manual_category_codes = [code for code, _label in GrievanceTicket.MANUAL_CATEGORIES]
        is_manual_category = Q(category__in=manual_category_codes)
        is_system_issue_type = Q(issue_type__in=GrievanceTicket.SYSTEM_ISSUE_TYPES)

        if val == "system":
            return qs.filter(~is_manual_category | is_system_issue_type)
        if val == "user":
            return qs.filter(is_manual_category & ~is_system_issue_type)
        return qs

    def filter_grievance_status(self, qs: QuerySet, name: Any, val: str) -> QuerySet:
        if val == "active":
            return qs.filter(~Q(status=GrievanceTicket.STATUS_CLOSED))
        return qs

    def filter_is_active_program(self, qs: QuerySet, name: str, value: bool) -> QuerySet:
        if value is True:
            return qs.filter(program_with_status_exists(Program.ACTIVE) | without_program_q())
        if value is False:
            return qs.filter(program_with_status_exists(Program.FINISHED))
        return qs

    def filter_is_cross_area(self, qs: QuerySet, name: str, value: bool) -> QuerySet:
        user = self.request.user
        business_area = self.business_area
        program_code = self.request.parser_context["kwargs"].get("program_code")
        program = Program.objects.filter(code=program_code, business_area=business_area).first()

        perm = Permissions.GRIEVANCES_CROSS_AREA_FILTER.value
        if (
            value is True
            and user.has_perm(perm, program or business_area)
            and (not program or not user.partner.has_area_limits_in_program(program.id))
        ):
            return qs.filter(needs_adjudication_ticket_details__is_cross_area=True)
        return qs

    def _get_ticket_filters(self, lookup: str, value: str) -> Q:
        query = Q()
        for (
            ticket_type,
            lookup_objs,
        ) in GrievanceTicket.SEARCH_TICKET_TYPES_LOOKUPS.items():
            if real_lookup := lookup_objs.get(lookup):
                query |= Q(**{f"{ticket_type}__{real_lookup}": value})
        return query

    def filter_by_individual(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        individual_q = self._get_ticket_filters("individual", value)
        return qs.filter(individual_q)

    def filter_by_household(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        household_q = self._get_ticket_filters("household", value)
        return qs.filter(household_q)

    def filter_by_payment_record(self, qs: QuerySet, name: str, value: list[str]) -> QuerySet:
        return qs.filter(
            Q(complaint_ticket_details__payment_id__in=value) | Q(sensitive_ticket_details__payment_id__in=value)
        )


class GrievanceTicketOfficeSearchFilter(OfficeSearchFilterMixin, GrievanceTicketFilter):
    NEEDS_ADJUDICATION_INDIVIDUAL_FIELDS = ("possible_duplicates", "selected_individuals", "selected_distinct")

    class Meta(GrievanceTicketFilter.Meta):
        pass

    def filter_by_grievance_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(unicef_id=unicef_id)

    @staticmethod
    def _ticket_id_subqueries(lookup_keys: tuple[str, ...], unicef_id: str) -> list[QuerySet]:
        ticket_id_subqueries: list[QuerySet] = []
        for ticket_type, lookups in GrievanceTicket.SEARCH_TICKET_TYPES_LOOKUPS.items():
            details_manager = GrievanceTicket._meta.get_field(ticket_type).related_model._default_manager
            ticket_id_subqueries.extend(
                details_manager.filter(**{f"{lookups[lookup_key]}__unicef_id": unicef_id}).values("ticket_id")
                for lookup_key in lookup_keys
                if lookup_key in lookups
            )
        return ticket_id_subqueries

    @staticmethod
    def _filter_by_ticket_id_subqueries(queryset: QuerySet, ticket_id_subqueries: list[QuerySet]) -> QuerySet:
        first, *rest = ticket_id_subqueries
        return queryset.filter(pk__in=first.union(*rest, all=True)).order_by("-created_at")

    def filter_by_household_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        ticket_id_subqueries = self._ticket_id_subqueries(("household",), unicef_id)
        ticket_id_subqueries.append(
            TicketDeleteHouseholdDetails.objects.filter(reason_household__unicef_id=unicef_id).values("ticket_id")
        )
        return self._filter_by_ticket_id_subqueries(queryset, ticket_id_subqueries)

    def filter_by_individual_unicef_id_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        ticket_id_subqueries = self._ticket_id_subqueries(("individual", "golden_records_individual"), unicef_id)
        ticket_id_subqueries.extend(
            TicketNeedsAdjudicationDetails.objects.filter(**{f"{field}__unicef_id": unicef_id}).values("ticket_id")
            for field in self.NEEDS_ADJUDICATION_INDIVIDUAL_FIELDS
        )
        return self._filter_by_ticket_id_subqueries(queryset, ticket_id_subqueries)

    def filter_by_individual_for_office_search(self, queryset: QuerySet, value: str) -> QuerySet:
        """Filter grievance tickets by individual phone number or name."""
        q_filters = Q()

        searchable_fields = [
            "phone_no",
            "phone_no_alternative",
            "full_name",
            "given_name",
            "middle_name",
            "family_name",
            "full_name_latin",
            "given_name_latin",
            "middle_name_latin",
            "family_name_latin",
        ]

        # Search in ticket type lookups
        for ticket_type, lookups in GrievanceTicket.SEARCH_TICKET_TYPES_LOOKUPS.items():
            for lookup_key in ["individual", "golden_records_individual"]:
                if lookup_key in lookups:
                    individual_path = lookups[lookup_key]
                    for field_name in searchable_fields:
                        q_filters |= Q(**{f"{ticket_type}__{individual_path}__{field_name}__icontains": value})

        for field in self.NEEDS_ADJUDICATION_INDIVIDUAL_FIELDS:
            for field_name in searchable_fields:
                q_filters |= Q(**{f"needs_adjudication_ticket_details__{field}__{field_name}__icontains": value})

        return queryset.filter(q_filters).order_by("-created_at").distinct()

    def filter_by_payment_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return self._filter_by_ticket_id_subqueries(
            queryset, self._ticket_id_subqueries(("payment_record",), unicef_id)
        )

    def filter_active_programs_only(self, queryset: QuerySet, name: str, value: bool) -> QuerySet:
        if value:
            return queryset.filter(program_with_status_exists(Program.ACTIVE)).order_by("-created_at")
        return queryset

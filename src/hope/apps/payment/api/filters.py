from datetime import date
from typing import Any

from django.db.models import Case, IntegerField, Q, QuerySet, Value, When
import django_filters
from django_filters import FilterSet, OrderingFilter

from hope.apps.core.api.filters import OfficeSearchFilterMixin
from hope.apps.grievance.models import GrievanceTicket
from hope.models import (
    DeliveryMechanism,
    Payment,
    PaymentList,
    PaymentPlan,
    PaymentVerification,
    PaymentVerificationPlan,
    PaymentVerificationSummary,
    Program,
)


class PaymentListFilter(FilterSet):
    search = django_filters.CharFilter(method="search_filter")
    status = django_filters.ChoiceFilter(
        choices=PaymentList.Status.choices,
    )
    program = django_filters.CharFilter(method="filter_by_program", help_text="Filter by program code")
    program_cycle = django_filters.CharFilter(method="filter_by_program_cycle")
    payment_plan = django_filters.UUIDFilter(field_name="payment_plan__id")
    name = django_filters.CharFilter(field_name="name", lookup_expr="startswith")
    fsp = django_filters.CharFilter(method="filter_by_fsp")
    delivery_mechanism = django_filters.ModelMultipleChoiceFilter(
        field_name="delivery_mechanism__code",
        queryset=DeliveryMechanism.objects.all(),
        to_field_name="code",
    )
    payment_verification_summary_status = django_filters.MultipleChoiceFilter(
        field_name="payment_verification_summary__status",
        choices=PaymentVerificationSummary.STATUS_CHOICES,
    )
    program_cycle_start_date = django_filters.DateFilter(field_name="program_cycle__start_date", lookup_expr="gte")
    program_cycle_end_date = django_filters.DateFilter(field_name="program_cycle__end_date", lookup_expr="lte")
    total_entitled_quantity_usd_from = django_filters.NumberFilter(
        field_name="total_entitled_quantity_usd", lookup_expr="gte"
    )
    total_entitled_quantity_usd_to = django_filters.NumberFilter(
        field_name="total_entitled_quantity_usd", lookup_expr="lte"
    )
    start_date = django_filters.DateFilter(method="filter_by_dispersion_date", lookup_expr="gte")
    end_date = django_filters.DateFilter(method="filter_by_dispersion_date", lookup_expr="lte")

    class Meta:
        model = PaymentList
        fields = {
            "total_entitled_quantity": ["gte", "lte"],
            "plan_type": ["exact"],
            "updated_at": ["gte", "lte"],
        }

    def filter_by_program(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(program_cycle__program__code=value)

    def filter_by_program_cycle(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(program_cycle_id=value)

    def filter_by_fsp(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(
            Q(payment_plan__financial_service_provider__name=value)
            | Q(follow_up_instruction__financial_service_provider__name=value)
        )

    def filter_by_dispersion_date(self, qs: QuerySet, name: str, value: date) -> QuerySet:
        lookup = {"start_date": "dispersion_start_date__gte", "end_date": "dispersion_end_date__lte"}[name]
        return qs.filter(Q(**{f"payment_plan__{lookup}": value}) | Q(**{f"follow_up_instruction__{lookup}": value}))

    def search_filter(self, qs: QuerySet, name: str, value: str) -> "QuerySet[PaymentList]":
        return qs.filter(
            Q(id__icontains=value)
            | Q(unicef_id__icontains=value)
            | Q(name__icontains=value)
            | Q(program_cycle__title__icontains=value)
        )


class PaymentListListFilter(PaymentListFilter):
    def filter_queryset(self, queryset: QuerySet) -> QuerySet:
        # A payment plan's page lists every payment list in it; elsewhere target populations and drafts
        # stay in Targeting.
        if not self.form.cleaned_data.get("payment_plan"):
            queryset = queryset.exclude(status__in=PaymentList.PRE_PAYMENT_LIST_STATUSES)
        return super().filter_queryset(queryset)


class TargetPopulationFilter(PaymentListFilter):
    status = django_filters.ChoiceFilter(
        method="filter_by_status",
        choices=PaymentList.Status.choices + [("ASSIGNED", "Assigned")],
    )

    class Meta:
        model = PaymentList
        fields = {
            "created_at": ["gte", "lte"],
            "total_households_count": ["gte", "lte"],
            "total_individuals_count": ["gte", "lte"],
            "updated_at": ["gte", "lte"],
        }

    @staticmethod
    def filter_by_status(queryset: "QuerySet", model_field: str, value: Any) -> "QuerySet":
        # assigned TP statuses
        is_assigned = [
            PaymentList.Status.OPEN.value,
            PaymentList.Status.LOCKED.value,
            PaymentList.Status.LOCKED_FSP.value,
            PaymentList.Status.IN_APPROVAL.value,
            PaymentList.Status.IN_AUTHORIZATION.value,
            PaymentList.Status.IN_REVIEW.value,
            PaymentList.Status.ACCEPTED.value,
            PaymentList.Status.FINISHED.value,
        ]
        value_list = is_assigned if value == "ASSIGNED" else [value]
        return queryset.filter(status__in=value_list)


class PendingPaymentFilter(FilterSet):
    ordering = OrderingFilter(
        fields=(
            ("household__unicef_id", "household_unicef_id"),
            ("household__size", "household_size"),
            ("household__admin2__name", "household_admin2"),
            ("head_of_household__full_name", "head_of_household"),
            ("vulnerability_score", "vulnerability_score"),
        )
    )

    class Meta:
        model = Payment
        fields = []


class PaymentListOfficeSearchFilter(OfficeSearchFilterMixin, PaymentListFilter):
    class Meta(PaymentListFilter.Meta):
        pass

    def filter_by_payment_list_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(unicef_id=unicef_id)

    def filter_by_household_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(
            pk__in=Payment.all_objects.filter(household__unicef_id=unicef_id).values_list("parent_id", flat=True)
        )

    def filter_by_individual_unicef_id_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(
            pk__in=Payment.all_objects.filter(head_of_household__unicef_id=unicef_id).values_list(
                "parent_id", flat=True
            )
        )

    def filter_by_individual_for_office_search(self, queryset: QuerySet, value: str) -> QuerySet:
        """Filter payment lists by individual phone number or name."""
        q_filters = (
            Q(payment_items__head_of_household__phone_no__icontains=value)
            | Q(payment_items__head_of_household__phone_no_alternative__icontains=value)
            | Q(payment_items__head_of_household__full_name__icontains=value)
            | Q(payment_items__head_of_household__given_name__icontains=value)
            | Q(payment_items__head_of_household__middle_name__icontains=value)
            | Q(payment_items__head_of_household__family_name__icontains=value)
            | Q(payment_items__head_of_household__full_name_latin__icontains=value)
            | Q(payment_items__head_of_household__given_name_latin__icontains=value)
            | Q(payment_items__head_of_household__middle_name_latin__icontains=value)
            | Q(payment_items__head_of_household__family_name_latin__icontains=value)
        )
        return queryset.filter(q_filters).distinct()

    def filter_by_payment_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(
            pk__in=Payment.all_objects.filter(unicef_id=unicef_id).values_list("parent_id", flat=True)
        )

    def filter_active_programs_only(self, queryset: QuerySet, name: str, value: bool) -> QuerySet:
        if value:
            return queryset.filter(program_cycle__program__status=Program.ACTIVE)
        return queryset


class PaymentOfficeSearchFilter(OfficeSearchFilterMixin, FilterSet):
    class Meta:
        model = Payment
        fields = []

    def filter_by_payment_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(unicef_id=unicef_id)

    def filter_by_household_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(household__unicef_id=unicef_id)

    def filter_by_individual_unicef_id_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(head_of_household__unicef_id=unicef_id)

    def filter_by_individual_for_office_search(self, queryset: QuerySet, value: str) -> QuerySet:
        """Filter payments by individual phone number or name."""
        q_filters = (
            Q(head_of_household__phone_no__icontains=value)
            | Q(head_of_household__phone_no_alternative__icontains=value)
            | Q(head_of_household__full_name__icontains=value)
            | Q(head_of_household__given_name__icontains=value)
            | Q(head_of_household__middle_name__icontains=value)
            | Q(head_of_household__family_name__icontains=value)
            | Q(head_of_household__full_name_latin__icontains=value)
            | Q(head_of_household__given_name_latin__icontains=value)
            | Q(head_of_household__middle_name_latin__icontains=value)
            | Q(head_of_household__family_name_latin__icontains=value)
        )
        return queryset.filter(q_filters).distinct()

    def filter_by_payment_list_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        return queryset.filter(parent__unicef_id=unicef_id)

    def filter_by_grievance_for_office_search(self, queryset: QuerySet, unicef_id: str) -> QuerySet:
        try:
            ticket = GrievanceTicket.objects.get(unicef_id=unicef_id)
        except GrievanceTicket.DoesNotExist:
            return queryset.none()

        payment_ids = set()

        for ticket_type, lookups in GrievanceTicket.SEARCH_TICKET_TYPES_LOOKUPS.items():
            if (
                "payment_record" in lookups
                and hasattr(ticket, ticket_type)
                and (details := getattr(ticket, ticket_type))
            ):
                payment_field = lookups["payment_record"]
                obj = details
                for field in payment_field.split("__"):
                    obj = getattr(obj, field, None)
                    if obj is None:
                        break
                if obj and hasattr(obj, "id"):
                    payment_ids.add(obj.id)

        if payment_ids:
            return queryset.filter(id__in=payment_ids)

        return queryset.none()

    def filter_active_programs_only(self, queryset: QuerySet, name: str, value: bool) -> QuerySet:
        if value:
            return queryset.filter(program__status=Program.ACTIVE)
        return queryset


class PaymentPlanFilter(FilterSet):
    cycle = django_filters.UUIDFilter(field_name="cycle__id")
    search = django_filters.CharFilter(method="search_filter")
    status = django_filters.MultipleChoiceFilter(choices=PaymentPlan.Status.choices)
    plan_type = django_filters.ChoiceFilter(choices=PaymentList.PlanType.choices)
    ordering = OrderingFilter(
        fields=(
            ("unicef_id", "unicef_id"),
            ("name", "name"),
            ("created_at", "created_at"),
            ("cycle__title", "cycle"),
            ("status", "status"),
        )
    )

    class Meta:
        model = PaymentPlan
        fields = ["cycle", "status", "plan_type"]

    def search_filter(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(Q(id__icontains=value) | Q(unicef_id__icontains=value) | Q(name__istartswith=value))


class PaymentVerificationRecordFilter(FilterSet):
    search = django_filters.CharFilter(method="search_filter")
    verification_status = django_filters.MultipleChoiceFilter(
        field_name="payment_verifications__status",
        choices=PaymentVerification.STATUS_CHOICES,
    )
    verification_channel = django_filters.MultipleChoiceFilter(
        field_name="payment_verifications__payment_verification_plan__verification_channel",
        choices=PaymentVerificationPlan.VERIFICATION_CHANNEL_CHOICES,
    )
    verification_plan_id = django_filters.UUIDFilter(
        field_name="payment_verifications__payment_verification_plan__id",
    )
    ordering = OrderingFilter(
        fields=(
            ("unicef_id", "unicef_id"),
            (
                "payment_verifications__payment_verification_plan__verification_channel",
                "verification_channel",
            ),
            (
                "payment_verifications__payment_verification_plan__id",
                "verification_plan_id",
            ),
            ("payment_verifications__status", "verification_status"),
            ("head_of_household__full_name", "head_of_household"),
            ("household__unicef_id", "household_unicef_id"),
            ("delivered_quantity", "delivered_quantity"),
            ("payment_verifications__received_amount", "received_amount"),
            ("head_of_household__phone_no", "phone_no"),
            ("head_of_household__phone_no_alternative", "phone_no_alternative"),
        )
    )

    class Meta:
        model = Payment
        fields = []

    def search_filter(self, qs: QuerySet, name: str, value: str) -> "QuerySet[Payment]":
        return qs.filter(unicef_id__iexact=value)


class StableOrderingFilter(OrderingFilter):
    """OrderingFilter that always appends a unique tie-breaker.

    `order_by()` replaces the model's `Meta.ordering`, so rows tied on the requested column have
    no defined relative order. With LIMIT/OFFSET pagination that lets a row appear on two pages
    or on none, because each page is a separate query and Postgres may re-plan it.
    """

    def filter(self, qs: QuerySet, value: Any) -> QuerySet:
        ordering = [self.get_ordering_value(param) for param in value] if value else ["-created_at"]
        return qs.order_by(*ordering, "pk")


PAYMENT_STATUS_FILTER_CHOICES = tuple(
    choice for choice in Payment.STATUS_CHOICE if choice[0] not in (Payment.STATUS_NOT_ELIGIBLE, Payment.STATUS_SUCCESS)
)
INELIGIBILITY_CAUSE_CHOICES = (
    ("conflicted", "Hard Conflict"),
    ("excluded", "Manual Exclusion"),
    ("invalid_wallet", "Invalid Wallet"),
)


class BasePaymentSearchFilter(FilterSet):
    collector_full_name = django_filters.CharFilter(method="filter_collector_full_name")
    household_unicef_id = django_filters.CharFilter(
        field_name="household__unicef_id",
        lookup_expr="iexact",
    )
    individual_unicef_id = django_filters.CharFilter(
        field_name="household__individuals__unicef_id",
        lookup_expr="iexact",
    )
    payment_unicef_id = django_filters.CharFilter(
        field_name="unicef_id",
        lookup_expr="iexact",
    )
    collector_id = django_filters.CharFilter(field_name="collector_id")

    ordering = StableOrderingFilter(
        fields=(
            ("unicef_id", "unicef_id"),
            ("household__unicef_id", "household__unicef_id"),
            ("household__size", "household__size"),
            ("collector__full_name", "collector__full_name"),
            ("created_at", "created_at"),
            ("household__admin2__name", "household__admin2__name"),
            ("financial_service_provider__name", "financial_service_provider__name"),
            ("entitlement_quantity_usd", "entitlement_quantity_usd"),
            ("delivered_quantity", "delivered_quantity"),
            ("fsp_auth_code", "fsp_auth_code"),
            ("reconciliation_rank", "reconciliation_rank"),
        )
    )

    class Meta:
        model = Payment
        fields = []

    def filter_collector_full_name(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        return queryset.filter(
            Q(collector__full_name__icontains=value) | Q(collector__full_name_latin__icontains=value)
        )

    def filter_queryset(self, queryset: QuerySet) -> "QuerySet[Payment]":
        queryset = queryset.annotate(
            reconciliation_rank=Case(
                # PARTIAL is also in DELIVERED_STATUSES, so it has to be matched first.
                When(status=Payment.STATUS_DISTRIBUTION_PARTIAL, then=Value(2)),
                When(status__in=Payment.DELIVERED_STATUSES, then=Value(1)),
                When(status=Payment.STATUS_NOT_DISTRIBUTED, then=Value(3)),
                When(status=Payment.STATUS_ERROR, then=Value(4)),
                When(status=Payment.STATUS_FORCE_FAILED, then=Value(5)),
                When(status=Payment.STATUS_MANUALLY_CANCELLED, then=Value(6)),
                When(status__in=Payment.PENDING_STATUSES, then=Value(7)),
                When(status=Payment.STATUS_NOT_ELIGIBLE, then=Value(8)),
                default=Value(99),
                output_field=IntegerField(),
            )
        )
        return super().filter_queryset(queryset)


class PaymentSearchFilter(BasePaymentSearchFilter):
    status = django_filters.ChoiceFilter(choices=PAYMENT_STATUS_FILTER_CHOICES)


class NotEligiblePaymentSearchFilter(BasePaymentSearchFilter):
    ineligibility_cause = django_filters.MultipleChoiceFilter(
        choices=INELIGIBILITY_CAUSE_CHOICES,
        method="filter_ineligibility_cause",
    )

    @staticmethod
    def filter_ineligibility_cause(queryset: QuerySet, name: str, value: list[str]) -> QuerySet:
        causes = Q()
        if "conflicted" in value:
            causes |= Q(conflicted=True)
        if "excluded" in value:
            causes |= Q(excluded=True)
        if "invalid_wallet" in value:
            causes |= Q(has_valid_wallet=False)
        return queryset.filter(causes)

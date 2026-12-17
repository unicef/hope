import re

from django.db.models import QuerySet
from django_filters import BooleanFilter, CharFilter, DateFromToRangeFilter, FilterSet

from hope.models import BusinessArea


class UpdatedAtFilter(FilterSet):
    updated_at = DateFromToRangeFilter()


class BusinessAreaFilter(UpdatedAtFilter):
    class Meta:
        model = BusinessArea
        fields = ("active",)


# IND- and a digit go to the exact unicef_id match, so a partial ID finds nothing
INDIVIDUAL_UNICEF_ID_LIKE_RE = re.compile(r"IND-[0-9]\S*")


class OfficeSearchFilterMixin(FilterSet):
    """Mixin for FilterSets that support office_search parameter.

    Filters querysets based on UNICEF ID prefixes:
    - HH-XXX: Household
    - IND-XXX: Individual by UNICEF ID only, when a digit follows IND- (otherwise searched as without a prefix)
    - PP-XXX: Payment Plan
    - RCPT-XXX: Payment (Receipt)
    - GRV-XXX: Grievance Ticket
    Prefixes match in any case; the ID is upper-cased, as stored.
    When searching without a prefix, defaults to individual search by phone number or name.
    A prefix the FilterSet has no handler for returns no results.

    Also supports filtering by active programs only.
    """

    office_search = CharFilter(method="filter_office_search")
    active_programs_only = BooleanFilter(method="filter_active_programs_only")

    def filter_office_search(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        value = value.strip()

        handlers = [
            ("HH-", "filter_by_household_for_office_search"),
            ("IND-", "filter_by_individual_unicef_id_for_office_search"),
            ("PP-", "filter_by_payment_list_for_office_search"),
            ("RCPT-", "filter_by_payment_for_office_search"),
            ("GRV-", "filter_by_grievance_for_office_search"),
        ]

        # unicef_id is stored upper-case; matching it with iexact would skip its index
        unicef_id = value.upper()
        for prefix, handler_name in handlers:
            if not unicef_id.startswith(prefix):
                continue
            if prefix == "IND-" and not INDIVIDUAL_UNICEF_ID_LIKE_RE.fullmatch(unicef_id):
                break
            handler = getattr(self, handler_name, None)
            if handler is None:
                return queryset.none()
            return handler(queryset, unicef_id)

        # No prefix - treat as individual search (phone number or name)
        return self.filter_by_individual_for_office_search(queryset, value)

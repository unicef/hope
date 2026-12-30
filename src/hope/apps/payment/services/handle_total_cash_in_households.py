from uuid import UUID

from django.db import transaction
from django.db.models import F, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce

from hope.apps.household.api.caches import invalidate_household_list_cache
from hope.models import Household, Payment


def handle_total_cash_in_specific_households(id_list: list[UUID]) -> None:
    if not id_list:
        return

    total_cash_received_payment_subquery = Subquery(
        Payment.objects.filter(status__in=Payment.DELIVERED_STATUSES, household__pk=OuterRef("pk"))
        .values("household__pk")
        .annotate(sum_delivered_quantity=Sum("delivered_quantity"))
        .values("sum_delivered_quantity")[:1]
    )
    total_cash_received_usd_payment_subquery = Subquery(
        Payment.objects.filter(status__in=Payment.DELIVERED_STATUSES, household__pk=OuterRef("pk"))
        .values("household__pk")
        .annotate(sum_delivered_quantity_usd=Sum("delivered_quantity_usd"))
        .values("sum_delivered_quantity_usd")[:1]
    )
    with transaction.atomic():
        # Locked first, so that the sums include payments of a parallel import that is about to commit.
        # no_key, so that new payments for these households don't wait for the lock.
        program_ids = set(
            Household.objects.select_for_update(no_key=True)
            .filter(id__in=id_list)
            .order_by("pk")
            .values_list("program_id", flat=True)
        )
        Household.objects.filter(id__in=id_list).annotate(
            total_cash_received_from_payments=Coalesce(total_cash_received_payment_subquery, 0),
            total_cash_received_from_payments_usd=Coalesce(total_cash_received_usd_payment_subquery, 0),
        ).update(
            total_cash_received=F("total_cash_received_from_payments"),
            total_cash_received_usd=F("total_cash_received_from_payments_usd"),
        )
    for program_id in program_ids:
        invalidate_household_list_cache(program_id)

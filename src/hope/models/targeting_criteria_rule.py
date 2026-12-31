from typing import TYPE_CHECKING

from django.db import models
from django.db.models import Q

from hope.apps.targeting.services.targeting_service import TargetingCriteriaRuleQueryingBase
from hope.models.utils import LongNameIndex, TimeStampedUUIDModel

if TYPE_CHECKING:
    from django.db.models import QuerySet


class TargetingCriteriaRule(TimeStampedUUIDModel, TargetingCriteriaRuleQueryingBase):
    """Set of ANDed Filters."""

    payment_list = models.ForeignKey(
        "payment.PaymentList",
        related_name="rules",
        on_delete=models.CASCADE,
        db_column="payment_plan_id",
    )
    household_ids = models.TextField(blank=True)
    individual_ids = models.TextField(blank=True)
    alternative_collectors_ids = models.TextField(blank=True, help_text="Use Alternative collectors for those IDs")

    class Meta:
        app_label = "targeting"
        ordering = ("id",)
        indexes = [
            LongNameIndex(fields=["created_at"], name="targeting_targetingcriteriarule_created_at_2ca50d1d"),
            LongNameIndex(fields=["updated_at"], name="targeting_targetingcriteriarule_updated_at_e3aeeb64"),
        ]

    def get_filters(self) -> "QuerySet":
        return self.filters.all()

    def get_individuals_filters_blocks(self) -> "QuerySet":
        return self.individuals_filters_blocks.all()

    def get_query(self) -> Q:
        query = super().get_query()

        q_hh_ids = Q(unicef_id__in=self.household_ids.split(", "))
        q_ind_ids = Q(individuals__unicef_id__in=self.individual_ids.split(", "), individuals__withdrawn=False)

        if self.household_ids and self.individual_ids:
            query &= Q(q_hh_ids | q_ind_ids)
            return query

        if self.household_ids:
            query &= q_hh_ids
        if self.individual_ids:
            query &= q_ind_ids

        return query

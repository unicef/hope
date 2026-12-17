import logging

from hope.models import (
    Household,
    Individual,
    PaymentList,
    Program,
    TargetingCriteriaRule,
    TargetingCriteriaRuleFilter,
    TargetingIndividualBlockRuleFilter,
    TargetingIndividualRuleFilterBlock,
)

logger = logging.getLogger(__name__)


def get_existing_unicef_ids(ids_string: str, model: type[Household] | type[Individual], program: Program) -> str:
    ids_list = [i.strip() for i in ids_string.split(",")]
    return ", ".join(
        str(unicef_id)
        for unicef_id in model.objects.filter(unicef_id__in=ids_list, program=program)
        .order_by("unicef_id")
        .values_list("unicef_id", flat=True)
        if unicef_id is not None
    )


def from_input_to_targeting_criteria(
    targeting_criteria_input: dict, program: "Program", payment_list: PaymentList
) -> None:
    # TODO: FIX ME PLEASE ["rules"] ????
    for rule in targeting_criteria_input.pop("rules", []):
        household_ids = rule.get("household_ids", "")
        individual_ids = rule.get("individual_ids", "")
        households_filters_blocks = rule.get("households_filters_blocks", [])
        individuals_filters_blocks = rule.get("individuals_filters_blocks", [])
        if household_ids:
            household_ids = get_existing_unicef_ids(household_ids, Household, program)
        if individual_ids:
            individual_ids = get_existing_unicef_ids(individual_ids, Individual, program)

        tc_rule = TargetingCriteriaRule(
            payment_list=payment_list,
            household_ids=household_ids,
            individual_ids=individual_ids,
            alternative_collectors_ids=rule.get("alternative_collectors_ids", ""),
        )
        tc_rule.save()
        for hh_filter in households_filters_blocks:
            tc_rule_filter = TargetingCriteriaRuleFilter(targeting_criteria_rule=tc_rule, **hh_filter)
            tc_rule_filter.save()

        for ind_filter_block in individuals_filters_blocks:
            ind_block = TargetingIndividualRuleFilterBlock(targeting_criteria_rule=tc_rule)
            ind_block.save()
            for ind_filter in ind_filter_block.get("individual_block_filters", []):
                individual_filter = TargetingIndividualBlockRuleFilter(
                    individuals_filters_block=ind_block, **ind_filter
                )
                individual_filter.save()

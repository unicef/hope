from collections import Counter
import logging

from hope.apps.core.utils import map_unicef_ids_to_households_unicef_ids
from hope.models import (
    Household,
    Individual,
    PaymentPlan,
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
        model.objects.filter(unicef_id__in=ids_list, program=program)
        .order_by("unicef_id")
        .values_list("unicef_id", flat=True)
    )


def _split_unicef_ids(ids_string: str | None) -> list[str]:
    return [i.strip() for i in (ids_string or "").split(",") if i.strip()]


def check_entered_ids(rules: list[dict], excluded_ids: str, program: Program) -> dict[str, list[str]]:
    entered_hh_ids = [i for rule in rules for i in _split_unicef_ids(rule.get("household_ids"))]
    entered_ind_ids = [i for rule in rules for i in _split_unicef_ids(rule.get("individual_ids"))]
    occurrences = Counter(entered_hh_ids + entered_ind_ids)

    household_of: dict[str, str] = {}
    withdrawn: set[str] = set()
    households = Household.objects.filter(program=program, unicef_id__in=set(entered_hh_ids)).values_list(
        "unicef_id", "withdrawn"
    )
    for unicef_id, household_withdrawn in households:
        household_of[unicef_id] = unicef_id
        if household_withdrawn:
            withdrawn.add(unicef_id)
    individuals = Individual.objects.filter(
        program=program, unicef_id__in=set(entered_ind_ids), household__isnull=False
    ).values_list("unicef_id", "withdrawn", "household__unicef_id", "household__withdrawn")
    for unicef_id, individual_withdrawn, household_unicef_id, household_withdrawn in individuals:
        household_of[unicef_id] = household_unicef_id
        if individual_withdrawn or household_withdrawn:
            withdrawn.add(unicef_id)
    excluded_households = set(map_unicef_ids_to_households_unicef_ids(excluded_ids))

    result: dict[str, list[str]] = {"duplicate": [], "invalid": [], "withdrawn": [], "excluded": [], "included": []}
    included_households: set[str] = set()
    for unicef_id, count in occurrences.items():
        result["duplicate"].extend([unicef_id] * (count - 1))
        if unicef_id not in household_of:
            result["invalid"].append(unicef_id)
        elif unicef_id in withdrawn:
            result["withdrawn"].append(unicef_id)
        elif household_of[unicef_id] in excluded_households:
            result["excluded"].append(unicef_id)
        else:
            result["included"].append(unicef_id)
            included_households.add(household_of[unicef_id])
    result["included_households"] = sorted(included_households)
    return result


def from_input_to_targeting_criteria(
    targeting_criteria_input: dict, program: "Program", payment_plan: PaymentPlan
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
            payment_plan=payment_plan,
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

from datetime import date
from typing import Any

from dateutil.relativedelta import relativedelta
import pytest
from selenium.webdriver import Keys

from extras.test_utils.factories import (
    DataCollectingTypeFactory,
    FlexibleAttributeForPDUFactory,
    HouseholdFactory,
    IndividualFactory,
    PaymentPlanFactory,
    PaymentPlanPurposeFactory,
)
from extras.test_utils.factories.payment import (
    DeliveryMechanismFactory,
    FinancialServiceProviderFactory,
    PaymentListFactory,
)
from extras.test_utils.factories.program import ProgramCycleFactory, ProgramFactory
from extras.test_utils.factories.steficon import RuleCommitFactory
from extras.test_utils.factories.targeting import TargetingCriteriaRuleFactory, TargetingCriteriaRuleFilterFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.apps.household.const import FEMALE, HEARING, MALE, REFUGEE, SEEING
from hope.apps.payment.services.payment_list_services import PaymentListService
from hope.models import (
    BeneficiaryGroup,
    BusinessArea,
    DataCollectingType,
    FlexibleAttribute,
    Household,
    Individual,
    PaymentList,
    PaymentPlan,
    PaymentPlanPurpose,
    PeriodicFieldData,
    Program,
    ProgramCycle,
    Rule,
)

PURPOSE_NAME = "Test Purpose"
OTHER_PURPOSE_NAME = "Other Purpose"
GROUP_NAME = "Test Group"
CYCLE_TITLE = "Test Cycle"
SECOND_CYCLE_TITLE = "Second Cycle"
SECOND_GROUP_NAME = "Second Group"
BUILT_TP_NAME = "Built TP"
RULE_NAME = "Household Size Score"
RULE_DEFINITION = 'result.value = context["household"].size'
STATUS = 'div[data-cy="target-population-status"]'
HOUSEHOLDS_COUNT = '[data-cy="total-number-of-households-count"]'
CRITERIA = 'div[data-cy="criteria-container"]'
HOUSEHOLD_SIZE = "What is the Household size?"
CREATE_PERMISSIONS = (
    Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
    Permissions.TARGETING_VIEW_LIST,
    Permissions.TARGETING_VIEW_DETAILS,
    Permissions.TARGETING_CREATE,
    Permissions.PM_PAYMENT_PLAN_VIEW_LIST,
    Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
    Permissions.PM_PROGRAMME_CYCLE_VIEW_LIST,
)


def tp_url(tp: PaymentList) -> str:
    return f"/{tp.business_area.slug}/programs/{tp.program_cycle.program.code}/target-population/{tp.id}"


def open_new_tp_form(browser: HopeTestBrowser, group: PaymentPlan, name: str) -> None:
    program = group.cycle.program
    browser.open(f"/{program.business_area.slug}/programs/{program.code}/target-population/create")
    browser.click('[data-cy="filters-program-cycle-autocomplete"]')
    browser.select_listbox_element(CYCLE_TITLE)
    browser.wait_for_element_clickable('[data-cy="filters-payment-plan-autocomplete"] input')
    browser.click('[data-cy="filters-payment-plan-autocomplete"]')
    browser.select_listbox_element(GROUP_NAME)
    browser.type('input[data-cy="input-name"]', name)
    browser.select_chip_option(PURPOSE_NAME, '[data-cy="input-payment-plan-purposes"]')


HOUSEHOLD_BLOCK = "householdsFiltersBlocks[{}]"
INDIVIDUAL_BLOCK = "individualsFiltersBlocks[0].individualBlockFilters[0]"


def choose_criteria_field(browser: HopeTestBrowser, block: str, field: str) -> None:
    """Pick `field` in the field chooser of the rule `block`, e.g. `householdsFiltersBlocks[0]`."""
    selector = f'[data-cy="field-chooser-{block}"] input'
    browser.type(selector, field)
    browser.select_listbox_element(field)


def select_many(browser: HopeTestBrowser, selector: str, *values: str) -> None:
    """Tick `values` in the multiple-choice select at `selector` and close it."""
    browser.click(selector)
    for value in values:
        browser.click(f'li[data-cy="select-option-{value}"]')
    browser.send_keys('ul[role="listbox"]', Keys.ESCAPE)
    browser.wait_for_element_absent('ul[role="listbox"]')


def save_criteria_dialog(browser: HopeTestBrowser) -> None:
    browser.click('[role="dialog"] button[data-cy="button-target-population-add-criteria"]')


def accept_missing_fsp_warning(browser: HopeTestBrowser) -> None:
    browser.click('button[data-cy="button-confirm"]')
    browser.wait_for_element_absent('[role="dialog"]')


def save_new_tp(browser: HopeTestBrowser, name: str) -> PaymentList:
    browser.click('button[data-cy="button-target-population-create"]')
    browser.wait_for_text(name, 'h5[data-cy="page-header-title"]', timeout=20)
    return PaymentList.objects.get(name=name)


def targeted_household_ids(tp: PaymentList) -> set[str]:
    return set(tp.payment_items.values_list("household__unicef_id", flat=True))


@pytest.fixture
def tp_purpose() -> PaymentPlanPurpose:
    return PaymentPlanPurposeFactory(name=PURPOSE_NAME)


@pytest.fixture
def targeting_program(business_area: BusinessArea, tp_purpose: PaymentPlanPurpose) -> Program:
    # Program.clean() requires at least one purpose before status=ACTIVE save
    prog = ProgramFactory(
        business_area=business_area,
        status=Program.DRAFT,
        cycle=False,
        data_collecting_type__individual_filters_available=True,
    )
    prog.payment_plan_purposes.add(tp_purpose)
    prog.status = Program.ACTIVE
    prog.save()
    return prog


@pytest.fixture
def targeting_household(targeting_program: Program) -> Household:
    return HouseholdFactory(
        unicef_id="HH-22-0001.0001",
        business_area=targeting_program.business_area,
        program=targeting_program,
    )


@pytest.fixture
def targeting_cycle(targeting_program: Program) -> ProgramCycle:
    return ProgramCycleFactory(program=targeting_program, title=CYCLE_TITLE)


@pytest.fixture
def targeting_group(targeting_cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(cycle=targeting_cycle, name=GROUP_NAME)


@pytest.fixture
def second_targeting_cycle(targeting_program: Program) -> ProgramCycle:
    return ProgramCycleFactory(program=targeting_program, title=SECOND_CYCLE_TITLE)


@pytest.fixture
def second_targeting_group(second_targeting_cycle: ProgramCycle) -> PaymentPlan:
    return PaymentPlanFactory(cycle=second_targeting_cycle, name=SECOND_GROUP_NAME)


@pytest.fixture
def targeting_tp(targeting_group: PaymentPlan, tp_purpose: PaymentPlanPurpose) -> PaymentList:
    tp = PaymentListFactory(
        name="Test TP",
        program_cycle=targeting_group.cycle,
        payment_plan=targeting_group,
        status=PaymentList.Status.TP_OPEN,
        business_area=targeting_group.cycle.program.business_area,
    )
    tp.payment_plan_purposes.add(tp_purpose)
    rule = TargetingCriteriaRuleFactory(payment_list=tp)
    TargetingCriteriaRuleFilterFactory(targeting_criteria_rule=rule, comparison_method="RANGE", arguments=[1, 10])
    # Remove any stale PPs in this cycle that could make targeting_tp appear non-latest
    PaymentList.objects.filter(program_cycle=targeting_group.cycle).exclude(id=tp.id).delete()
    return tp


@pytest.fixture
def other_purpose() -> PaymentPlanPurpose:
    return PaymentPlanPurposeFactory(name=OTHER_PURPOSE_NAME)


@pytest.fixture
def later_tp(targeting_tp: PaymentList, targeting_group: PaymentPlan) -> PaymentList:
    return PaymentListFactory(
        program_cycle=targeting_tp.program_cycle,
        payment_plan=targeting_group,
        status=PaymentList.Status.TP_OPEN,
        business_area=targeting_tp.business_area,
    )


@pytest.fixture
def sized_households(targeting_program: Program) -> list[Household]:
    return [
        HouseholdFactory(
            unicef_id=f"HH-23-0000.000{size}",
            size=size,
            business_area=targeting_program.business_area,
            program=targeting_program,
        )
        for size in (1, 3, 5)
    ]


@pytest.fixture
def built_tp(
    targeting_group: PaymentPlan,
    tp_purpose: PaymentPlanPurpose,
    sized_households: list[Household],
) -> PaymentList:
    tp = PaymentListFactory(
        name=BUILT_TP_NAME,
        program_cycle=targeting_group.cycle,
        payment_plan=targeting_group,
        status=PaymentList.Status.TP_OPEN,
        business_area=targeting_group.cycle.program.business_area,
    )
    tp.payment_plan_purposes.add(tp_purpose)
    rule = TargetingCriteriaRuleFactory(payment_list=tp)
    TargetingCriteriaRuleFilterFactory(targeting_criteria_rule=rule, comparison_method="RANGE", arguments=[1, 10])
    PaymentListService(tp).full_rebuild()
    tp.build_status = PaymentList.BuildStatus.BUILD_STATUS_OK
    tp.save(update_fields=["build_status"])
    tp.refresh_from_db()
    return tp


@pytest.fixture
def locked_tp(built_tp: PaymentList) -> PaymentList:
    # Mark Ready needs an FSP on the group and a delivery mechanism on the target population.
    group = built_tp.payment_plan
    group.financial_service_provider = FinancialServiceProviderFactory()
    group.save(update_fields=["financial_service_provider"])
    built_tp.status = PaymentList.Status.TP_LOCKED
    built_tp.delivery_mechanism = DeliveryMechanismFactory()
    built_tp.save(update_fields=["status", "delivery_mechanism"])
    return built_tp


@pytest.fixture
def household_size_rule(business_area: BusinessArea) -> Rule:
    commit = RuleCommitFactory(
        rule__name=RULE_NAME,
        rule__type=Rule.TYPE_TARGETING,
        rule__enabled=True,
        rule__definition=RULE_DEFINITION,
        definition=RULE_DEFINITION,
        enabled=True,
        is_release=True,
    )
    commit.rule.allowed_business_areas.add(business_area)
    return commit.rule


@pytest.fixture
def social_targeting_program(business_area: BusinessArea, tp_purpose: PaymentPlanPurpose) -> Program:
    # The "People" beneficiary group is seeded by create_super_user.
    prog = ProgramFactory(
        business_area=business_area,
        status=Program.DRAFT,
        cycle=False,
        data_collecting_type=DataCollectingTypeFactory(
            type=DataCollectingType.Type.SOCIAL, individual_filters_available=True
        ),
        beneficiary_group=BeneficiaryGroup.objects.get(name="People"),
    )
    prog.payment_plan_purposes.add(tp_purpose)
    prog.status = Program.ACTIVE
    prog.save()
    return prog


@pytest.fixture
def social_targeting_group(social_targeting_program: Program) -> PaymentPlan:
    cycle = ProgramCycleFactory(program=social_targeting_program, title=CYCLE_TITLE)
    return PaymentPlanFactory(cycle=cycle, name=GROUP_NAME)


def years_ago(years: int) -> date:
    return date.today() - relativedelta(years=years)


@pytest.fixture
def composed_households(targeting_program: Program) -> list[Household]:
    """Two households whose members give distinct counts: 3 female children, 1 male child, 1 of each adult."""
    first = HouseholdFactory(
        size=3,
        business_area=targeting_program.business_area,
        program=targeting_program,
        head_of_household__sex=MALE,
        head_of_household__birth_date=years_ago(40),
    )
    second = HouseholdFactory(
        size=3,
        business_area=targeting_program.business_area,
        program=targeting_program,
        head_of_household__sex=FEMALE,
        head_of_household__birth_date=years_ago(30),
    )
    members = [(first, MALE, 10), (first, FEMALE, 5), (second, FEMALE, 3), (second, FEMALE, 7)]
    for household, sex, age in members:
        IndividualFactory(
            household=household,
            business_area=household.business_area,
            program=household.program,
            registration_data_import=household.registration_data_import,
            sex=sex,
            birth_date=years_ago(age),
        )
    return [first, second]


@pytest.fixture
def composed_tp(
    targeting_group: PaymentPlan,
    tp_purpose: PaymentPlanPurpose,
    composed_households: list[Household],
) -> PaymentList:
    tp = PaymentListFactory(
        name="Composed TP",
        created_by__first_name="Anna",
        created_by__last_name="Creator",
        program_cycle=targeting_group.cycle,
        payment_plan=targeting_group,
        status=PaymentList.Status.TP_OPEN,
        business_area=targeting_group.cycle.program.business_area,
    )
    tp.payment_plan_purposes.add(tp_purpose)
    TargetingCriteriaRuleFactory(
        payment_list=tp, household_ids=", ".join(household.unicef_id for household in composed_households)
    )
    PaymentListService(tp).full_rebuild()
    tp.build_status = PaymentList.BuildStatus.BUILD_STATUS_OK
    tp.save(update_fields=["build_status"])
    tp.refresh_from_db()
    return tp


@pytest.fixture
def residence_households(targeting_program: Program) -> dict[str, Household]:
    return {
        status: HouseholdFactory(
            residence_status=status, business_area=targeting_program.business_area, program=targeting_program
        )
        for status in ("HOST", REFUGEE)
    }


@pytest.fixture
def disability_people(social_targeting_program: Program) -> dict[str, Individual]:
    return {
        name: HouseholdFactory(
            size=1,
            business_area=social_targeting_program.business_area,
            program=social_targeting_program,
            head_of_household__observed_disability=disabilities,
        ).head_of_household
        for name, disabilities in (("with-disability", [SEEING, HEARING]), ("without-disability", []))
    }


def create_pdu_attribute(program: Program, label: str, subtype: str, rounds_names: list[str]) -> FlexibleAttribute:
    return FlexibleAttributeForPDUFactory(
        program=program,
        label=label,
        pdu_data__subtype=subtype,
        pdu_data__number_of_rounds=len(rounds_names),
        pdu_data__rounds_names=rounds_names,
    )


@pytest.fixture
def pdu_attributes(targeting_program: Program) -> dict[str, FlexibleAttribute]:
    return {
        "string": create_pdu_attribute(
            targeting_program, "Test String Attribute", PeriodicFieldData.STRING, ["Test Round String 1"]
        ),
        "bool": create_pdu_attribute(
            targeting_program,
            "Test Bool Attribute",
            PeriodicFieldData.BOOL,
            ["Test Round Bool 1", "Test Round Bool 2"],
        ),
        "decimal": create_pdu_attribute(
            targeting_program, "Test Decimal Attribute", PeriodicFieldData.DECIMAL, ["Test Round Decimal 1"]
        ),
        "date": create_pdu_attribute(
            targeting_program, "Test Date Attribute", PeriodicFieldData.DATE, ["Test Round Date 1"]
        ),
    }


def pdu_values(attributes: dict[str, FlexibleAttribute], **values_by_kind: tuple[str, Any]) -> dict[str, Any]:
    """Build flex_fields from `kind=(round, value)` pairs, e.g. `string=("1", "Text")`."""
    return {
        attributes[kind].name: {round_number: {"value": value}}
        for kind, (round_number, value) in values_by_kind.items()
    }


@pytest.fixture
def pdu_individuals(targeting_program: Program, pdu_attributes: dict[str, FlexibleAttribute]) -> dict[str, Individual]:
    """Heads of three households: `first` and `second` have a value for every PDU field, `empty` has none."""
    flex_fields = {
        "first": pdu_values(
            pdu_attributes, string=("1", "Text"), bool=("2", True), decimal=("1", 2.5), date=("1", "2022-02-02")
        ),
        "second": pdu_values(
            pdu_attributes, string=("1", "Test"), bool=("2", False), decimal=("1", 7.0), date=("1", "2022-10-02")
        ),
        "empty": pdu_values(pdu_attributes, string=("1", None)),
    }
    return {
        name: HouseholdFactory(
            size=1,
            business_area=targeting_program.business_area,
            program=targeting_program,
            head_of_household__flex_fields=fields,
        ).head_of_household
        for name, fields in flex_fields.items()
    }


@pytest.fixture
def social_pdu_people(social_targeting_program: Program) -> dict[str, Individual]:
    attribute = create_pdu_attribute(
        social_targeting_program, "Test String Attribute SW", PeriodicFieldData.STRING, ["Test Round String 1"]
    )
    values = {"text": "Text", "failed": "Failed"}
    return {
        name: HouseholdFactory(
            size=1,
            business_area=social_targeting_program.business_area,
            program=social_targeting_program,
            head_of_household__flex_fields={attribute.name: {"1": {"value": value}}},
        ).head_of_household
        for name, value in values.items()
    }

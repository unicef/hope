import pytest

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
    PaymentListFactory,
    ProgramFactory,
    TargetingCriteriaRuleFactory,
    TargetingCriteriaRuleFilterFactory,
    TicketNeedsAdjudicationDetailsFactory,
)
from hope.apps.grievance.models import GrievanceTicket
from hope.apps.household.const import ROLE_PRIMARY
from hope.apps.targeting.services.targeting_service import TargetingCriteriaQueryingBase
from hope.models import Household

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area():
    return BusinessAreaFactory(slug="afghanistan")


@pytest.fixture
def program(business_area):
    return ProgramFactory(business_area=business_area)


@pytest.fixture
def household(program):
    return HouseholdFactory(business_area=program.business_area, program=program, size=2, create_role=False)


@pytest.fixture
def unrelated_household(program):
    return HouseholdFactory(business_area=program.business_area, program=program, size=2, create_role=False)


@pytest.fixture
def other_member(household):
    return IndividualFactory(household=household)


@pytest.fixture
def collector(household):
    collector = IndividualFactory(household=None, business_area=household.business_area, program=household.program)
    IndividualRoleInHouseholdFactory(household=household, individual=collector, role=ROLE_PRIMARY)
    return collector


@pytest.fixture
def golden_record(program):
    return IndividualFactory(household=None, business_area=program.business_area, program=program)


@pytest.fixture
def closed_duplicate_ticket(business_area, golden_record):
    return TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=business_area,
        ticket__status=GrievanceTicket.STATUS_CLOSED,
        golden_records_individual=golden_record,
    )


@pytest.fixture
def open_duplicate_ticket(business_area, golden_record):
    return TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=business_area,
        ticket__status=GrievanceTicket.STATUS_IN_PROGRESS,
        golden_records_individual=golden_record,
    )


@pytest.fixture
def second_closed_duplicate_ticket(business_area, golden_record):
    return TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=business_area,
        ticket__status=GrievanceTicket.STATUS_CLOSED,
        golden_records_individual=golden_record,
    )


@pytest.fixture
def member_duplicate_in_closed_and_open_ticket(household, closed_duplicate_ticket, open_duplicate_ticket):
    closed_duplicate_ticket.possible_duplicates.add(household.head_of_household)
    open_duplicate_ticket.possible_duplicates.add(household.head_of_household)


@pytest.fixture
def members_split_between_closed_and_open_ticket(
    household, other_member, closed_duplicate_ticket, open_duplicate_ticket
):
    closed_duplicate_ticket.possible_duplicates.add(household.head_of_household)
    open_duplicate_ticket.possible_duplicates.add(other_member)


@pytest.fixture
def member_golden_record_of_closed_and_open_ticket(business_area, household):
    TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=business_area,
        ticket__status=GrievanceTicket.STATUS_CLOSED,
        golden_records_individual=household.head_of_household,
    )
    TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=business_area,
        ticket__status=GrievanceTicket.STATUS_IN_PROGRESS,
        golden_records_individual=household.head_of_household,
    )


@pytest.fixture
def collector_duplicate_in_closed_and_open_ticket(collector, closed_duplicate_ticket, open_duplicate_ticket):
    closed_duplicate_ticket.possible_duplicates.add(collector)
    open_duplicate_ticket.possible_duplicates.add(collector)


@pytest.fixture
def collector_golden_record_of_closed_and_open_ticket(business_area, collector):
    TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=business_area,
        ticket__status=GrievanceTicket.STATUS_CLOSED,
        golden_records_individual=collector,
    )
    TicketNeedsAdjudicationDetailsFactory(
        ticket__business_area=business_area,
        ticket__status=GrievanceTicket.STATUS_IN_PROGRESS,
        golden_records_individual=collector,
    )


@pytest.fixture
def member_duplicate_in_two_closed_tickets(household, closed_duplicate_ticket, second_closed_duplicate_ticket):
    closed_duplicate_ticket.possible_duplicates.add(household.head_of_household)
    second_closed_duplicate_ticket.possible_duplicates.add(household.head_of_household)


@pytest.fixture
def household_with_closed_ticket_only(program):
    return HouseholdFactory(business_area=program.business_area, program=program, size=2, create_role=False)


@pytest.fixture
def open_ticket_in_one_household_and_closed_ticket_in_another(
    household, household_with_closed_ticket_only, closed_duplicate_ticket, open_duplicate_ticket
):
    open_duplicate_ticket.possible_duplicates.add(household.head_of_household)
    closed_duplicate_ticket.possible_duplicates.add(household_with_closed_ticket_only.head_of_household)


@pytest.fixture
def payment_list_with_flag_and_rule_matching_both_households(program):
    payment_list = PaymentListFactory(
        program_cycle=program.cycles.first(),
        business_area=program.business_area,
        flag_exclude_if_active_adjudication_ticket=True,
    )
    rule = TargetingCriteriaRuleFactory(payment_list=payment_list)
    TargetingCriteriaRuleFilterFactory(
        targeting_criteria_rule=rule,
        field_name="size",
        comparison_method="RANGE",
        arguments=[1, 10],
    )
    return payment_list


@pytest.fixture
def criteria_with_flag():
    criteria = TargetingCriteriaQueryingBase()
    criteria.flag_exclude_if_active_adjudication_ticket = True
    return criteria


@pytest.fixture
def criteria_without_flag():
    criteria = TargetingCriteriaQueryingBase()
    criteria.flag_exclude_if_active_adjudication_ticket = False
    return criteria


@pytest.mark.usefixtures("member_duplicate_in_closed_and_open_ticket")
def test_member_in_possible_duplicates_of_closed_and_open_ticket_excludes_household(
    unrelated_household, criteria_with_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(criteria_with_flag.apply_flag_exclude_if_active_adjudication_ticket()).values_list(
                "id", flat=True
            )
        )

    assert household_ids == {unrelated_household.id}


@pytest.mark.usefixtures("members_split_between_closed_and_open_ticket")
def test_member_in_closed_ticket_and_other_member_in_open_ticket_excludes_household(
    unrelated_household, criteria_with_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(criteria_with_flag.apply_flag_exclude_if_active_adjudication_ticket()).values_list(
                "id", flat=True
            )
        )

    assert household_ids == {unrelated_household.id}


@pytest.mark.usefixtures("member_golden_record_of_closed_and_open_ticket")
def test_member_golden_record_of_closed_and_open_ticket_excludes_household(
    unrelated_household, criteria_with_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(criteria_with_flag.apply_flag_exclude_if_active_adjudication_ticket()).values_list(
                "id", flat=True
            )
        )

    assert household_ids == {unrelated_household.id}


@pytest.mark.usefixtures("collector_duplicate_in_closed_and_open_ticket")
def test_collector_in_possible_duplicates_of_closed_and_open_ticket_excludes_household(
    unrelated_household, criteria_with_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(criteria_with_flag.apply_flag_exclude_if_active_adjudication_ticket()).values_list(
                "id", flat=True
            )
        )

    assert household_ids == {unrelated_household.id}


@pytest.mark.usefixtures("collector_golden_record_of_closed_and_open_ticket")
def test_collector_golden_record_of_closed_and_open_ticket_excludes_household(
    unrelated_household, criteria_with_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(criteria_with_flag.apply_flag_exclude_if_active_adjudication_ticket()).values_list(
                "id", flat=True
            )
        )

    assert household_ids == {unrelated_household.id}


@pytest.mark.usefixtures("member_duplicate_in_two_closed_tickets")
def test_member_in_possible_duplicates_of_two_closed_tickets_keeps_household(
    household, unrelated_household, criteria_with_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(criteria_with_flag.apply_flag_exclude_if_active_adjudication_ticket()).values_list(
                "id", flat=True
            )
        )

    assert household_ids == {household.id, unrelated_household.id}


@pytest.mark.usefixtures("open_ticket_in_one_household_and_closed_ticket_in_another")
def test_open_ticket_in_one_household_and_closed_ticket_in_another_excludes_only_first(
    household_with_closed_ticket_only, unrelated_household, criteria_with_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(criteria_with_flag.apply_flag_exclude_if_active_adjudication_ticket()).values_list(
                "id", flat=True
            )
        )

    assert household_ids == {household_with_closed_ticket_only.id, unrelated_household.id}


@pytest.mark.usefixtures("member_duplicate_in_closed_and_open_ticket")
def test_household_list_excludes_household_with_closed_and_open_ticket(
    payment_list_with_flag_and_rule_matching_both_households, unrelated_household, django_assert_num_queries
):
    with django_assert_num_queries(4):
        household_ids = set(
            payment_list_with_flag_and_rule_matching_both_households.household_list.values_list("id", flat=True)
        )

    assert household_ids == {unrelated_household.id}


@pytest.mark.usefixtures("member_duplicate_in_closed_and_open_ticket")
def test_flag_off_keeps_household_with_closed_and_open_ticket(
    household, unrelated_household, criteria_without_flag, django_assert_num_queries
):
    with django_assert_num_queries(1):
        household_ids = set(
            Household.objects.filter(
                criteria_without_flag.apply_flag_exclude_if_active_adjudication_ticket()
            ).values_list("id", flat=True)
        )

    assert household_ids == {household.id, unrelated_household.id}

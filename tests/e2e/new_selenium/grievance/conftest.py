from datetime import date, datetime
from pathlib import Path
from typing import NamedTuple

from dateutil.relativedelta import relativedelta
import pytest

from extras.test_utils.factories.account import UserFactory
from extras.test_utils.factories.accountability import FeedbackFactory
from extras.test_utils.factories.core import BeneficiaryGroupFactory
from extras.test_utils.factories.geo import AreaFactory
from extras.test_utils.factories.grievance import (
    GrievanceTicketFactory,
    TicketNeedsAdjudicationDetailsFactory,
    TicketReferralDetailsFactory,
)
from extras.test_utils.factories.household import (
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
)
from extras.test_utils.factories.payment import PaymentFactory, PaymentPlanFactory
from extras.test_utils.factories.program import ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.constants import PRIORITY_HIGH, PRIORITY_MEDIUM, URGENCY_URGENT, URGENCY_VERY_URGENT
from hope.apps.grievance.models import GrievanceTicket, TicketNeedsAdjudicationDetails
from hope.apps.household.const import ROLE_ALTERNATE, ROLE_PRIMARY
from hope.models import (
    Area,
    BeneficiaryGroup,
    BusinessArea,
    Country,
    DataCollectingType,
    Feedback,
    Household,
    Individual,
    Payment,
    Program,
    User,
)


@pytest.fixture
def social_worker_program(business_area: BusinessArea) -> Program:
    beneficiary_group, _ = BeneficiaryGroup.objects.get_or_create(name="People")
    return ProgramFactory(
        name="Social Program",
        status=Program.ACTIVE,
        business_area=business_area,
        data_collecting_type=DataCollectingType.objects.filter(type=DataCollectingType.Type.SOCIAL).first(),
        beneficiary_group=beneficiary_group,
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )


@pytest.fixture
def household_update_program(business_area: BusinessArea) -> Program:
    beneficiary_group = BeneficiaryGroupFactory(
        name="Household Group",
        group_label="Household",
        group_label_plural="Households",
        member_label="Individual",
        member_label_plural="Individuals",
    )
    return ProgramFactory(
        name="HH Update Program",
        status=Program.ACTIVE,
        business_area=business_area,
        beneficiary_group=beneficiary_group,
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )


@pytest.fixture
def household_for_update(business_area: BusinessArea, household_update_program: Program) -> Household:
    return HouseholdFactory(business_area=business_area, program=household_update_program)


# --- Needs Adjudication Management -------------------------------------------------
#
# The NA Tickets Management screen compares one golden record ("Person 1") against a
# possible duplicate ("Person 2") and lets the operator withdraw one of them. Any HEAD
# or PRIMARY role the withdrawn individual holds in a surviving household has to be
# handed over first (frontend `getRequiredReassignments`, backend
# `reassign_roles_on_marking_as_duplicate_individual_service`).
#
# In every scenario below Person 1 is deliberately role-free, so only Person 2 drives
# the reassignment section and the tests can always click "Withdraw" on Person 2.


class NaScenario(NamedTuple):
    """One Needs Adjudication ticket plus the objects its test asserts on."""

    ticket_details: TicketNeedsAdjudicationDetails
    person1: Individual
    person2: Individual
    household: Household  # Person 2's household
    replacement: Individual  # who Person 2's role is meant to be handed over to

    @property
    def ticket(self) -> GrievanceTicket:
        return self.ticket_details.ticket


def _household(program: Program, village: str) -> Household:
    """Household with a single auto-generated member, which is also its head.

    ``create_role=False`` stops the factory from silently granting PRIMARY to that head
    — every scenario assigns collector roles explicitly, and a stray PRIMARY would add
    an unintended reassignment row.
    """
    return HouseholdFactory(
        program=program,
        business_area=program.business_area,
        village=village,
        create_role=False,
    )


def _member(
    household: Household,
    full_name: str,
    given_name: str,
    family_name: str,
    sex: str,
    birth_date: date,
) -> Individual:
    return IndividualFactory(
        household=household,
        program=household.program,
        business_area=household.business_area,
        registration_data_import=household.registration_data_import,
        full_name=full_name,
        given_name=given_name,
        family_name=family_name,
        sex=sex,
        birth_date=birth_date,
    )


def _rename(
    individual: Individual,
    full_name: str,
    given_name: str,
    family_name: str,
    sex: str,
    birth_date: date,
) -> Individual:
    """Give the member ``HouseholdFactory`` generates on its own a recognisable identity.

    Reusing it rather than adding another individual keeps ``active_individuals_count``
    equal to the number of people the scenario actually describes — that count is what
    decides whether a reassignment is required at all.
    """
    individual.full_name = full_name
    individual.given_name = given_name
    individual.family_name = family_name
    individual.sex = sex
    individual.birth_date = birth_date
    individual.save()
    return individual


def _golden_record(program: Program) -> Individual:
    """Person 1: a plain member of a household headed by somebody else, so role-free."""
    household = _household(program, village="Kandahar")
    _rename(
        household.head_of_household,
        full_name="Nadia Rahimi",
        given_name="Nadia",
        family_name="Rahimi",
        sex="FEMALE",
        birth_date=date(1991, 4, 2),
    )
    return _member(
        household,
        full_name="Zahra Karimi",
        given_name="Zahra",
        family_name="Karimi",
        sex="FEMALE",
        birth_date=date(1984, 7, 21),
    )


def _na_ticket(
    program: Program,
    golden: Individual,
    duplicate: Individual,
    score: float = 8.5,
) -> TicketNeedsAdjudicationDetails:
    """Wire two individuals into a Needs Adjudication ticket the management screen can render.

    ``possible_duplicate`` (the legacy FK) is set as well as the M2M because the
    comparison panel resolves Person 2 from ``possibleDuplicates`` first and falls back
    to ``possibleDuplicate``; ``extra_data`` is what makes the "Similarity score" row
    render a number. ``unicef_id`` is assigned by a DB trigger, so it is never passed in.
    """
    grievance = GrievanceTicketFactory(
        category=GrievanceTicket.CATEGORY_NEEDS_ADJUDICATION,
        issue_type=GrievanceTicket.ISSUE_TYPE_UNIQUE_IDENTIFIERS_SIMILARITY,
        status=GrievanceTicket.STATUS_NEW,
        business_area=program.business_area,
        consent=True,
        household_unicef_id=golden.household.unicef_id,
    )
    grievance.programs.set([program])
    ticket_details = TicketNeedsAdjudicationDetailsFactory(
        ticket=grievance,
        golden_records_individual=golden,
        is_multiple_duplicates_version=True,
        possible_duplicate=duplicate,
        selected_individual=None,
        role_reassign_data={},
        extra_data={
            "golden_records": [_dedup_hit(duplicate, score)],
            "possible_duplicate": [_dedup_hit(golden, score)],
        },
        score_min=score,
        score_max=score,
    )
    ticket_details.possible_duplicates.set([duplicate])
    return ticket_details


def _dedup_hit(individual: Individual, score: float) -> dict:
    return {
        "dob": individual.birth_date.isoformat(),
        "score": score,
        "hit_id": str(individual.pk),
        "location": individual.household.village,
        "full_name": individual.full_name,
        "proximity_to_score": 3.0,
        "duplicate": True,
        "distinct": False,
    }


@pytest.fixture
def na_program(business_area: BusinessArea) -> Program:
    beneficiary_group = BeneficiaryGroupFactory(
        name="NA Household Group",
        group_label="Household",
        group_label_plural="Households",
        member_label="Individual",
        member_label_plural="Individuals",
    )
    return ProgramFactory(
        name="NA Program",
        status=Program.ACTIVE,
        business_area=business_area,
        beneficiary_group=beneficiary_group,
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )


@pytest.fixture
def na_ticket_plain(na_program: Program) -> NaScenario:
    """Neither individual holds a blocking role, so withdrawing needs no reassignment.

    The two differ in every always-visible comparison field plus the address, so the
    panel's "differs" rows are exercised too.
    """
    golden = _golden_record(na_program)
    household = _household(na_program, village="Herat")
    head = _rename(
        household.head_of_household,
        full_name="Bilal Sarwar",
        given_name="Bilal",
        family_name="Sarwar",
        sex="MALE",
        birth_date=date(1986, 9, 17),
    )
    duplicate = _member(
        household,
        full_name="Farid Ahmadzai",
        given_name="Farid",
        family_name="Ahmadzai",
        sex="MALE",
        birth_date=date(1980, 3, 4),
    )
    return NaScenario(_na_ticket(na_program, golden, duplicate), golden, duplicate, household, head)


@pytest.fixture
def na_ticket_head(na_program: Program) -> NaScenario:
    """Person 2 heads a household that keeps another active member — HEAD must be handed over.

    The replacement has to come from the same household, so it is that other member.
    """
    golden = _golden_record(na_program)
    household = _household(na_program, village="Mazar")
    replacement = _rename(
        household.head_of_household,
        full_name="Nadia Sarwar",
        given_name="Nadia",
        family_name="Sarwar",
        sex="FEMALE",
        birth_date=date(1988, 2, 6),
    )
    duplicate = _member(
        household,
        full_name="Jamil Noorzai",
        given_name="Jamil",
        family_name="Noorzai",
        sex="MALE",
        birth_date=date(1977, 12, 9),
    )
    household.head_of_household = duplicate
    household.save()
    return NaScenario(_na_ticket(na_program, golden, duplicate), golden, duplicate, household, replacement)


@pytest.fixture
def na_ticket_primary(na_program: Program) -> NaScenario:
    """Person 2 is the primary collector of a surviving household — PRIMARY must be handed over.

    Person 2 is not the head, so HEAD is not expected among the required reassignments.
    """
    golden = _golden_record(na_program)
    household = _household(na_program, village="Kabul")
    _rename(
        household.head_of_household,
        full_name="Rashid Wardak",
        given_name="Rashid",
        family_name="Wardak",
        sex="MALE",
        birth_date=date(1975, 6, 30),
    )
    duplicate = _member(
        household,
        full_name="Idris Safi",
        given_name="Idris",
        family_name="Safi",
        sex="MALE",
        birth_date=date(1978, 4, 14),
    )
    IndividualRoleInHouseholdFactory(household=household, individual=duplicate, role=ROLE_PRIMARY)
    replacement = _member(
        household,
        full_name="Shirin Ayubi",
        given_name="Shirin",
        family_name="Ayubi",
        sex="FEMALE",
        birth_date=date(1993, 3, 8),
    )
    return NaScenario(_na_ticket(na_program, golden, duplicate), golden, duplicate, household, replacement)


@pytest.fixture
def na_ticket_alternate(na_program: Program) -> NaScenario:
    """Person 2 only holds ALTERNATE — never blocking, since head and PRIMARY sit elsewhere."""
    golden = _golden_record(na_program)
    household = _household(na_program, village="Jalalabad")
    head = _rename(
        household.head_of_household,
        full_name="Marwa Hakimi",
        given_name="Marwa",
        family_name="Hakimi",
        sex="FEMALE",
        birth_date=date(1992, 8, 23),
    )
    IndividualRoleInHouseholdFactory(household=household, individual=head, role=ROLE_PRIMARY)
    duplicate = _member(
        household,
        full_name="Yusuf Barakzai",
        given_name="Yusuf",
        family_name="Barakzai",
        sex="MALE",
        birth_date=date(1989, 2, 11),
    )
    IndividualRoleInHouseholdFactory(household=household, individual=duplicate, role=ROLE_ALTERNATE)
    return NaScenario(_na_ticket(na_program, golden, duplicate), golden, duplicate, household, head)


@pytest.fixture
def na_ticket_two_duplicates(na_program: Program) -> NaScenario:
    """Person 1 is compared against two candidates.

    The backend refuses to close a ticket while any of its active individuals is still
    unflagged, so both pairs have to be marked before this ticket can be executed. With
    no roles in play, the marks are the only thing that can hold Finalize back.
    """
    golden = _golden_record(na_program)
    household = _household(na_program, village="Ghazni")
    first_duplicate = _member(
        household,
        full_name="Sahar Wardak",
        given_name="Sahar",
        family_name="Wardak",
        sex="FEMALE",
        birth_date=date(1983, 1, 30),
    )
    second_duplicate = _member(
        household,
        full_name="Latifa Wardak",
        given_name="Latifa",
        family_name="Wardak",
        sex="FEMALE",
        birth_date=date(1990, 11, 12),
    )
    ticket_details = _na_ticket(na_program, golden, first_duplicate)
    ticket_details.possible_duplicates.set([first_duplicate, second_duplicate])
    return NaScenario(ticket_details, golden, first_duplicate, household, household.head_of_household)


@pytest.fixture
def na_ticket_in_other_program(business_area: BusinessArea) -> GrievanceTicket:
    """A Needs Adjudication ticket in a second programme of the same business area.

    The ticket list must not show it while another programme is selected — the
    business-area-wide endpoint returns tickets from every programme.
    """
    other_program = ProgramFactory(business_area=business_area, name="Second NA Program")
    golden = _household(other_program, village="Bamyan").head_of_household
    duplicate = _household(other_program, village="Bamyan").head_of_household
    return _na_ticket(other_program, golden, duplicate).ticket


@pytest.fixture
def individual_in_other_program(business_area: BusinessArea) -> Individual:
    other_program = ProgramFactory(
        name="Other NA Program",
        status=Program.ACTIVE,
        business_area=business_area,
        beneficiary_group=BeneficiaryGroupFactory(
            name="Other NA Household Group",
            group_label="Household",
            group_label_plural="Households",
            member_label="Individual",
            member_label_plural="Individuals",
        ),
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )
    household = _household(other_program, village="Jalalabad")
    return _rename(
        household.head_of_household,
        full_name="Nadia Sarwar",
        given_name="Nadia",
        family_name="Sarwar",
        sex="FEMALE",
        birth_date=date(1988, 2, 6),
    )


@pytest.fixture
def me(create_super_user: User) -> User:
    """The user the ``login`` fixture signs in as."""
    return create_super_user


# --- Ticket list and details -------------------------------------------------------


@pytest.fixture
def referral_program(business_area: BusinessArea) -> Program:
    """Uses the "Main Menu" group created by ``create_super_user``: Items Group / Item labels."""
    return ProgramFactory(
        name="Referral Program",
        status=Program.ACTIVE,
        business_area=business_area,
        beneficiary_group=BeneficiaryGroup.objects.get(name="Main Menu"),
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )


def _referral(program: Program, **kwargs: object) -> GrievanceTicket:
    """A referral ticket in ``program``; ``unicef_id`` comes from a DB trigger."""
    ticket = GrievanceTicketFactory(
        business_area=program.business_area,
        category=GrievanceTicket.CATEGORY_REFERRAL,
        issue_type=None,
        consent=True,
        **kwargs,
    )
    ticket.programs.set([program])
    ticket.refresh_from_db()
    return ticket


@pytest.fixture
def referral_ticket(referral_program: Program) -> GrievanceTicket:
    """A user-generated referral waiting for approval, linked to a household and its head."""
    household = HouseholdFactory(program=referral_program, business_area=referral_program.business_area)
    household.refresh_from_db()
    ticket = _referral(
        referral_program,
        status=GrievanceTicket.STATUS_FOR_APPROVAL,
        priority=PRIORITY_MEDIUM,
        urgency=URGENCY_URGENT,
        household_unicef_id=household.unicef_id,
        admin2=AreaFactory(p_code="AF0103"),
        area="Village 1",
        language="English | English",
        description="Test 4",
    )
    TicketReferralDetailsFactory(ticket=ticket, household=household, individual=household.head_of_household)
    return ticket


@pytest.fixture
def system_generated_ticket(referral_program: Program) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(
        business_area=referral_program.business_area,
        category=GrievanceTicket.CATEGORY_SYSTEM_FLAGGING,
        issue_type=None,
        status=GrievanceTicket.STATUS_FOR_APPROVAL,
        description="System flagging",
        consent=True,
    )
    ticket.programs.set([referral_program])
    ticket.refresh_from_db()
    return ticket


@pytest.fixture
def unassigned_referrals(referral_program: Program) -> list[GrievanceTicket]:
    return [_referral(referral_program, description=f"Referral {number}") for number in range(4)]


@pytest.fixture
def new_referral(referral_program: Program) -> GrievanceTicket:
    """A new, unassigned referral, so the details page offers assigning and status changes."""
    household = HouseholdFactory(program=referral_program, business_area=referral_program.business_area)
    ticket = _referral(referral_program, description="grievance_ticket_1")
    TicketReferralDetailsFactory(ticket=ticket, individual=household.head_of_household)
    return ticket


@pytest.fixture
def social_worker_referral(social_worker_program: Program) -> GrievanceTicket:
    """A referral about one person in a social worker programme; its Target ID is that person."""
    household = HouseholdFactory(program=social_worker_program, business_area=social_worker_program.business_area)
    household.refresh_from_db()
    ticket = _referral(
        social_worker_program,
        status=GrievanceTicket.STATUS_NEW,
        priority=PRIORITY_HIGH,
        urgency=URGENCY_VERY_URGENT,
        household_unicef_id=household.unicef_id,
    )
    TicketReferralDetailsFactory(ticket=ticket, individual=household.head_of_household)
    return ticket


# --- Feedback -------------------------------------------------------------------------

FEEDBACK_PROGRAM_NAME = "Feedback Programme"
DRAFT_FEEDBACK_PROGRAM_NAME = "Draft Feedback Programme"
FEEDBACK_HEAD_NAME = "Joshua Ronald Alvarez"


def _feedback_program(business_area: BusinessArea, name: str, status: str) -> Program:
    return ProgramFactory(
        name=name,
        status=status,
        business_area=business_area,
        data_collecting_type=DataCollectingType.objects.get(code="full"),
        beneficiary_group=BeneficiaryGroup.objects.get(name="Main Menu"),
    )


@pytest.fixture
def feedback_program(business_area: BusinessArea) -> Program:
    return _feedback_program(business_area, FEEDBACK_PROGRAM_NAME, Program.ACTIVE)


@pytest.fixture
def draft_feedback_program(business_area: BusinessArea) -> Program:
    return _feedback_program(business_area, DRAFT_FEEDBACK_PROGRAM_NAME, Program.DRAFT)


@pytest.fixture
def feedback_author() -> User:
    return UserFactory(first_name="Fiona", last_name="Feedback")


@pytest.fixture
def positive_feedback(business_area: BusinessArea, feedback_author: User) -> Feedback:
    """Feedback not linked to any programme or beneficiary."""
    return FeedbackFactory(
        business_area=business_area,
        issue_type=Feedback.POSITIVE_FEEDBACK,
        description="Positive feedback description",
        created_by=feedback_author,
    )


@pytest.fixture
def negative_feedback(business_area: BusinessArea, feedback_author: User) -> Feedback:
    """Feedback not linked to any programme, with every optional detail filled in."""
    return FeedbackFactory(
        business_area=business_area,
        issue_type=Feedback.NEGATIVE_FEEDBACK,
        description="Negative feedback description",
        comments="Negative feedback comment",
        area="Abkamari",
        language="Dari",
        admin2=Area.objects.get(p_code="AF0103"),
        created_by=feedback_author,
    )


@pytest.fixture
def programme_feedback(feedback_program: Program, feedback_author: User) -> Feedback:
    return FeedbackFactory(
        business_area=feedback_program.business_area,
        program=feedback_program,
        issue_type=Feedback.NEGATIVE_FEEDBACK,
        description="Programme feedback description",
        created_by=feedback_author,
    )


@pytest.fixture
def feedback_household(feedback_program: Program) -> Household:
    """A household of three in Kabul / Shakardara, with the counts the identity check asks about."""
    household = HouseholdFactory(
        program=feedback_program,
        business_area=feedback_program.business_area,
        village="Wroclaw",
        address="Karta-e-Mamorin",
        admin1=Area.objects.get(p_code="AF01"),
        admin2=Area.objects.get(p_code="AF0103"),
        male_children_count=1,
        female_children_count=2,
        head_of_household__full_name=FEEDBACK_HEAD_NAME,
        head_of_household__relationship="HEAD",
    )
    IndividualFactory.create_batch(
        2,
        household=household,
        program=feedback_program,
        business_area=feedback_program.business_area,
        registration_data_import=household.registration_data_import,
    )
    return household


# --- New tickets and their processing ---------------------------------------------

GRIEVANCE_PROGRAM_NAME = "Grievance Program"
DOCUMENT_EXAMPLE = str(Path(__file__).parents[2] / "helpers" / "document_example.png")
PAGE_TITLE = 'h5[data-cy="page-header-title"]'
NEXT = 'button[data-cy="button-submit"]'
DIALOG_SUBMIT = 'div[role="dialog"] button[data-cy="button-submit"]'
CONSENT = '[data-cy="input-consent"]'
DESCRIPTION = 'textarea[data-cy="input-description"]'
LOOK_UP_HOUSEHOLD = 'button[data-cy="look-up-household"]'


def household_row(household: Household) -> str:
    return f'tr[data-cy="household-table-row"]:contains("{household.unicef_id}")'


def member_row(individual: Individual) -> str:
    return f'tr[data-cy="individual-table-row"]:contains("{individual.unicef_id}")'


def look_up_button(title: str) -> str:
    return f'div[data-cy="look-up-button"]:contains("{title}")'


def start_new_ticket(browser: HopeTestBrowser) -> None:
    """Open the new ticket form from the Grievance Tickets list reached through the side menu."""
    browser.open_nav_section("Grievance")
    browser.click('a[data-cy="nav-Grievance Tickets"]')
    browser.assert_exact_text("Grievance Tickets", PAGE_TITLE)
    browser.click('a[data-cy="button-new-ticket"]')


def choose_ticket_type(browser: HopeTestBrowser, category: str, issue_type: str) -> None:
    browser.select_dropdown_option("category", category)
    browser.select_dropdown_option("issueType", issue_type)
    browser.assert_exact_text(category, 'div[data-cy="select-category"]')
    browser.assert_exact_text(issue_type, 'div[data-cy="select-issueType"]')
    browser.click(NEXT)
    browser.wait_for_element_visible(LOOK_UP_HOUSEHOLD)


def give_consent(browser: HopeTestBrowser) -> None:
    browser.click(NEXT)
    browser.check_checkbox(CONSENT)
    browser.click(NEXT)


def select_household(browser: HopeTestBrowser, household: Household) -> None:
    browser.click(household_row(household))


def select_household_and_member(browser: HopeTestBrowser, household: Household) -> None:
    browser.click(household_row(household))
    browser.click('button[data-cy="look-up-individual"]')
    browser.click(member_row(household.head_of_household))


@pytest.fixture
def grievance_program(business_area: BusinessArea) -> Program:
    """Uses the "Main Menu" group created by ``create_super_user``, like the old suite."""
    return ProgramFactory(
        name=GRIEVANCE_PROGRAM_NAME,
        status=Program.ACTIVE,
        business_area=business_area,
        beneficiary_group=BeneficiaryGroup.objects.get(name="Main Menu"),
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )


@pytest.fixture
def ticket_household(grievance_program: Program) -> Household:
    """A household of three: the head and two members, with the data the identity check shows."""
    household = HouseholdFactory(
        program=grievance_program,
        business_area=grievance_program.business_area,
        size=3,
        village="Wroclaw",
        address="Karta-e-Mamorin",
        country_origin=Country.objects.get(name="Afghanistan"),
        head_of_household__full_name="Jan Kowalski",
        head_of_household__birth_date=date(1985, 3, 14),
        head_of_household__relationship="HEAD",
        head_of_household__sex="MALE",
    )
    IndividualFactory.create_batch(
        2,
        household=household,
        program=grievance_program,
        business_area=grievance_program.business_area,
        registration_data_import=household.registration_data_import,
    )
    household.refresh_from_db()
    return household


@pytest.fixture
def household_without_roles(grievance_program: Program) -> Household:
    """Nobody in this household holds a role, so the Group Data Update form has no role rows."""
    return HouseholdFactory(
        program=grievance_program,
        business_area=grievance_program.business_area,
        create_role=False,
    )


@pytest.fixture
def ticket_payment(ticket_household: Household) -> Payment:
    program = ticket_household.program
    payment = PaymentFactory(
        parent=PaymentPlanFactory(program_cycle=program.cycles.first(), business_area=program.business_area),
        household=ticket_household,
        collector=ticket_household.head_of_household,
    )
    payment.refresh_from_db()
    return payment


@pytest.fixture
def linkable_referral(grievance_program: Program) -> GrievanceTicket:
    """The only other ticket in the business area, so the linked ticket look-up lists just this one."""
    return _referral(grievance_program, description="Ticket to link")


@pytest.fixture
def social_worker_household(social_worker_program: Program) -> Household:
    return HouseholdFactory(program=social_worker_program, business_area=social_worker_program.business_area)


@pytest.fixture
def na_ticket_on_details(grievance_program: Program, me: User) -> TicketNeedsAdjudicationDetails:
    """A Needs Adjudication ticket for approval, decided on the ticket details page.

    The golden record heads its household and is its primary collector, so both roles
    are handed over to the second possible duplicate in ``role_reassign_data``. The golden
    record starts marked as distinct.
    """
    household = HouseholdFactory(
        program=grievance_program,
        business_area=grievance_program.business_area,
        create_role=False,
    )
    golden = household.head_of_household
    first, second = IndividualFactory.create_batch(
        2,
        household=household,
        program=grievance_program,
        business_area=grievance_program.business_area,
        registration_data_import=household.registration_data_import,
    )
    role = IndividualRoleInHouseholdFactory(household=household, individual=golden, role=ROLE_PRIMARY)
    household.refresh_from_db()
    ticket = GrievanceTicketFactory(
        business_area=grievance_program.business_area,
        category=GrievanceTicket.CATEGORY_NEEDS_ADJUDICATION,
        issue_type=GrievanceTicket.ISSUE_TYPE_BIOGRAPHICAL_DATA_SIMILARITY,
        status=GrievanceTicket.STATUS_FOR_APPROVAL,
        assigned_to=me,
        consent=True,
        household_unicef_id=household.unicef_id,
    )
    ticket.programs.set([grievance_program])
    ticket.refresh_from_db()
    reassignment = {"household": str(household.id), "individual": str(golden.id), "new_individual": str(second.id)}
    details = TicketNeedsAdjudicationDetailsFactory(
        ticket=ticket,
        golden_records_individual=golden,
        is_multiple_duplicates_version=True,
        role_reassign_data={
            "HEAD": {"role": "HEAD", **reassignment},
            str(role.id): {"role": ROLE_PRIMARY, **reassignment},
        },
    )
    details.possible_duplicates.set([first, second])
    details.selected_distinct.set([golden])
    return details

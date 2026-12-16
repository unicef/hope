"""Tests for grievance ticket global list - office search functionality."""

from typing import Any, Callable

from django.db import connection
from django.test.utils import CaptureQueriesContext
import pytest
from rest_framework import status
from rest_framework.reverse import reverse

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HouseholdFactory,
    IndividualFactory,
    PartnerFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
    UserFactory,
)
from extras.test_utils.factories.grievance import (
    GrievanceTicketFactory,
    TicketAddIndividualDetailsFactory,
    TicketComplaintDetailsFactory,
    TicketDeleteHouseholdDetailsFactory,
    TicketDeleteIndividualDetailsFactory,
    TicketHouseholdDataUpdateDetailsFactory,
    TicketIndividualDataUpdateDetailsFactory,
    TicketNeedsAdjudicationDetailsFactory,
    TicketNegativeFeedbackDetailsFactory,
    TicketPaymentVerificationDetailsFactory,
    TicketPositiveFeedbackDetailsFactory,
    TicketReferralDetailsFactory,
    TicketSensitiveDetailsFactory,
    TicketSystemFlaggingDetailsFactory,
)
from extras.test_utils.factories.household import PendingIndividualFactory
from extras.test_utils.factories.payment import (
    PaymentFactory,
    PaymentListFactory,
    PaymentVerificationFactory,
    PaymentVerificationPlanFactory,
    PaymentVerificationSummaryFactory,
)
from extras.test_utils.factories.sanction_list import (
    SanctionListIndividualFactory,
)
from hope.apps.account.permissions import Permissions
from hope.apps.grievance.models import (
    GrievanceTicket,
    TicketNeedsAdjudicationDetails,
    TicketPaymentVerificationDetails,
)
from hope.models import BusinessArea, Household, Individual, Partner, Payment, Program, User

pytestmark = pytest.mark.django_db


@pytest.fixture
def afghanistan() -> BusinessArea:
    return BusinessAreaFactory(name="Afghanistan", slug="afghanistan", code="AFG")


@pytest.fixture
def partner() -> Partner:
    return PartnerFactory(name="TestPartner")


@pytest.fixture
def user(partner: Partner) -> User:
    return UserFactory(partner=partner)


@pytest.fixture
def program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(
        business_area=afghanistan,
        status=Program.ACTIVE,
    )


@pytest.fixture
def households_and_individuals(
    afghanistan: BusinessArea,
    program: Program,
) -> dict:
    rdi = RegistrationDataImportFactory(business_area=afghanistan)

    individual1_1 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=None,
    )
    household1 = HouseholdFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        head_of_household=individual1_1,
    )
    individual1_1.household = household1
    individual1_1.save()
    individual1_2 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=household1,
    )

    individual2_1 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=None,
    )
    household2 = HouseholdFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        head_of_household=individual2_1,
    )
    individual2_1.household = household2
    individual2_1.save()
    individual2_2 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=household2,
    )

    individual3_1 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=None,
    )
    household3 = HouseholdFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        head_of_household=individual3_1,
    )
    individual3_1.household = household3
    individual3_1.save()
    individual3_2 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=household3,
    )

    individual4_1 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=None,
    )
    household4 = HouseholdFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        head_of_household=individual4_1,
    )
    individual4_1.household = household4
    individual4_1.save()

    individual5_1 = IndividualFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        household=None,
    )
    household5 = HouseholdFactory(
        business_area=afghanistan,
        program=program,
        registration_data_import=rdi,
        head_of_household=individual5_1,
    )
    individual5_1.household = household5
    individual5_1.save()

    return {
        "household1": household1,
        "individuals1": [individual1_1, individual1_2],
        "household2": household2,
        "individuals2": [individual2_1, individual2_2],
        "household3": household3,
        "individuals3": [individual3_1, individual3_2],
        "household4": household4,
        "individuals4": [individual4_1],
        "household5": household5,
        "individuals5": [individual5_1],
    }


@pytest.fixture
def tickets(
    afghanistan: BusinessArea,
    program: Program,
    households_and_individuals: dict,
) -> dict:
    data = households_and_individuals

    program_cycle = program.cycles.first()
    payment_list = PaymentListFactory(
        business_area=afghanistan,
        program_cycle=program_cycle,
    )
    payment = PaymentFactory(
        parent=payment_list,
        household=data["household1"],
        head_of_household=data["individuals1"][0],
        program=program,
        collector=data["individuals1"][0],
    )

    complaint_ticket1 = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_GRIEVANCE_COMPLAINT,
        issue_type=GrievanceTicket.ISSUE_TYPE_PAYMENT_COMPLAINT,
    )
    TicketComplaintDetailsFactory(
        ticket=complaint_ticket1,
        household=data["household1"],
        individual=data["individuals1"][0],
        payment=None,
    )
    complaint_ticket1.programs.add(program)

    sensitive_ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_SENSITIVE_GRIEVANCE,
        issue_type=GrievanceTicket.ISSUE_TYPE_DATA_BREACH,
    )
    TicketSensitiveDetailsFactory(
        ticket=sensitive_ticket,
        household=data["household2"],
        individual=data["individuals2"][0],
        payment=None,
    )
    sensitive_ticket.programs.add(program)

    complaint_ticket2 = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_GRIEVANCE_COMPLAINT,
        issue_type=GrievanceTicket.ISSUE_TYPE_PAYMENT_COMPLAINT,
    )
    TicketComplaintDetailsFactory(
        ticket=complaint_ticket2,
        household=data["household3"],
        individual=data["individuals3"][0],
        payment=payment,
    )
    complaint_ticket2.programs.add(program)

    needs_adjudication_ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_NEEDS_ADJUDICATION,
        issue_type=GrievanceTicket.ISSUE_TYPE_BIOGRAPHICAL_DATA_SIMILARITY,
    )
    ticket_details = TicketNeedsAdjudicationDetailsFactory(
        ticket=needs_adjudication_ticket,
        golden_records_individual=data["individuals1"][0],
    )
    ticket_details.possible_duplicates.add(data["individuals2"][1])
    needs_adjudication_ticket.programs.add(program)

    delete_individual_ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_DATA_CHANGE_DELETE_INDIVIDUAL,
    )
    TicketDeleteIndividualDetailsFactory(
        ticket=delete_individual_ticket,
        individual=data["individuals3"][1],
    )
    delete_individual_ticket.programs.add(program)

    delete_household_ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_DATA_CHANGE,
        issue_type=GrievanceTicket.ISSUE_TYPE_DATA_CHANGE_DELETE_HOUSEHOLD,
    )
    TicketDeleteHouseholdDetailsFactory(
        ticket=delete_household_ticket,
        household=data["household4"],
    )
    delete_household_ticket.programs.add(program)

    sanction_list_individual = SanctionListIndividualFactory()
    system_flagging_ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_SYSTEM_FLAGGING,
        issue_type=None,
    )
    TicketSystemFlaggingDetailsFactory(
        ticket=system_flagging_ticket,
        golden_records_individual=data["individuals1"][1],
        sanction_list_individual=sanction_list_individual,
    )
    system_flagging_ticket.programs.add(program)

    payment_list2 = PaymentListFactory(
        business_area=afghanistan,
        program_cycle=program_cycle,
    )
    payment2 = PaymentFactory(
        parent=payment_list2,
        household=data["household5"],
        head_of_household=data["individuals5"][0],
        program=program,
        collector=data["individuals5"][0],
    )
    PaymentVerificationSummaryFactory(payment_list=payment_list2)
    payment_verification_plan = PaymentVerificationPlanFactory(
        payment_list=payment_list2,
    )
    payment_verification = PaymentVerificationFactory(
        payment=payment2,
        payment_verification_plan=payment_verification_plan,
    )
    payment_verification_ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_PAYMENT_VERIFICATION,
        issue_type=None,
    )
    TicketPaymentVerificationDetailsFactory(
        ticket=payment_verification_ticket,
        payment_verification=payment_verification,
    )
    payment_verification_ticket.programs.add(program)

    return {
        "complaint_ticket1": complaint_ticket1,
        "sensitive_ticket": sensitive_ticket,
        "complaint_ticket2": complaint_ticket2,
        "needs_adjudication_ticket": needs_adjudication_ticket,
        "delete_individual_ticket": delete_individual_ticket,
        "delete_household_ticket": delete_household_ticket,
        "system_flagging_ticket": system_flagging_ticket,
        "payment_verification_ticket": payment_verification_ticket,
        "payment": payment,
    }


def test_search_by_grievance_ticket_unicef_id(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    complaint_ticket1 = tickets["complaint_ticket1"]
    complaint_ticket1.refresh_from_db()
    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": complaint_ticket1.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(complaint_ticket1.id)


def test_search_by_household_unicef_id_complaint_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    household1 = households_and_individuals["household1"]
    complaint_ticket1 = tickets["complaint_ticket1"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household1.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK

    result_ids = [result["id"] for result in response.data["results"]]
    assert str(complaint_ticket1.id) in result_ids


def test_search_by_household_unicef_id_sensitive_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_SENSITIVE],
        afghanistan,
        program=program,
    )

    household2 = households_and_individuals["household2"]
    sensitive_ticket = tickets["sensitive_ticket"]
    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household2.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(sensitive_ticket.id)


def test_search_by_individual_unicef_id_sensitive_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals2 = households_and_individuals["individuals2"]
    sensitive_ticket = tickets["sensitive_ticket"]
    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": individuals2[0].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(sensitive_ticket.id)


def test_search_by_delete_individual_ticket_details(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals3 = households_and_individuals["individuals3"]
    delete_individual_ticket = tickets["delete_individual_ticket"]
    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": individuals3[1].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(delete_individual_ticket.id)


def test_search_by_delete_individual_household(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    household3 = households_and_individuals["household3"]
    delete_individual_ticket = tickets["delete_individual_ticket"]

    client = api_client(user)
    # Search by household of the individual being deleted
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household3.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(delete_individual_ticket.id) in result_ids


def test_search_by_payment_verification_household(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    household5 = households_and_individuals["household5"]
    payment_verification_ticket = tickets["payment_verification_ticket"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household5.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(payment_verification_ticket.id)


def test_search_by_payment_verification_individual(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals5 = households_and_individuals["individuals5"]
    payment_verification_ticket = tickets["payment_verification_ticket"]
    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": individuals5[0].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(payment_verification_ticket.id)


def test_search_by_household_unicef_id_multiple_tickets(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    household1 = households_and_individuals["household1"]
    complaint_ticket1 = tickets["complaint_ticket1"]
    needs_adjudication_ticket = tickets["needs_adjudication_ticket"]
    system_flagging_ticket = tickets["system_flagging_ticket"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household1.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 3
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(complaint_ticket1.id) in result_ids
    assert str(needs_adjudication_ticket.id) in result_ids
    assert str(system_flagging_ticket.id) in result_ids


def test_search_by_individual_unicef_id_multiple_tickets(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals1 = households_and_individuals["individuals1"]
    complaint_ticket1 = tickets["complaint_ticket1"]
    needs_adjudication_ticket = tickets["needs_adjudication_ticket"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": individuals1[0].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(needs_adjudication_ticket.id) in result_ids
    assert str(complaint_ticket1.id) in result_ids


def test_search_by_possible_duplicates_individual(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals2 = households_and_individuals["individuals2"]
    needs_adjudication_ticket = tickets["needs_adjudication_ticket"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": individuals2[1].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(needs_adjudication_ticket.id)


def test_search_by_needs_adjudication_household(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    household1 = households_and_individuals["household1"]
    needs_adjudication_ticket = tickets["needs_adjudication_ticket"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household1.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(needs_adjudication_ticket.id) in result_ids


def test_search_by_payment_unicef_id(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    complaint_ticket2 = tickets["complaint_ticket2"]
    payment = tickets["payment"]
    complaint_ticket2.refresh_from_db()

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": payment.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(complaint_ticket2.id)


def test_search_by_system_flagging_individual(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals1 = households_and_individuals["individuals1"]
    system_flagging_ticket = tickets["system_flagging_ticket"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": individuals1[1].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(system_flagging_ticket.id)


def test_search_by_system_flagging_household(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    household1 = households_and_individuals["household1"]
    system_flagging_ticket = tickets["system_flagging_ticket"]
    complaint_ticket1 = tickets["complaint_ticket1"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household1.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(system_flagging_ticket.id) in result_ids
    assert str(complaint_ticket1.id) in result_ids


def test_search_by_delete_household_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    household4 = households_and_individuals["household4"]
    delete_household_ticket = tickets["delete_household_ticket"]

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": household4.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(delete_household_ticket.id)


def test_search_by_phone_number(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals1 = households_and_individuals["individuals1"]
    complaint_ticket1 = tickets["complaint_ticket1"]
    needs_adjudication_ticket = tickets["needs_adjudication_ticket"]

    # Update individual with phone number
    individuals1[0].phone_no = "+1234567890"
    individuals1[0].save()

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": "+1234567890"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(complaint_ticket1.id) in result_ids
    assert str(needs_adjudication_ticket.id) in result_ids


def test_search_by_phone_number_alternative(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals2 = households_and_individuals["individuals2"]
    sensitive_ticket = tickets["sensitive_ticket"]

    # Update individual with alternative phone number
    individuals2[0].phone_no_alternative = "+9876543210"
    individuals2[0].save()

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": "+9876543210"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(sensitive_ticket.id)


def test_search_by_individual_name(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals3 = households_and_individuals["individuals3"]
    complaint_ticket2 = tickets["complaint_ticket2"]

    # Update individual with specific name
    individuals3[0].full_name = "UniqueGrievanceName"
    individuals3[0].save()

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": "UniqueGrievanceName"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(complaint_ticket2.id)


def test_search_by_individual_latin_name(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        program=program,
    )

    individuals3 = households_and_individuals["individuals3"]
    complaint_ticket2 = tickets["complaint_ticket2"]

    individuals3[0].full_name = "Анна Ковальська"
    individuals3[0].full_name_latin = "Anna Kovalska"
    individuals3[0].save()

    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": "Anna Kovalska"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(complaint_ticket2.id)


def test_search_with_active_programs_filter(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    program: Program,
    tickets: dict,
    households_and_individuals: dict,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE],
        afghanistan,
        whole_business_area_access=True,
    )

    individuals1 = households_and_individuals["individuals1"]
    complaint_ticket1 = tickets["complaint_ticket1"]
    needs_adjudication_ticket = tickets["needs_adjudication_ticket"]

    finished_program = ProgramFactory(business_area=afghanistan, status=Program.FINISHED)
    rdi = RegistrationDataImportFactory(business_area=afghanistan)

    finished_individual = IndividualFactory(
        business_area=afghanistan,
        program=finished_program,
        registration_data_import=rdi,
        household=None,
    )
    finished_household = HouseholdFactory(
        program=finished_program,
        business_area=afghanistan,
        registration_data_import=rdi,
        head_of_household=finished_individual,
    )
    finished_individual.household = finished_household
    finished_individual.save()

    finished_ticket = GrievanceTicketFactory(
        business_area=afghanistan,
        category=GrievanceTicket.CATEGORY_GRIEVANCE_COMPLAINT,
        issue_type=GrievanceTicket.ISSUE_TYPE_PAYMENT_COMPLAINT,
    )
    finished_ticket.programs.add(finished_program)
    TicketComplaintDetailsFactory(
        ticket=finished_ticket,
        household=finished_household,
        individual=finished_individual,
        payment=None,
    )

    # Set same phone number for both active and finished program individuals
    individuals1[0].phone_no = "+5557778888"
    individuals1[0].save()

    finished_individual.phone_no = "+5557778888"
    finished_individual.save()

    # First, search WITHOUT active_programs filter - should return 3 grievances (2 active, 1 finished)
    client = api_client(user)
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": "+5557778888", "active_programs_only": "false"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 3
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(complaint_ticket1.id) in result_ids
    assert str(needs_adjudication_ticket.id) in result_ids
    assert str(finished_ticket.id) in result_ids

    # Now search WITH active_programs_only filter - should only return active program grievances
    response = client.get(
        reverse(
            "api:grievance:grievance-tickets-global-list",
            kwargs={"business_area_slug": afghanistan.slug},
        ),
        {"office_search": "+5557778888", "active_programs_only": "true"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(complaint_ticket1.id) in result_ids
    assert str(needs_adjudication_ticket.id) in result_ids


ID_SEARCH_LIST_PERMISSIONS = [
    Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE,
    Permissions.GRIEVANCES_VIEW_LIST_SENSITIVE,
]


@pytest.fixture
def list_url(afghanistan: BusinessArea) -> str:
    return reverse("api:grievance:grievance-tickets-global-list", kwargs={"business_area_slug": afghanistan.slug})


@pytest.fixture
def count_url(afghanistan: BusinessArea) -> str:
    return reverse("api:grievance:grievance-tickets-global-count", kwargs={"business_area_slug": afghanistan.slug})


@pytest.fixture
def id_search_program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan, status=Program.ACTIVE)


@pytest.fixture
def searched_individual(afghanistan: BusinessArea, id_search_program: Program) -> Individual:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    return IndividualFactory(household=household, unicef_id="IND-99-0000.0001")


@pytest.fixture
def other_individual(afghanistan: BusinessArea, id_search_program: Program) -> Individual:
    return HouseholdFactory(program=id_search_program, business_area=afghanistan).head_of_household


@pytest.fixture
def complaint_ticket_of_searched_individual(
    afghanistan: BusinessArea, id_search_program: Program, searched_individual: Individual
) -> GrievanceTicket:
    ticket = TicketComplaintDetailsFactory(individual=searched_individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def complaint_ticket_of_other_individual(
    afghanistan: BusinessArea, id_search_program: Program, other_individual: Individual
) -> GrievanceTicket:
    ticket = TicketComplaintDetailsFactory(individual=other_individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def payment_verification_details_of_searched_individual(
    afghanistan: BusinessArea, id_search_program: Program, searched_individual: Individual
) -> TicketPaymentVerificationDetails:
    payment_list = PaymentListFactory(business_area=afghanistan, program_cycle=id_search_program.cycles.first())
    PaymentVerificationSummaryFactory(payment_list=payment_list)
    payment = PaymentFactory(
        parent=payment_list,
        household=searched_individual.household,
        head_of_household=searched_individual,
        collector=searched_individual,
        program=id_search_program,
    )
    verification = PaymentVerificationFactory(
        payment=payment, payment_verification_plan=PaymentVerificationPlanFactory(payment_list=payment_list)
    )
    return TicketPaymentVerificationDetailsFactory(payment_verification=verification, ticket__business_area=afghanistan)


@pytest.fixture
def ticket_linking_searched_individual(
    request: Any,
    afghanistan: BusinessArea,
    id_search_program: Program,
    searched_individual: Individual,
    other_individual: Individual,
) -> GrievanceTicket:
    """A ticket linked to the searched individual by the one path request.param names."""
    on_ticket = {"ticket__business_area": afghanistan}

    def adjudication_listing_searched_individual_in(field: str) -> TicketNeedsAdjudicationDetails:
        details = TicketNeedsAdjudicationDetailsFactory(golden_records_individual=other_individual, **on_ticket)
        getattr(details, field).add(searched_individual)
        return details

    details_by_path = {
        "complaint_ticket_details__individual": lambda: TicketComplaintDetailsFactory(
            individual=searched_individual, **on_ticket
        ),
        "sensitive_ticket_details__individual": lambda: TicketSensitiveDetailsFactory(
            individual=searched_individual, **on_ticket
        ),
        "positive_feedback_ticket_details__individual": lambda: TicketPositiveFeedbackDetailsFactory(
            individual=searched_individual, **on_ticket
        ),
        "negative_feedback_ticket_details__individual": lambda: TicketNegativeFeedbackDetailsFactory(
            individual=searched_individual, **on_ticket
        ),
        "referral_ticket_details__individual": lambda: TicketReferralDetailsFactory(
            individual=searched_individual, **on_ticket
        ),
        "individual_data_update_ticket_details__individual": lambda: TicketIndividualDataUpdateDetailsFactory(
            individual=searched_individual, **on_ticket
        ),
        "system_flagging_ticket_details__golden_records_individual": lambda: TicketSystemFlaggingDetailsFactory(
            golden_records_individual=searched_individual, **on_ticket
        ),
        "needs_adjudication_ticket_details__golden_records_individual": lambda: TicketNeedsAdjudicationDetailsFactory(
            golden_records_individual=searched_individual, **on_ticket
        ),
        "delete_individual_ticket_details__individual": lambda: TicketDeleteIndividualDetailsFactory(
            individual=searched_individual, **on_ticket
        ),
        "payment_verification_ticket_details__payment_verification__payment__head_of_household": lambda: (
            request.getfixturevalue("payment_verification_details_of_searched_individual")
        ),
        "needs_adjudication_ticket_details__possible_duplicates": lambda: adjudication_listing_searched_individual_in(
            "possible_duplicates"
        ),
        "needs_adjudication_ticket_details__selected_individuals": lambda: adjudication_listing_searched_individual_in(
            "selected_individuals"
        ),
        "needs_adjudication_ticket_details__selected_distinct": lambda: adjudication_listing_searched_individual_in(
            "selected_distinct"
        ),
    }
    ticket = details_by_path[request.param]().ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def ticket_linking_searched_individual_three_ways(
    afghanistan: BusinessArea, id_search_program: Program, searched_individual: Individual
) -> GrievanceTicket:
    # one ticket linked to the searched individual three ways: it must come back once
    details = TicketNeedsAdjudicationDetailsFactory(
        golden_records_individual=searched_individual, ticket__business_area=afghanistan
    )
    details.possible_duplicates.add(searched_individual)
    details.selected_individuals.add(searched_individual)
    details.ticket.programs.add(id_search_program)
    return details.ticket


@pytest.fixture
def ticket_of_individual_with_searched_id_in_text_field(
    request: Any, afghanistan: BusinessArea, id_search_program: Program, searched_individual: Individual
) -> GrievanceTicket:
    # IND- narrows the search to unicef_id, so a name or phone containing the ID must not match
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    individual = IndividualFactory(household=household, **{request.param: f"x {searched_individual.unicef_id} x"})
    ticket = TicketComplaintDetailsFactory(individual=individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def ticket_of_individual_named_like_searched_id(
    afghanistan: BusinessArea, id_search_program: Program
) -> GrievanceTicket:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    individual = IndividualFactory(household=household, full_name="x IND-99-0000.0001 x")
    ticket = TicketComplaintDetailsFactory(individual=individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def ticket_of_individual_named_like_id_prefix(afghanistan: BusinessArea, id_search_program: Program) -> GrievanceTicket:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    individual = IndividualFactory(household=household, full_name="Jan IND-Kowalski")
    ticket = TicketComplaintDetailsFactory(individual=individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def ticket_of_individual_named_like_payment_list_id(
    afghanistan: BusinessArea, id_search_program: Program
) -> GrievanceTicket:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    individual = IndividualFactory(household=household, full_name="x PP-0000-00-00000001 x")
    ticket = TicketComplaintDetailsFactory(individual=individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def ticket_of_searched_individual_copy_in_finished_program(
    afghanistan: BusinessArea, searched_individual: Individual
) -> GrievanceTicket:
    program = ProgramFactory(business_area=afghanistan, status=Program.FINISHED)
    household = HouseholdFactory(program=program, business_area=afghanistan)
    copy = IndividualFactory(household=household, unicef_id=searched_individual.unicef_id)
    ticket = TicketComplaintDetailsFactory(individual=copy, ticket__business_area=afghanistan).ticket
    ticket.programs.add(program)
    return ticket


@pytest.fixture
def ticket_of_removed_individual(afghanistan: BusinessArea, id_search_program: Program) -> GrievanceTicket:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    individual = IndividualFactory(household=household, unicef_id="IND-99-0000.0002", is_removed=True)
    ticket = TicketComplaintDetailsFactory(individual=individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def ticket_of_pending_individual(afghanistan: BusinessArea, id_search_program: Program) -> GrievanceTicket:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    individual = PendingIndividualFactory(household=household, unicef_id="IND-99-0000.0003")
    ticket = TicketComplaintDetailsFactory(individual=individual, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def payment_verification_ticket_with_removed_payment(
    afghanistan: BusinessArea, id_search_program: Program
) -> GrievanceTicket:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    head = IndividualFactory(household=household, unicef_id="IND-99-0000.0004")
    payment_list = PaymentListFactory(business_area=afghanistan, program_cycle=id_search_program.cycles.first())
    PaymentVerificationSummaryFactory(payment_list=payment_list)
    payment = PaymentFactory(
        parent=payment_list,
        household=household,
        head_of_household=head,
        collector=head,
        program=id_search_program,
        is_removed=True,
    )
    verification = PaymentVerificationFactory(
        payment=payment, payment_verification_plan=PaymentVerificationPlanFactory(payment_list=payment_list)
    )
    ticket = TicketPaymentVerificationDetailsFactory(
        payment_verification=verification, ticket__business_area=afghanistan
    ).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([], status.HTTP_403_FORBIDDEN),
        ([Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE], status.HTTP_200_OK),
    ],
)
def test_search_grievance_by_individual_unicef_id_permissions(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    searched_individual: Individual,
    complaint_ticket_of_searched_individual: GrievanceTicket,
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, permissions, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": searched_individual.unicef_id})

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    "ticket_linking_searched_individual",
    [
        "complaint_ticket_details__individual",
        "sensitive_ticket_details__individual",
        "positive_feedback_ticket_details__individual",
        "negative_feedback_ticket_details__individual",
        "referral_ticket_details__individual",
        "individual_data_update_ticket_details__individual",
        "system_flagging_ticket_details__golden_records_individual",
        "needs_adjudication_ticket_details__golden_records_individual",
        "delete_individual_ticket_details__individual",
        "payment_verification_ticket_details__payment_verification__payment__head_of_household",
        "needs_adjudication_ticket_details__possible_duplicates",
        "needs_adjudication_ticket_details__selected_individuals",
        "needs_adjudication_ticket_details__selected_distinct",
    ],
    indirect=True,
)
def test_search_grievance_by_individual_unicef_id_finds_ticket_linked_by_path(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    searched_individual: Individual,
    ticket_linking_searched_individual: GrievanceTicket,
    complaint_ticket_of_other_individual: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": searched_individual.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(ticket_linking_searched_individual.id)]


def test_search_grievance_by_individual_unicef_id_lists_ticket_linked_three_ways_once(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    searched_individual: Individual,
    ticket_linking_searched_individual_three_ways: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": searched_individual.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(ticket_linking_searched_individual_three_ways.id)]


def test_search_grievance_by_individual_unicef_id_counts_ticket_linked_three_ways_once(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    count_url: str,
    searched_individual: Individual,
    ticket_linking_searched_individual_three_ways: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    # get_count_queryset has no distinct() of its own
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(count_url, {"office_search": searched_individual.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 1


@pytest.mark.parametrize(
    "ticket_of_individual_with_searched_id_in_text_field",
    ["full_name", "given_name", "family_name_latin", "phone_no"],
    indirect=True,
)
def test_search_grievance_by_individual_unicef_id_ignores_id_in_name_or_phone(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    searched_individual: Individual,
    complaint_ticket_of_searched_individual: GrievanceTicket,
    ticket_of_individual_with_searched_id_in_text_field: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": searched_individual.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(complaint_ticket_of_searched_individual.id)]


@pytest.mark.parametrize("truncated_id", ["IND-9", "IND-99-0000", "IND-99-0000.00"])
def test_search_grievance_by_truncated_individual_unicef_id_returns_nothing(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    ticket_of_individual_named_like_searched_id: GrievanceTicket,
    truncated_id: str,
    create_user_role_with_permissions: Callable,
) -> None:
    # the name contains every truncated id: equality on unicef_id must not fall back to the text search
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": truncated_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []


@pytest.mark.parametrize("value", ["IND-", "IND-Kowal"])
def test_search_grievance_by_id_prefix_without_digit_searches_names(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    ticket_of_individual_named_like_id_prefix: GrievanceTicket,
    value: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": value})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(ticket_of_individual_named_like_id_prefix.id)]


def test_search_grievance_by_individual_unicef_id_returns_tickets_of_copies_in_all_programs(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    searched_individual: Individual,
    complaint_ticket_of_searched_individual: GrievanceTicket,
    ticket_of_searched_individual_copy_in_finished_program: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": searched_individual.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert {r["id"] for r in response.data["results"]} == {
        str(complaint_ticket_of_searched_individual.id),
        str(ticket_of_searched_individual_copy_in_finished_program.id),
    }


def test_search_grievance_by_individual_unicef_id_with_active_programs_only_returns_active_copy(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    searched_individual: Individual,
    complaint_ticket_of_searched_individual: GrievanceTicket,
    ticket_of_searched_individual_copy_in_finished_program: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(
        list_url, {"office_search": searched_individual.unicef_id, "active_programs_only": "true"}
    )

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(complaint_ticket_of_searched_individual.id)]


def test_search_grievance_by_removed_individual_unicef_id_returns_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    ticket_of_removed_individual: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    # a join over a foreign key ignores the default manager's is_removed filter
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "IND-99-0000.0002"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(ticket_of_removed_individual.id)]


def test_search_grievance_by_pending_individual_unicef_id_returns_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    ticket_of_pending_individual: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "IND-99-0000.0003"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(ticket_of_pending_individual.id)]


def test_search_grievance_by_hoh_unicef_id_returns_payment_verification_ticket_with_removed_payment(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    payment_verification_ticket_with_removed_payment: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    # the join through payment_verification ignores Payment's is_removed filter; the ID path keeps that
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "IND-99-0000.0004"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(payment_verification_ticket_with_removed_payment.id)]


def test_search_grievance_by_individual_unicef_id_query_count_and_no_like_or_distinct(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    searched_individual: Individual,
    complaint_ticket_of_searched_individual: GrievanceTicket,
    create_user_role_with_permissions: Callable,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    client = api_client(user)

    with django_assert_num_queries(33) as captured:
        response = client.get(list_url, {"office_search": searched_individual.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert "LIKE" not in " ".join(q["sql"] for q in captured.captured_queries)
    page_queries = [q["sql"] for q in captured.captured_queries if q["sql"].endswith("LIMIT 50")]
    assert len(page_queries) == 1
    assert "DISTINCT" not in page_queries[0]


@pytest.fixture
def searched_household(afghanistan: BusinessArea, id_search_program: Program) -> Household:
    return HouseholdFactory(program=id_search_program, business_area=afghanistan, unicef_id="HH-99-0000.0001")


@pytest.fixture
def complaint_ticket_of_searched_household(
    afghanistan: BusinessArea, id_search_program: Program, searched_household: Household
) -> GrievanceTicket:
    ticket = TicketComplaintDetailsFactory(household=searched_household, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def complaint_ticket_of_other_household(afghanistan: BusinessArea, id_search_program: Program) -> GrievanceTicket:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    ticket = TicketComplaintDetailsFactory(household=household, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def payment_verification_details_of_searched_household(
    afghanistan: BusinessArea, id_search_program: Program, searched_household: Household
) -> TicketPaymentVerificationDetails:
    payment_list = PaymentListFactory(business_area=afghanistan, program_cycle=id_search_program.cycles.first())
    PaymentVerificationSummaryFactory(payment_list=payment_list)
    payment = PaymentFactory(parent=payment_list, household=searched_household, program=id_search_program)
    verification = PaymentVerificationFactory(
        payment=payment, payment_verification_plan=PaymentVerificationPlanFactory(payment_list=payment_list)
    )
    return TicketPaymentVerificationDetailsFactory(payment_verification=verification, ticket__business_area=afghanistan)


@pytest.fixture
def ticket_linking_searched_household(
    request: Any,
    afghanistan: BusinessArea,
    id_search_program: Program,
    searched_household: Household,
) -> GrievanceTicket:
    """A ticket linked to the searched household by the one path request.param names."""
    on_ticket = {"ticket__business_area": afghanistan}
    member = searched_household.head_of_household

    details_by_path = {
        "complaint_ticket_details__household": lambda: TicketComplaintDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "sensitive_ticket_details__household": lambda: TicketSensitiveDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "positive_feedback_ticket_details__household": lambda: TicketPositiveFeedbackDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "negative_feedback_ticket_details__household": lambda: TicketNegativeFeedbackDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "referral_ticket_details__household": lambda: TicketReferralDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "individual_data_update_ticket_details__individual__household": lambda: (
            TicketIndividualDataUpdateDetailsFactory(individual=member, **on_ticket)
        ),
        "add_individual_ticket_details__household": lambda: TicketAddIndividualDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "household_data_update_ticket_details__household": lambda: TicketHouseholdDataUpdateDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "system_flagging_ticket_details__golden_records_individual__household": lambda: (
            TicketSystemFlaggingDetailsFactory(golden_records_individual=member, **on_ticket)
        ),
        "needs_adjudication_ticket_details__golden_records_individual__household": lambda: (
            TicketNeedsAdjudicationDetailsFactory(golden_records_individual=member, **on_ticket)
        ),
        "delete_individual_ticket_details__individual__household": lambda: TicketDeleteIndividualDetailsFactory(
            individual=member, **on_ticket
        ),
        "delete_household_ticket_details__household": lambda: TicketDeleteHouseholdDetailsFactory(
            household=searched_household, **on_ticket
        ),
        "delete_household_ticket_details__reason_household": lambda: TicketDeleteHouseholdDetailsFactory(
            reason_household=searched_household, **on_ticket
        ),
        "payment_verification_ticket_details__payment_verification__payment__household": lambda: (
            request.getfixturevalue("payment_verification_details_of_searched_household")
        ),
    }
    ticket = details_by_path[request.param]().ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def delete_household_ticket_linking_searched_household_two_ways(
    afghanistan: BusinessArea, id_search_program: Program, searched_household: Household
) -> GrievanceTicket:
    # one ticket linked to the searched household two ways: it must come back once
    ticket = TicketDeleteHouseholdDetailsFactory(
        household=searched_household, reason_household=searched_household, ticket__business_area=afghanistan
    ).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def complaint_ticket_of_searched_household_copy_in_finished_program(
    afghanistan: BusinessArea, searched_household: Household
) -> GrievanceTicket:
    program = ProgramFactory(business_area=afghanistan, status=Program.FINISHED)
    copy = HouseholdFactory(program=program, business_area=afghanistan, unicef_id=searched_household.unicef_id)
    ticket = TicketComplaintDetailsFactory(household=copy, ticket__business_area=afghanistan).ticket
    ticket.programs.add(program)
    return ticket


@pytest.fixture
def complaint_ticket_of_removed_household(afghanistan: BusinessArea, id_search_program: Program) -> GrievanceTicket:
    household = HouseholdFactory(
        program=id_search_program, business_area=afghanistan, unicef_id="HH-99-0000.0002", is_removed=True
    )
    ticket = TicketComplaintDetailsFactory(household=household, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def searched_payment(afghanistan: BusinessArea, id_search_program: Program) -> Payment:
    payment_list = PaymentListFactory(business_area=afghanistan, program_cycle=id_search_program.cycles.first())
    payment = PaymentFactory(parent=payment_list, program=id_search_program)
    # the insert trigger overwrites unicef_id, so the fixed value is set afterwards
    Payment.all_objects.filter(pk=payment.pk).update(unicef_id="RCPT-9999-99-0.000.001")
    return payment


@pytest.fixture
def complaint_ticket_of_searched_payment(
    afghanistan: BusinessArea, id_search_program: Program, searched_payment: Payment
) -> GrievanceTicket:
    ticket = TicketComplaintDetailsFactory(payment=searched_payment, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def complaint_ticket_of_other_payment(afghanistan: BusinessArea, id_search_program: Program) -> GrievanceTicket:
    payment_list = PaymentListFactory(business_area=afghanistan, program_cycle=id_search_program.cycles.first())
    payment = PaymentFactory(parent=payment_list, program=id_search_program)
    ticket = TicketComplaintDetailsFactory(payment=payment, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def ticket_linking_searched_payment(
    request: Any, afghanistan: BusinessArea, id_search_program: Program, searched_payment: Payment
) -> GrievanceTicket:
    """A ticket linked to the searched payment by the one path request.param names."""
    details_by_path = {
        "complaint_ticket_details__payment": TicketComplaintDetailsFactory,
        "sensitive_ticket_details__payment": TicketSensitiveDetailsFactory,
    }
    ticket = details_by_path[request.param](payment=searched_payment, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.fixture
def complaint_ticket_of_removed_payment(afghanistan: BusinessArea, id_search_program: Program) -> GrievanceTicket:
    payment_list = PaymentListFactory(business_area=afghanistan, program_cycle=id_search_program.cycles.first())
    payment = PaymentFactory(parent=payment_list, program=id_search_program, is_removed=True)
    Payment.all_objects.filter(pk=payment.pk).update(unicef_id="RCPT-9999-99-0.000.002")
    ticket = TicketComplaintDetailsFactory(payment=payment, ticket__business_area=afghanistan).ticket
    ticket.programs.add(id_search_program)
    return ticket


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([], status.HTTP_403_FORBIDDEN),
        ([Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE], status.HTTP_200_OK),
    ],
)
def test_search_grievance_by_household_unicef_id_permissions(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_searched_household: GrievanceTicket,
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, permissions, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    "ticket_linking_searched_household",
    [
        "complaint_ticket_details__household",
        "sensitive_ticket_details__household",
        "positive_feedback_ticket_details__household",
        "negative_feedback_ticket_details__household",
        "referral_ticket_details__household",
        "individual_data_update_ticket_details__individual__household",
        "add_individual_ticket_details__household",
        "household_data_update_ticket_details__household",
        "system_flagging_ticket_details__golden_records_individual__household",
        "needs_adjudication_ticket_details__golden_records_individual__household",
        "delete_individual_ticket_details__individual__household",
        "delete_household_ticket_details__household",
        "delete_household_ticket_details__reason_household",
        "payment_verification_ticket_details__payment_verification__payment__household",
    ],
    indirect=True,
)
def test_search_grievance_by_household_unicef_id_finds_ticket_linked_by_path(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    ticket_linking_searched_household: GrievanceTicket,
    complaint_ticket_of_other_household: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(ticket_linking_searched_household.id)]


def test_search_grievance_by_household_unicef_id_lists_ticket_linked_two_ways_once(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    delete_household_ticket_linking_searched_household_two_ways: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [
        str(delete_household_ticket_linking_searched_household_two_ways.id)
    ]


def test_search_grievance_by_household_unicef_id_counts_ticket_linked_two_ways_once(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    count_url: str,
    delete_household_ticket_linking_searched_household_two_ways: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    # get_count_queryset has no distinct() of its own
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(count_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 1


@pytest.mark.parametrize("truncated_id", ["HH-99-0000", "HH-99-0000.000"])
def test_search_grievance_by_truncated_household_unicef_id_returns_nothing(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_searched_household: GrievanceTicket,
    truncated_id: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": truncated_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []


def test_search_grievance_by_household_unicef_id_with_active_programs_only_returns_active_copy(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_searched_household: GrievanceTicket,
    complaint_ticket_of_searched_household_copy_in_finished_program: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "HH-99-0000.0001", "active_programs_only": "true"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(complaint_ticket_of_searched_household.id)]


def test_search_grievance_by_removed_household_unicef_id_returns_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_removed_household: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    # a join over a foreign key ignores the default manager's is_removed filter
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "HH-99-0000.0002"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(complaint_ticket_of_removed_household.id)]


def test_search_grievance_by_household_unicef_id_query_count_and_no_distinct(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_searched_household: GrievanceTicket,
    create_user_role_with_permissions: Callable,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    client = api_client(user)

    with django_assert_num_queries(34) as captured:
        response = client.get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    page_queries = [q["sql"] for q in captured.captured_queries if q["sql"].endswith("LIMIT 50")]
    assert len(page_queries) == 1
    assert "DISTINCT" not in page_queries[0]


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([], status.HTTP_403_FORBIDDEN),
        ([Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE], status.HTTP_200_OK),
    ],
)
def test_search_grievance_by_payment_unicef_id_permissions(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_searched_payment: GrievanceTicket,
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, permissions, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "RCPT-9999-99-0.000.001"})

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    "ticket_linking_searched_payment",
    ["complaint_ticket_details__payment", "sensitive_ticket_details__payment"],
    indirect=True,
)
def test_search_grievance_by_payment_unicef_id_finds_ticket_linked_by_path(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    ticket_linking_searched_payment: GrievanceTicket,
    complaint_ticket_of_other_payment: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "RCPT-9999-99-0.000.001"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(ticket_linking_searched_payment.id)]


@pytest.mark.parametrize("truncated_id", ["RCPT-9999-99-0.000", "RCPT-9999-99-0.000.00"])
def test_search_grievance_by_truncated_payment_unicef_id_returns_nothing(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_searched_payment: GrievanceTicket,
    truncated_id: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": truncated_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []


def test_search_grievance_by_removed_payment_unicef_id_returns_ticket(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_removed_payment: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    # a join over a foreign key ignores the default manager's is_removed filter
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    response = api_client(user).get(list_url, {"office_search": "RCPT-9999-99-0.000.002"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(complaint_ticket_of_removed_payment.id)]


def test_search_grievance_by_payment_unicef_id_query_count_and_no_distinct(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    complaint_ticket_of_searched_payment: GrievanceTicket,
    create_user_role_with_permissions: Callable,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    client = api_client(user)

    with django_assert_num_queries(32) as captured:
        response = client.get(list_url, {"office_search": "RCPT-9999-99-0.000.001"})

    assert response.status_code == status.HTTP_200_OK
    page_queries = [q["sql"] for q in captured.captured_queries if q["sql"].endswith("LIMIT 50")]
    assert len(page_queries) == 1
    assert "DISTINCT" not in page_queries[0]


@pytest.mark.parametrize("value", ["PP-0000-00-00000001", "pp-0000-00-00000001"])
def test_search_grievance_by_payment_list_unicef_id_returns_nothing_without_text_search(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    list_url: str,
    ticket_of_individual_named_like_payment_list_id: GrievanceTicket,
    value: str,
    create_user_role_with_permissions: Callable,
) -> None:
    # grievances have no PP- handler; the individual's name contains the ID, so a text search would match
    create_user_role_with_permissions(user, ID_SEARCH_LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)

    with CaptureQueriesContext(connection) as captured:
        response = api_client(user).get(list_url, {"office_search": value})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []
    assert "LIKE" not in " ".join(q["sql"] for q in captured.captured_queries)

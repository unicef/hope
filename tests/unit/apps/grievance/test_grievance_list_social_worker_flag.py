"""The grievance lists tell the frontend whether a ticket belongs to a social worker (people) programme.

Country Search links a ticket's individual to `population/people/<id>` when the ticket's programme is one,
and to `population/individuals/<id>` otherwise.
"""

from typing import Any, Callable

from django.db import connection
from django.test.utils import CaptureQueriesContext
import pytest
from rest_framework import status
from rest_framework.reverse import reverse

from extras.test_utils.factories.account import PartnerFactory, UserFactory
from extras.test_utils.factories.core import BusinessAreaFactory, DataCollectingTypeFactory
from extras.test_utils.factories.grievance import GrievanceTicketFactory
from extras.test_utils.factories.program import ProgramFactory
from hope.apps.account.permissions import Permissions
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, DataCollectingType, Program, User

pytestmark = pytest.mark.django_db()

LIST_PERMISSIONS = [
    Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE,
    Permissions.GRIEVANCES_VIEW_LIST_SENSITIVE,
]


@pytest.fixture
def afghanistan() -> BusinessArea:
    return BusinessAreaFactory(slug="afghanistan", name="Afghanistan", code="AFG")


@pytest.fixture
def user() -> User:
    return UserFactory(partner=PartnerFactory(name="TestPartner"))


@pytest.fixture
def social_program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(
        business_area=afghanistan,
        status=Program.ACTIVE,
        data_collecting_type=DataCollectingTypeFactory(type=DataCollectingType.Type.SOCIAL),
    )


@pytest.fixture
def standard_program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan, status=Program.ACTIVE)


@pytest.fixture
def social_program_ticket(afghanistan: BusinessArea, social_program: Program) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=afghanistan, admin2=None)
    ticket.programs.set([social_program])
    return ticket


@pytest.fixture
def standard_program_ticket(afghanistan: BusinessArea, standard_program: Program) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=afghanistan, admin2=None)
    ticket.programs.set([standard_program])
    return ticket


def test_global_list_flags_ticket_of_social_worker_program(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    social_program_ticket: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    url = reverse("api:grievance:grievance-tickets-global-list", kwargs={"business_area_slug": afghanistan.slug})

    response = api_client(user).get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"][0]["programs"][0]["is_social_worker_program"] is True


def test_program_list_flags_ticket_of_social_worker_program(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    social_program: Program,
    social_program_ticket: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    url = reverse(
        "api:grievance:grievance-tickets-list",
        kwargs={"business_area_slug": afghanistan.slug, "program_code": social_program.code},
    )

    response = api_client(user).get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"][0]["programs"][0]["is_social_worker_program"] is True


def test_global_list_does_not_flag_ticket_outside_social_worker_program(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    standard_program_ticket: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    url = reverse("api:grievance:grievance-tickets-global-list", kwargs={"business_area_slug": afghanistan.slug})

    response = api_client(user).get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"][0]["programs"][0]["is_social_worker_program"] is False


def test_program_list_does_not_flag_ticket_outside_social_worker_program(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    standard_program: Program,
    standard_program_ticket: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    url = reverse(
        "api:grievance:grievance-tickets-list",
        kwargs={"business_area_slug": afghanistan.slug, "program_code": standard_program.code},
    )

    response = api_client(user).get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"][0]["programs"][0]["is_social_worker_program"] is False


def test_list_reads_program_type_in_one_query_for_all_tickets(
    api_client: Any,
    user: User,
    afghanistan: BusinessArea,
    social_program_ticket: GrievanceTicket,
    standard_program_ticket: GrievanceTicket,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(user, LIST_PERMISSIONS, afghanistan, whole_business_area_access=True)
    url = reverse("api:grievance:grievance-tickets-global-list", kwargs={"business_area_slug": afghanistan.slug})

    with CaptureQueriesContext(connection) as captured:
        response = api_client(user).get(url)

    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    assert len([query for query in captured.captured_queries if 'FROM "core_datacollectingtype"' in query["sql"]]) == 1

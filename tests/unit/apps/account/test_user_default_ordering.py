from typing import Any

from django.urls import reverse
import pytest
from rest_framework import status

from extras.test_utils.factories import (
    BusinessAreaFactory,
    CommunicationMessageFactory,
    FeedbackFactory,
    GrievanceTicketFactory,
    PartnerFactory,
    PaymentListFactory,
    ProgramFactory,
    RegistrationDataImportFactory,
    SurveyFactory,
    UserFactory,
)
from hope.apps.account.permissions import Permissions
from hope.apps.grievance.models import GrievanceTicket
from hope.models import (
    BusinessArea,
    Feedback,
    Message,
    PaymentList,
    Program,
    RegistrationDataImport,
    Survey,
    User,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area() -> BusinessArea:
    return BusinessAreaFactory(code="0060", slug="afghanistan", name="Afghanistan", active=True)


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, status=Program.ACTIVE)


@pytest.fixture
def user() -> User:
    return UserFactory(partner=PartnerFactory(name="unittest"))


@pytest.fixture
def client(api_client: Any, user: User) -> Any:
    return api_client(user)


@pytest.fixture
def anna() -> User:
    # Highest user id and a lowercase first name: first only under case-insensitive name ordering.
    return UserFactory(pk="ffffffff-ffff-ffff-ffff-ffffffffffff", first_name="anna", last_name="Brown")


@pytest.fixture
def zed() -> User:
    return UserFactory(pk="00000000-0000-0000-0000-000000000001", first_name="Zed", last_name="Adams")


@pytest.fixture
def anna_namesake() -> User:
    return UserFactory(pk="00000000-0000-0000-0000-000000000002", first_name="Anna", last_name="Young")


@pytest.fixture
def nameless_a() -> User:
    return UserFactory(
        pk="ffffffff-ffff-ffff-ffff-fffffffffffe", first_name="", last_name="", email="a.nameless@example.com"
    )


@pytest.fixture
def nameless_z() -> User:
    return UserFactory(
        pk="00000000-0000-0000-0000-000000000003", first_name="", last_name="", email="z.nameless@example.com"
    )


@pytest.fixture
def tp_by_nameless_a(program: Program, nameless_a: User) -> PaymentList:
    return PaymentListFactory(
        status=PaymentList.Status.TP_OPEN,
        created_by=nameless_a,
        business_area=program.business_area,
        program_cycle=program.cycles.first(),
    )


@pytest.fixture
def tp_by_nameless_z(program: Program, nameless_z: User) -> PaymentList:
    return PaymentListFactory(
        status=PaymentList.Status.TP_OPEN,
        created_by=nameless_z,
        business_area=program.business_area,
        program_cycle=program.cycles.first(),
    )


@pytest.fixture
def tp_by_anna(program: Program, anna: User) -> PaymentList:
    return PaymentListFactory(
        name="B plan",
        status=PaymentList.Status.TP_OPEN,
        created_by=anna,
        business_area=program.business_area,
        program_cycle=program.cycles.first(),
    )


@pytest.fixture
def tp_by_zed(program: Program, zed: User) -> PaymentList:
    return PaymentListFactory(
        name="A plan",
        status=PaymentList.Status.TP_OPEN,
        created_by=zed,
        business_area=program.business_area,
        program_cycle=program.cycles.first(),
    )


@pytest.fixture
def tp_by_anna_namesake(program: Program, anna_namesake: User) -> PaymentList:
    return PaymentListFactory(
        status=PaymentList.Status.TP_OPEN,
        created_by=anna_namesake,
        business_area=program.business_area,
        program_cycle=program.cycles.first(),
    )


@pytest.fixture
def payment_list_by_anna(program: Program, anna: User) -> PaymentList:
    return PaymentListFactory(
        status=PaymentList.Status.OPEN,
        created_by=anna,
        business_area=program.business_area,
        program_cycle=program.cycles.first(),
    )


@pytest.fixture
def payment_list_by_zed(program: Program, zed: User) -> PaymentList:
    return PaymentListFactory(
        status=PaymentList.Status.OPEN,
        created_by=zed,
        business_area=program.business_area,
        program_cycle=program.cycles.first(),
    )


@pytest.fixture
def feedback_by_anna(program: Program, anna: User) -> Feedback:
    return FeedbackFactory(business_area=program.business_area, program=program, created_by=anna)


@pytest.fixture
def feedback_by_zed(program: Program, zed: User) -> Feedback:
    return FeedbackFactory(business_area=program.business_area, program=program, created_by=zed)


@pytest.fixture
def survey_by_anna(program: Program, anna: User) -> Survey:
    return SurveyFactory(business_area=program.business_area, program=program, created_by=anna)


@pytest.fixture
def survey_by_zed(program: Program, zed: User) -> Survey:
    return SurveyFactory(business_area=program.business_area, program=program, created_by=zed)


@pytest.fixture
def message_by_anna(program: Program, anna: User) -> Message:
    return CommunicationMessageFactory(business_area=program.business_area, program=program, created_by=anna)


@pytest.fixture
def message_by_zed(program: Program, zed: User) -> Message:
    return CommunicationMessageFactory(business_area=program.business_area, program=program, created_by=zed)


@pytest.fixture
def rdi_by_anna(program: Program, anna: User) -> RegistrationDataImport:
    return RegistrationDataImportFactory(business_area=program.business_area, program=program, imported_by=anna)


@pytest.fixture
def rdi_by_zed(program: Program, zed: User) -> RegistrationDataImport:
    return RegistrationDataImportFactory(business_area=program.business_area, program=program, imported_by=zed)


@pytest.fixture
def ticket_assigned_to_anna(program: Program, anna: User) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=program.business_area, assigned_to=anna)
    ticket.programs.add(program)
    return ticket


@pytest.fixture
def ticket_assigned_to_zed(program: Program, zed: User) -> GrievanceTicket:
    ticket = GrievanceTicketFactory(business_area=program.business_area, assigned_to=zed)
    ticket.programs.add(program)
    return ticket


def test_target_population_list_orders_created_by_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    tp_by_anna: PaymentList,
    tp_by_zed: PaymentList,
) -> None:
    create_user_role_with_permissions(user, [Permissions.TARGETING_VIEW_LIST], business_area, program)
    url = reverse(
        "api:payments:target-populations-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(tp_by_anna.id)
    assert results[1]["id"] == str(tp_by_zed.id)


def test_target_population_list_orders_created_by_descending_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    tp_by_anna: PaymentList,
    tp_by_zed: PaymentList,
) -> None:
    create_user_role_with_permissions(user, [Permissions.TARGETING_VIEW_LIST], business_area, program)
    url = reverse(
        "api:payments:target-populations-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "-created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(tp_by_zed.id)
    assert results[1]["id"] == str(tp_by_anna.id)


def test_target_population_list_orders_same_first_name_by_last_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    tp_by_anna: PaymentList,
    tp_by_anna_namesake: PaymentList,
) -> None:
    create_user_role_with_permissions(user, [Permissions.TARGETING_VIEW_LIST], business_area, program)
    url = reverse(
        "api:payments:target-populations-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(tp_by_anna.id)
    assert results[1]["id"] == str(tp_by_anna_namesake.id)


def test_target_population_list_orders_users_without_name_by_email(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    tp_by_nameless_a: PaymentList,
    tp_by_nameless_z: PaymentList,
) -> None:
    create_user_role_with_permissions(user, [Permissions.TARGETING_VIEW_LIST], business_area, program)
    url = reverse(
        "api:payments:target-populations-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(tp_by_nameless_a.id)
    assert results[1]["id"] == str(tp_by_nameless_z.id)


def test_target_population_list_ordering_by_other_column_is_unchanged(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    tp_by_anna: PaymentList,
    tp_by_zed: PaymentList,
) -> None:
    create_user_role_with_permissions(user, [Permissions.TARGETING_VIEW_LIST], business_area, program)
    url = reverse(
        "api:payments:target-populations-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "name"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(tp_by_zed.id)
    assert results[1]["id"] == str(tp_by_anna.id)


def test_payment_list_list_orders_created_by_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    payment_list_by_anna: PaymentList,
    payment_list_by_zed: PaymentList,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_VIEW_LIST], business_area, program)
    url = reverse(
        "api:payments:payment-lists-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(payment_list_by_anna.id)
    assert results[1]["id"] == str(payment_list_by_zed.id)


def test_feedback_list_orders_created_by_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    feedback_by_anna: Feedback,
    feedback_by_zed: Feedback,
) -> None:
    create_user_role_with_permissions(user, [Permissions.GRIEVANCES_FEEDBACK_VIEW_LIST], business_area, program)
    url = reverse(
        "api:accountability:feedbacks-per-program-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(feedback_by_anna.id)
    assert results[1]["id"] == str(feedback_by_zed.id)


def test_survey_list_orders_created_by_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    survey_by_anna: Survey,
    survey_by_zed: Survey,
) -> None:
    create_user_role_with_permissions(user, [Permissions.ACCOUNTABILITY_SURVEY_VIEW_LIST], business_area, program)
    url = reverse(
        "api:accountability:surveys-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(survey_by_anna.id)
    assert results[1]["id"] == str(survey_by_zed.id)


def test_message_list_orders_created_by_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    message_by_anna: Message,
    message_by_zed: Message,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.ACCOUNTABILITY_COMMUNICATION_MESSAGE_VIEW_LIST], business_area, program
    )
    url = reverse(
        "api:accountability:messages-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "created_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(message_by_anna.id)
    assert results[1]["id"] == str(message_by_zed.id)


def test_registration_data_import_list_orders_imported_by_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    rdi_by_anna: RegistrationDataImport,
    rdi_by_zed: RegistrationDataImport,
) -> None:
    create_user_role_with_permissions(user, [Permissions.RDI_VIEW_LIST], business_area, program)
    url = reverse(
        "api:registration-data:registration-data-imports-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "imported_by"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(rdi_by_anna.id)
    assert results[1]["id"] == str(rdi_by_zed.id)


def test_grievance_ticket_list_orders_assigned_to_by_user_name(
    create_user_role_with_permissions: Any,
    client: Any,
    user: User,
    business_area: BusinessArea,
    program: Program,
    ticket_assigned_to_zed: GrievanceTicket,
    ticket_assigned_to_anna: GrievanceTicket,
) -> None:
    create_user_role_with_permissions(
        user, [Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE], business_area, program
    )
    url = reverse(
        "api:grievance:grievance-tickets-list",
        kwargs={"business_area_slug": business_area.slug, "program_code": program.code},
    )

    response = client.get(url, {"ordering": "assigned_to"})

    assert response.status_code == status.HTTP_200_OK
    results = response.json()["results"]
    assert results[0]["id"] == str(ticket_assigned_to_anna.id)
    assert results[1]["id"] == str(ticket_assigned_to_zed.id)

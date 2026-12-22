from decimal import Decimal
from typing import Any, Callable, List

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
import pytest
from rest_framework import status
from rest_framework.test import APIClient

from extras.test_utils.factories.account import PartnerFactory, UserFactory
from extras.test_utils.factories.core import BusinessAreaFactory, DataCollectingTypeFactory
from extras.test_utils.factories.grievance import GrievanceTicketFactory, TicketSensitiveDetailsFactory
from extras.test_utils.factories.household import HouseholdFactory, IndividualFactory, PendingIndividualFactory
from extras.test_utils.factories.payment import PaymentFactory, PaymentListFactory
from extras.test_utils.factories.program import ProgramFactory
from hope.apps.account.permissions import Permissions
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, DataCollectingType, Payment, PaymentList, Program

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_area():
    return BusinessAreaFactory(slug="afghanistan")


@pytest.fixture
def partner():
    return PartnerFactory(name="unittest")


@pytest.fixture
def user(partner):
    return UserFactory(partner=partner)


@pytest.fixture
def api_client_user(api_client: Any, user):
    return api_client(user)


@pytest.fixture
def program_active(business_area):
    return ProgramFactory(business_area=business_area, status=Program.ACTIVE)


@pytest.fixture
def program_cycle(program_active):
    return program_active.cycles.first()


@pytest.fixture
def payment_list(user, business_area, program_cycle):
    return PaymentListFactory(
        name="Payment Plan",
        business_area=business_area,
        program_cycle=program_cycle,
        status=PaymentList.Status.OPEN,
        created_by=user,
        created_at="2022-02-24",
    )


@pytest.fixture
def base_household(business_area, program_active):
    return HouseholdFactory(business_area=business_area, program=program_active)


@pytest.fixture
def base_payment(payment_list, base_household, program_active):
    head = base_household.head_of_household
    return PaymentFactory(
        parent=payment_list,
        household=base_household,
        head_of_household=head,
        collector=head,
        program=program_active,
        status=Payment.STATUS_SUCCESS,
        delivered_quantity=Decimal("999.00"),
        entitlement_quantity=Decimal("112.00"),
    )


@pytest.fixture
def not_eligible_payment(payment_list, program_active):
    return PaymentFactory(
        parent=payment_list,
        program=program_active,
        status=Payment.STATUS_NOT_ELIGIBLE,
        excluded=True,
    )


@pytest.fixture
def social_program(business_area):
    return ProgramFactory(
        business_area=business_area,
        status=Program.ACTIVE,
        data_collecting_type=DataCollectingTypeFactory(type=DataCollectingType.Type.SOCIAL),
    )


@pytest.fixture
def social_payment(user, business_area, social_program):
    payment_list = PaymentListFactory(
        business_area=business_area,
        program_cycle=social_program.cycles.first(),
        status=PaymentList.Status.OPEN,
        created_by=user,
    )
    household = HouseholdFactory(business_area=business_area, program=social_program)
    person = household.head_of_household
    return PaymentFactory(
        parent=payment_list,
        household=household,
        head_of_household=person,
        collector=person,
        program=social_program,
        status=Payment.STATUS_SUCCESS,
    )


@pytest.fixture
def global_urls(business_area):
    return {
        "list": reverse(
            "api:payments:payments-global-list",
            kwargs={"business_area_slug": business_area.slug},
        ),
        "count": reverse(
            "api:payments:payments-global-count",
            kwargs={"business_area_slug": business_area.slug},
        ),
    }


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([Permissions.PM_VIEW_DETAILS], status.HTTP_200_OK),
        ([], status.HTTP_403_FORBIDDEN),
    ],
)
def test_global_list(
    permissions: List,
    expected_status: int,
    create_user_role_with_permissions: Any,
    user,
    business_area,
    program_active,
    api_client_user,
    global_urls,
    base_payment,
    not_eligible_payment,
) -> None:
    create_user_role_with_permissions(user, permissions, business_area, program_active)
    response = api_client_user.get(global_urls["list"])

    assert response.status_code == expected_status
    if expected_status == status.HTTP_200_OK:
        resp_data = response.json()
        assert len(resp_data["results"]) == 1
        payment = resp_data["results"][0]
        assert payment["delivered_quantity"] == "999.00"
        assert payment["status"] == "Transaction Successful"


def test_global_choices_returns_choices_for_user_without_any_role(api_client_user) -> None:
    response = api_client_user.get(reverse("api:choices-payments"))

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "status_choices": [{"name": label, "value": value} for value, label in Payment.STATUS_CHOICE]
    }


def test_global_choices_denies_anonymous_access() -> None:
    response = APIClient().get(reverse("api:choices-payments"))

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_count_endpoint(
    create_user_role_with_permissions: Any,
    user,
    business_area,
    program_active,
    api_client_user,
    global_urls,
    payment_list,
    base_payment,
    not_eligible_payment,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_VIEW_DETAILS],
        business_area,
        program_active,
    )
    PaymentFactory(
        parent=payment_list,
        program=program_active,
        status=Payment.STATUS_PENDING,
    )

    response = api_client_user.get(global_urls["count"])

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 2


def test_ordering(
    create_user_role_with_permissions: Any,
    user,
    business_area,
    program_active,
    api_client_user,
    global_urls,
    payment_list,
    base_payment,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_VIEW_DETAILS],
        business_area,
        program_active,
    )
    PaymentFactory(
        parent=payment_list,
        program=program_active,
        delivered_quantity=Decimal("100.00"),
        status=Payment.STATUS_SUCCESS,
    )
    PaymentFactory(
        parent=payment_list,
        program=program_active,
        delivered_quantity=Decimal("500.00"),
        status=Payment.STATUS_SUCCESS,
    )

    response = api_client_user.get(f"{global_urls['list']}?ordering=delivered_quantity")
    results = response.json()["results"]
    assert len(results) == 3
    quantities = [float(r["delivered_quantity"]) for r in results]
    assert quantities == sorted(quantities)

    response = api_client_user.get(f"{global_urls['list']}?ordering=-delivered_quantity")
    results = response.json()["results"]
    quantities = [float(r["delivered_quantity"]) for r in results]
    assert quantities == sorted(quantities, reverse=True)


def test_excludes_pre_payment_statuses(
    create_user_role_with_permissions: Any,
    user,
    business_area,
    program_active,
    api_client_user,
    global_urls,
    base_payment,
    program_cycle,
) -> None:
    create_user_role_with_permissions(
        user,
        [Permissions.PM_VIEW_DETAILS],
        business_area,
        program_active,
    )

    pp_tp_open = PaymentListFactory(
        business_area=business_area,
        program_cycle=program_cycle,
        status=PaymentList.Status.TP_OPEN,
    )
    PaymentFactory(
        parent=pp_tp_open,
        program=program_active,
    )

    response = api_client_user.get(global_urls["list"])
    results = response.json()["results"]
    assert len(results) == 1
    assert str(results[0]["id"]) == str(base_payment.id)


def test_program_filtering(
    create_user_role_with_permissions: Any,
    user,
    business_area,
    program_active,
    api_client_user,
    global_urls,
    base_payment,
) -> None:
    program_no_access = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    cycle_no_access = program_no_access.cycles.first()

    pp_no_access = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle_no_access,
        status=PaymentList.Status.ACCEPTED,
    )
    PaymentFactory(
        parent=pp_no_access,
        program=program_no_access,
    )

    create_user_role_with_permissions(
        user,
        [Permissions.PM_VIEW_DETAILS],
        business_area,
        program_active,
    )

    response = api_client_user.get(global_urls["list"])
    results = response.json()["results"]

    assert len(results) == 1
    assert str(results[0]["id"]) == str(base_payment.id)


@pytest.fixture
def office_search_setup(api_client: Any, business_area, global_urls):
    program = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    cycle = program.cycles.first()

    partner = PartnerFactory(name="TestPartner")
    user = UserFactory(partner=partner)
    client = api_client(user)

    payment_list1 = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        status=PaymentList.Status.ACCEPTED,
    )
    household1 = HouseholdFactory(business_area=business_area, program=program)
    individuals1 = [household1.head_of_household]
    individuals1.append(
        IndividualFactory(
            household=household1,
            business_area=business_area,
            program=program,
            registration_data_import=household1.registration_data_import,
        )
    )

    household1_2 = HouseholdFactory(business_area=business_area, program=program)
    individuals1_2 = [household1_2.head_of_household]

    payment_list2 = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        status=PaymentList.Status.ACCEPTED,
    )
    household2 = HouseholdFactory(business_area=business_area, program=program)
    individuals2 = [household2.head_of_household]
    individuals2.append(
        IndividualFactory(
            household=household2,
            business_area=business_area,
            program=program,
            registration_data_import=household2.registration_data_import,
        )
    )

    payment_list3 = PaymentListFactory(
        business_area=business_area,
        program_cycle=cycle,
        status=PaymentList.Status.ACCEPTED,
    )
    household3 = HouseholdFactory(business_area=business_area, program=program)
    individuals3 = [household3.head_of_household]
    individuals3.append(
        IndividualFactory(
            household=household3,
            business_area=business_area,
            program=program,
            registration_data_import=household3.registration_data_import,
        )
    )

    payment1 = PaymentFactory(
        parent=payment_list1,
        household=household1,
        head_of_household=individuals1[0],
        collector=individuals1[0],
        program=program,
        status=Payment.STATUS_SUCCESS,
    )
    payment1_second = PaymentFactory(
        parent=payment_list1,
        household=household1_2,
        head_of_household=individuals1_2[0],
        collector=individuals1_2[0],
        program=program,
        status=Payment.STATUS_SUCCESS,
    )
    payment2 = PaymentFactory(
        parent=payment_list2,
        household=household2,
        head_of_household=individuals2[0],
        collector=individuals2[0],
        program=program,
        status=Payment.STATUS_PENDING,
    )
    payment3 = PaymentFactory(
        parent=payment_list3,
        household=household3,
        head_of_household=individuals3[0],
        collector=individuals3[0],
        program=program,
        status=Payment.STATUS_SUCCESS,
    )

    return {
        "global_url": global_urls["list"],
        "business_area": business_area,
        "program": program,
        "cycle": cycle,
        "user": user,
        "client": client,
        "payment_list1": payment_list1,
        "payment_list2": payment_list2,
        "payment_list3": payment_list3,
        "household1": household1,
        "household1_2": household1_2,
        "household2": household2,
        "household3": household3,
        "individuals1": individuals1,
        "individuals1_2": individuals1_2,
        "individuals2": individuals2,
        "individuals3": individuals3,
        "payment1": payment1,
        "payment1_second": payment1_second,
        "payment2": payment2,
        "payment3": payment3,
    }


def test_search_by_payment_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["payment1"].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment1"].id)


def test_search_by_household_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["household2"].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment2"].id)


def test_search_by_individual_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["individuals3"][0].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment3"].id)


def test_search_by_payment_list_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["payment_list1"].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(office_search_setup["payment1"].id) in result_ids
    assert str(office_search_setup["payment1_second"].id) in result_ids


def test_search_by_grievance_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    ticket = GrievanceTicketFactory(
        business_area=office_search_setup["business_area"],
        category=GrievanceTicket.CATEGORY_SENSITIVE_GRIEVANCE,
        issue_type=GrievanceTicket.ISSUE_TYPE_DATA_BREACH,
    )

    TicketSensitiveDetailsFactory(
        ticket=ticket,
        payment=office_search_setup["payment2"],
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": ticket.unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment2"].id)


def test_search_by_phone_number(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    office_search_setup["individuals1"][0].phone_no = "+1234567890"
    office_search_setup["individuals1"][0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+1234567890"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment1"].id)


def test_search_by_phone_number_alternative(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    office_search_setup["individuals2"][0].phone_no_alternative = "+9876543210"
    office_search_setup["individuals2"][0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+9876543210"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment2"].id)


def test_search_by_individual_name(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    office_search_setup["individuals3"][0].full_name = "UniqueCharliePay"
    office_search_setup["individuals3"][0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "UniqueCharliePay"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment3"].id)


def test_search_by_individual_latin_name(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        program=office_search_setup["program"],
    )

    office_search_setup["individuals3"][0].full_name = "Анна Ковальська"
    office_search_setup["individuals3"][0].full_name_latin = "Anna Kovalska"
    office_search_setup["individuals3"][0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "Anna Kovalska"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment3"].id)


def test_search_with_active_programs_filter(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    finished_program = ProgramFactory(business_area=office_search_setup["business_area"], status=Program.FINISHED)
    finished_cycle = finished_program.cycles.first()
    finished_payment_list = PaymentListFactory(
        business_area=office_search_setup["business_area"],
        program_cycle=finished_cycle,
        status=PaymentList.Status.ACCEPTED,
    )
    finished_household = HouseholdFactory(
        business_area=office_search_setup["business_area"],
        program=finished_program,
    )
    finished_individuals = [finished_household.head_of_household]
    payment_finished = PaymentFactory(
        parent=finished_payment_list,
        household=finished_household,
        head_of_household=finished_individuals[0],
        collector=finished_individuals[0],
        program=finished_program,
        status=Payment.STATUS_SUCCESS,
    )

    office_search_setup["individuals1"][0].phone_no = "+5555556666"
    office_search_setup["individuals1"][0].save()

    finished_individuals[0].phone_no = "+5555556666"
    finished_individuals[0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+5555556666", "active_programs_only": "false"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(office_search_setup["payment1"].id) in result_ids
    assert str(payment_finished.id) in result_ids

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+5555556666", "active_programs_only": "true"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment1"].id)


def test_global_list_flags_payment_of_social_worker_program(
    create_user_role_with_permissions: Any,
    user,
    business_area,
    social_program,
    api_client_user,
    global_urls,
    social_payment,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_VIEW_DETAILS], business_area, social_program)

    response = api_client_user.get(global_urls["list"])

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["results"][0]["is_social_worker_program"] is True


def test_global_list_does_not_flag_payment_outside_social_worker_program(
    create_user_role_with_permissions: Any,
    user,
    business_area,
    program_active,
    api_client_user,
    global_urls,
    base_payment,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_VIEW_DETAILS], business_area, program_active)

    response = api_client_user.get(global_urls["list"])

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["results"][0]["is_social_worker_program"] is False


def test_global_list_reads_program_type_without_extra_queries(
    create_user_role_with_permissions: Any,
    user,
    business_area,
    social_program,
    api_client_user,
    global_urls,
    social_payment,
) -> None:
    create_user_role_with_permissions(user, [Permissions.PM_VIEW_DETAILS], business_area, social_program)

    with CaptureQueriesContext(connection) as captured:
        response = api_client_user.get(global_urls["list"])

    assert response.status_code == status.HTTP_200_OK
    assert not [query for query in captured.captured_queries if 'FROM "core_datacollectingtype"' in query["sql"]]


@pytest.fixture
def id_search_program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, status=Program.ACTIVE)


@pytest.fixture
def searched_hoh_payment(id_search_program: Program) -> Payment:
    household = HouseholdFactory(program=id_search_program, business_area=id_search_program.business_area)
    head = IndividualFactory(household=household, unicef_id="IND-99-0000.0001")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    return PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)


@pytest.fixture
def payment_with_searched_id_in_hoh_text_field(request: Any, searched_hoh_payment: Payment) -> Payment:
    # IND- narrows the search to unicef_id, so a head whose name or phone contains the ID must not match.
    program = searched_hoh_payment.program
    household = HouseholdFactory(program=program, business_area=program.business_area)
    head = IndividualFactory(
        household=household, **{request.param: f"x {searched_hoh_payment.head_of_household.unicef_id} x"}
    )
    return PaymentFactory(
        parent=searched_hoh_payment.parent, household=household, head_of_household=head, collector=head
    )


@pytest.fixture
def payment_with_searched_id_in_hoh_name(id_search_program: Program) -> Payment:
    household = HouseholdFactory(program=id_search_program, business_area=id_search_program.business_area)
    head = IndividualFactory(household=household, full_name="x IND-99-0000.0001 x")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    return PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)


@pytest.fixture
def payment_with_hoh_named_like_id_prefix(id_search_program: Program) -> Payment:
    household = HouseholdFactory(program=id_search_program, business_area=id_search_program.business_area)
    head = IndividualFactory(household=household, full_name="Jan IND-Kowalski")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    return PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)


@pytest.fixture
def searched_hoh_copy_payment_in_finished_program(
    business_area: BusinessArea, searched_hoh_payment: Payment
) -> Payment:
    program = ProgramFactory(business_area=business_area, status=Program.FINISHED)
    household = HouseholdFactory(program=program, business_area=business_area)
    head = IndividualFactory(household=household, unicef_id=searched_hoh_payment.head_of_household.unicef_id)
    payment_list = PaymentListFactory(program_cycle=program.cycles.first(), status=PaymentList.Status.ACCEPTED)
    return PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)


@pytest.fixture
def removed_hoh_payment(id_search_program: Program) -> Payment:
    household = HouseholdFactory(program=id_search_program, business_area=id_search_program.business_area)
    head = IndividualFactory(household=household, unicef_id="IND-99-0000.0002", is_removed=True)
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    return PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)


@pytest.fixture
def pending_hoh_payment(id_search_program: Program) -> Payment:
    household = HouseholdFactory(program=id_search_program, business_area=id_search_program.business_area)
    head = PendingIndividualFactory(household=household, unicef_id="IND-99-0000.0003")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    return PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_VIEW_DETAILS], status.HTTP_200_OK),
    ],
)
def test_search_payment_by_individual_unicef_id_permissions(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    searched_hoh_payment: Payment,
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=permissions, business_area=business_area, whole_business_area_access=True
    )

    response = api_client_user.get(
        global_urls["list"], {"office_search": searched_hoh_payment.head_of_household.unicef_id}
    )

    assert response.status_code == expected_status


def test_search_payment_by_hoh_unicef_id_returns_payment_once(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    searched_hoh_payment: Payment,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(
        global_urls["list"], {"office_search": searched_hoh_payment.head_of_household.unicef_id}
    )

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(searched_hoh_payment.id)]


@pytest.mark.parametrize(
    "payment_with_searched_id_in_hoh_text_field",
    ["full_name", "given_name", "family_name_latin", "phone_no"],
    indirect=True,
)
def test_search_payment_by_individual_unicef_id_ignores_id_in_hoh_name_or_phone(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    searched_hoh_payment: Payment,
    payment_with_searched_id_in_hoh_text_field: Payment,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(
        global_urls["list"], {"office_search": searched_hoh_payment.head_of_household.unicef_id}
    )

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(searched_hoh_payment.id)]


@pytest.mark.parametrize("truncated_id", ["IND-9", "IND-99-0000", "IND-99-0000.00"])
def test_search_payment_by_truncated_individual_unicef_id_returns_nothing(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    payment_with_searched_id_in_hoh_name: Payment,
    truncated_id: str,
    create_user_role_with_permissions: Callable,
) -> None:
    # the head's name contains every truncated id: equality on unicef_id must not fall back to the text search
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(global_urls["list"], {"office_search": truncated_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []


@pytest.mark.parametrize("value", ["IND-", "IND-Kowal"])
def test_search_payment_by_id_prefix_without_digit_searches_hoh_names(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    payment_with_hoh_named_like_id_prefix: Payment,
    value: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(global_urls["list"], {"office_search": value})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(payment_with_hoh_named_like_id_prefix.id)]


def test_search_payment_by_individual_unicef_id_returns_payments_of_copies_in_all_programs(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    searched_hoh_payment: Payment,
    searched_hoh_copy_payment_in_finished_program: Payment,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(
        global_urls["list"], {"office_search": searched_hoh_payment.head_of_household.unicef_id}
    )

    assert response.status_code == status.HTTP_200_OK
    assert {r["id"] for r in response.data["results"]} == {
        str(searched_hoh_payment.id),
        str(searched_hoh_copy_payment_in_finished_program.id),
    }


def test_search_payment_by_individual_unicef_id_with_active_programs_only_returns_active_copy(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    searched_hoh_payment: Payment,
    searched_hoh_copy_payment_in_finished_program: Payment,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(
        global_urls["list"],
        {"office_search": searched_hoh_payment.head_of_household.unicef_id, "active_programs_only": "true"},
    )

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(searched_hoh_payment.id)]


def test_search_payment_by_removed_hoh_unicef_id_returns_payment(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    removed_hoh_payment: Payment,
    create_user_role_with_permissions: Callable,
) -> None:
    # a join over a foreign key ignores the default manager's is_removed filter
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(
        global_urls["list"], {"office_search": removed_hoh_payment.head_of_household.unicef_id}
    )

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(removed_hoh_payment.id)]


def test_search_payment_by_pending_hoh_unicef_id_returns_payment(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    pending_hoh_payment: Payment,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    response = api_client_user.get(
        global_urls["list"], {"office_search": pending_hoh_payment.head_of_household.unicef_id}
    )

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(pending_hoh_payment.id)]


def test_search_payment_by_individual_unicef_id_query_count_and_no_like_or_distinct(
    api_client_user: Any,
    user: Any,
    business_area: BusinessArea,
    global_urls: dict,
    searched_hoh_payment: Payment,
    create_user_role_with_permissions: Callable,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(
        user=user,
        permissions=[Permissions.PM_VIEW_DETAILS],
        business_area=business_area,
        whole_business_area_access=True,
    )

    with django_assert_num_queries(21) as captured:
        response = api_client_user.get(
            global_urls["list"], {"office_search": searched_hoh_payment.head_of_household.unicef_id}
        )

    assert response.status_code == status.HTTP_200_OK
    assert "LIKE" not in " ".join(q["sql"] for q in captured.captured_queries)
    page_queries = [q["sql"] for q in captured.captured_queries if q["sql"].endswith("LIMIT 50")]
    assert len(page_queries) == 1
    assert "DISTINCT" not in page_queries[0]

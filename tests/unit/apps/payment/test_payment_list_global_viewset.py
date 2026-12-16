from typing import Any, Callable

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
import pytest
from rest_framework import status

from extras.test_utils.factories.account import PartnerFactory, UserFactory
from extras.test_utils.factories.core import BusinessAreaFactory
from extras.test_utils.factories.household import HouseholdFactory, IndividualFactory, PendingIndividualFactory
from extras.test_utils.factories.payment import PaymentFactory, PaymentListFactory
from extras.test_utils.factories.program import ProgramFactory
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, Household, Individual, Payment, PaymentList, Program

pytestmark = pytest.mark.django_db


@pytest.fixture
def business_areas():
    afghanistan = BusinessAreaFactory(slug="afghanistan")
    ukraine = BusinessAreaFactory(slug="ukraine")
    return {"afghanistan": afghanistan, "ukraine": ukraine}


@pytest.fixture
def programs_and_cycles(business_areas):
    afghanistan = business_areas["afghanistan"]
    ukraine = business_areas["ukraine"]

    program_afghanistan1 = ProgramFactory(
        business_area=afghanistan,
        status=Program.ACTIVE,
        name="Program Afghanistan 1",
    )
    program_afghanistan2 = ProgramFactory(
        business_area=afghanistan,
        status=Program.ACTIVE,
        name="Program Afghanistan 2",
    )
    program_ukraine = ProgramFactory(
        business_area=ukraine,
        status=Program.ACTIVE,
        name="Program Ukraine",
    )

    program_cycle_afghanistan1 = program_afghanistan1.cycles.first()
    program_cycle_afghanistan2 = program_afghanistan2.cycles.first()
    program_cycle_ukraine = program_ukraine.cycles.first()

    return {
        "program_afghanistan1": program_afghanistan1,
        "program_afghanistan2": program_afghanistan2,
        "program_ukraine": program_ukraine,
        "program_cycle_afghanistan1": program_cycle_afghanistan1,
        "program_cycle_afghanistan2": program_cycle_afghanistan2,
        "program_cycle_ukraine": program_cycle_ukraine,
    }


@pytest.fixture
def user_client(api_client: Any):
    partner = PartnerFactory(name="TestPartner")
    user = UserFactory(partner=partner)
    return {"user": user, "client": api_client(user)}


@pytest.fixture
def payment_lists_data(business_areas, programs_and_cycles):
    payment_list_afghanistan1 = PaymentListFactory(
        business_area=business_areas["afghanistan"],
        program_cycle=programs_and_cycles["program_cycle_afghanistan1"],
        status=PaymentList.Status.ACCEPTED,
    )
    payment_list_afghanistan2 = PaymentListFactory(
        business_area=business_areas["afghanistan"],
        program_cycle=programs_and_cycles["program_cycle_afghanistan2"],
        status=PaymentList.Status.ACCEPTED,
    )
    payment_list_ukraine = PaymentListFactory(
        business_area=business_areas["ukraine"],
        program_cycle=programs_and_cycles["program_cycle_ukraine"],
        status=PaymentList.Status.ACCEPTED,
    )

    household_afghanistan1 = HouseholdFactory(
        business_area=business_areas["afghanistan"],
        program=programs_and_cycles["program_afghanistan1"],
    )
    household_afghanistan2 = HouseholdFactory(
        business_area=business_areas["afghanistan"],
        program=programs_and_cycles["program_afghanistan2"],
    )
    household_ukraine = HouseholdFactory(
        business_area=business_areas["ukraine"],
        program=programs_and_cycles["program_ukraine"],
    )

    individuals_afghanistan1 = [household_afghanistan1.head_of_household]
    individuals_afghanistan1.append(
        IndividualFactory(
            household=household_afghanistan1,
            business_area=business_areas["afghanistan"],
            program=programs_and_cycles["program_afghanistan1"],
            registration_data_import=household_afghanistan1.registration_data_import,
        )
    )
    individuals_afghanistan2 = [household_afghanistan2.head_of_household]
    individuals_afghanistan2.append(
        IndividualFactory(
            household=household_afghanistan2,
            business_area=business_areas["afghanistan"],
            program=programs_and_cycles["program_afghanistan2"],
            registration_data_import=household_afghanistan2.registration_data_import,
        )
    )
    individuals_ukraine = [household_ukraine.head_of_household]
    individuals_ukraine.append(
        IndividualFactory(
            household=household_ukraine,
            business_area=business_areas["ukraine"],
            program=programs_and_cycles["program_ukraine"],
            registration_data_import=household_ukraine.registration_data_import,
        )
    )

    payment_afghanistan1 = PaymentFactory(
        business_area=business_areas["afghanistan"],
        parent=payment_list_afghanistan1,
        household=household_afghanistan1,
        head_of_household=individuals_afghanistan1[0],
        collector=individuals_afghanistan1[0],
        program=programs_and_cycles["program_afghanistan1"],
    )
    payment_afghanistan2 = PaymentFactory(
        business_area=business_areas["afghanistan"],
        parent=payment_list_afghanistan2,
        household=household_afghanistan2,
        head_of_household=individuals_afghanistan2[0],
        collector=individuals_afghanistan2[0],
        program=programs_and_cycles["program_afghanistan2"],
    )
    payment_ukraine = PaymentFactory(
        business_area=business_areas["ukraine"],
        parent=payment_list_ukraine,
        household=household_ukraine,
        head_of_household=individuals_ukraine[0],
        collector=individuals_ukraine[0],
        program=programs_and_cycles["program_ukraine"],
    )

    return {
        "payment_list_afghanistan1": payment_list_afghanistan1,
        "payment_list_afghanistan2": payment_list_afghanistan2,
        "payment_list_ukraine": payment_list_ukraine,
        "payment_afghanistan1": payment_afghanistan1,
        "payment_afghanistan2": payment_afghanistan2,
        "payment_ukraine": payment_ukraine,
    }


@pytest.fixture
def global_urls(business_areas):
    return {
        "list_afghanistan": reverse(
            "api:payments:payment-lists-global-list",
            kwargs={"business_area_slug": business_areas["afghanistan"].slug},
        ),
        "list_ukraine": reverse(
            "api:payments:payment-lists-global-list",
            kwargs={"business_area_slug": business_areas["ukraine"].slug},
        ),
        "count_afghanistan": reverse(
            "api:payments:payment-lists-global-count",
            kwargs={"business_area_slug": business_areas["afghanistan"].slug},
        ),
    }


def test_payment_list_global_list_with_whole_business_area_access(
    create_user_role_with_permissions: Any,
    user_client: dict,
    business_areas: dict,
    global_urls: dict,
    payment_lists_data: dict,
) -> None:
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=business_areas["afghanistan"],
        whole_business_area_access=True,
    )

    response = user_client["client"].get(global_urls["list_afghanistan"])
    assert response.status_code == status.HTTP_200_OK
    response_results = response.data["results"]
    assert len(response_results) == 2

    response_count = user_client["client"].get(global_urls["count_afghanistan"])
    assert response_count.status_code == status.HTTP_200_OK
    assert response_count.json()["count"] == 2

    result_ids = [result["id"] for result in response_results]
    assert str(payment_lists_data["payment_list_afghanistan1"].id) in result_ids
    assert str(payment_lists_data["payment_list_afghanistan2"].id) in result_ids
    assert str(payment_lists_data["payment_list_ukraine"].id) not in result_ids


def test_payment_list_global_list_with_permissions_in_one_program(
    create_user_role_with_permissions: Any,
    user_client: dict,
    business_areas: dict,
    programs_and_cycles: dict,
    global_urls: dict,
    payment_lists_data: dict,
) -> None:
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=business_areas["afghanistan"],
        program=programs_and_cycles["program_afghanistan1"],
    )

    response = user_client["client"].get(global_urls["list_afghanistan"])
    assert response.status_code == status.HTTP_200_OK
    response_results = response.data["results"]
    assert len(response_results) == 1

    result_ids = [result["id"] for result in response_results]
    assert str(payment_lists_data["payment_list_afghanistan1"].id) in result_ids
    assert str(payment_lists_data["payment_list_afghanistan2"].id) not in result_ids
    assert str(payment_lists_data["payment_list_ukraine"].id) not in result_ids


def test_payment_list_global_list_with_permissions_in_multiple_programs(
    create_user_role_with_permissions: Any,
    user_client: dict,
    business_areas: dict,
    programs_and_cycles: dict,
    global_urls: dict,
    payment_lists_data: dict,
) -> None:
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=business_areas["afghanistan"],
        program=programs_and_cycles["program_afghanistan1"],
    )
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=business_areas["afghanistan"],
        program=programs_and_cycles["program_afghanistan2"],
    )

    response = user_client["client"].get(global_urls["list_afghanistan"])
    assert response.status_code == status.HTTP_200_OK
    response_results = response.data["results"]
    assert len(response_results) == 2

    result_ids = [result["id"] for result in response_results]
    assert str(payment_lists_data["payment_list_afghanistan1"].id) in result_ids
    assert str(payment_lists_data["payment_list_afghanistan2"].id) in result_ids
    assert str(payment_lists_data["payment_list_ukraine"].id) not in result_ids


@pytest.mark.parametrize(
    "permissions",
    [
        [],
        (Permissions.PROGRAMME_ACTIVATE,),
    ],
)
def test_payment_list_global_list_without_permissions(
    permissions: list,
    create_user_role_with_permissions: Any,
    user_client: dict,
    business_areas: dict,
    global_urls: dict,
) -> None:
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=permissions,
        business_area=business_areas["afghanistan"],
        whole_business_area_access=True,
    )

    response = user_client["client"].get(global_urls["list_afghanistan"])
    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_payment_list_global_count_endpoint(
    create_user_role_with_permissions: Any,
    user_client: dict,
    business_areas: dict,
    global_urls: dict,
    payment_lists_data: dict,
) -> None:
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=business_areas["afghanistan"],
        whole_business_area_access=True,
    )

    response = user_client["client"].get(global_urls["count_afghanistan"])
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 2


def test_payment_list_global_list_ukraine(
    create_user_role_with_permissions: Any,
    user_client: dict,
    business_areas: dict,
    global_urls: dict,
    payment_lists_data: dict,
) -> None:
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=business_areas["ukraine"],
        whole_business_area_access=True,
    )

    response = user_client["client"].get(global_urls["list_ukraine"])
    assert response.status_code == status.HTTP_200_OK
    response_results = response.data["results"]
    assert len(response_results) == 1

    result_ids = [result["id"] for result in response_results]
    assert str(payment_lists_data["payment_list_ukraine"].id) in result_ids
    assert str(payment_lists_data["payment_list_afghanistan1"].id) not in result_ids
    assert str(payment_lists_data["payment_list_afghanistan2"].id) not in result_ids


@pytest.fixture
def office_search_setup(api_client: Any):
    business_area = BusinessAreaFactory(slug="afghanistan")
    global_url = reverse(
        "api:payments:payment-lists-global-list",
        kwargs={"business_area_slug": business_area.slug},
    )
    program = ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    program_cycle = program.cycles.first()

    partner = PartnerFactory(name="TestPartner")
    user = UserFactory(partner=partner)
    client = api_client(user)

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

    payment_list1 = PaymentListFactory(
        program_cycle=program_cycle,
        status=PaymentList.Status.ACCEPTED,
        business_area=business_area,
    )
    payment_list2 = PaymentListFactory(
        program_cycle=program_cycle,
        status=PaymentList.Status.ACCEPTED,
        business_area=business_area,
    )
    payment_list3 = PaymentListFactory(
        program_cycle=program_cycle,
        status=PaymentList.Status.ACCEPTED,
        business_area=business_area,
    )

    payment1 = PaymentFactory(
        parent=payment_list1,
        household=household1,
        head_of_household=individuals1[0],
        collector=individuals1[0],
        program=program,
    )
    payment2 = PaymentFactory(
        parent=payment_list2,
        household=household2,
        head_of_household=individuals2[0],
        collector=individuals2[0],
        program=program,
    )
    payment3 = PaymentFactory(
        parent=payment_list3,
        household=household3,
        head_of_household=individuals3[0],
        collector=individuals3[0],
        program=program,
    )

    return {
        "global_url": global_url,
        "business_area": business_area,
        "program": program,
        "user": user,
        "client": client,
        "payment_list1": payment_list1,
        "payment_list2": payment_list2,
        "payment_list3": payment_list3,
        "household1": household1,
        "household2": household2,
        "household3": household3,
        "individuals1": individuals1,
        "individuals2": individuals2,
        "individuals3": individuals3,
        "payment1": payment1,
        "payment2": payment2,
        "payment3": payment3,
    }


def test_search_by_payment_list_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["payment_list1"].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list1"].id)


def test_search_by_household_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["household2"].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list2"].id)


def test_search_by_individual_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["individuals3"][0].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list3"].id)


def test_search_by_payment_unicef_id(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": office_search_setup["payment1"].unicef_id},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list1"].id)


def test_search_by_phone_number(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    office_search_setup["individuals1"][0].phone_no = "+1234567890"
    office_search_setup["individuals1"][0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+1234567890"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list1"].id)


def test_search_by_phone_number_alternative(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    office_search_setup["individuals2"][0].phone_no_alternative = "+9876543210"
    office_search_setup["individuals2"][0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+9876543210"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list2"].id)


def test_search_by_individual_name(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    office_search_setup["individuals3"][0].full_name = "UniqueAlicePlan"
    office_search_setup["individuals3"][0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "UniqueAlicePlan"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list3"].id)


def test_search_by_individual_latin_name(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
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
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list3"].id)


def test_search_with_active_programs_filter(
    create_user_role_with_permissions: Any,
    office_search_setup: dict,
) -> None:
    create_user_role_with_permissions(
        user=office_search_setup["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=office_search_setup["business_area"],
        whole_business_area_access=True,
    )

    finished_program = ProgramFactory(business_area=office_search_setup["business_area"], status=Program.FINISHED)
    finished_program_cycle = finished_program.cycles.first()
    finished_payment_list = PaymentListFactory(
        program_cycle=finished_program_cycle,
        status=PaymentList.Status.ACCEPTED,
        business_area=office_search_setup["business_area"],
    )
    finished_household = HouseholdFactory(
        business_area=office_search_setup["business_area"],
        program=finished_program,
    )
    finished_individuals = [finished_household.head_of_household]
    PaymentFactory(
        parent=finished_payment_list,
        household=finished_household,
        head_of_household=finished_individuals[0],
        collector=finished_individuals[0],
        program=finished_program,
    )

    office_search_setup["individuals1"][0].phone_no = "+5553334444"
    office_search_setup["individuals1"][0].save()

    finished_individuals[0].phone_no = "+5553334444"
    finished_individuals[0].save()

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+5553334444", "active_programs_only": "false"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    result_ids = [result["id"] for result in response.data["results"]]
    assert str(office_search_setup["payment_list1"].id) in result_ids
    assert str(finished_payment_list.id) in result_ids

    response = office_search_setup["client"].get(
        office_search_setup["global_url"],
        {"office_search": "+5553334444", "active_programs_only": "true"},
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 1
    assert response.data["results"][0]["id"] == str(office_search_setup["payment_list1"].id)


def test_payment_list_global_list_reads_program_type_without_extra_queries(
    create_user_role_with_permissions: Any,
    user_client: dict,
    business_areas: dict,
    global_urls: dict,
    payment_lists_data: dict,
) -> None:
    create_user_role_with_permissions(
        user=user_client["user"],
        permissions=[Permissions.PM_VIEW_LIST],
        business_area=business_areas["afghanistan"],
        whole_business_area_access=True,
    )

    with CaptureQueriesContext(connection) as captured:
        response = user_client["client"].get(global_urls["list_afghanistan"])

    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["results"]) == 2
    assert not [query for query in captured.captured_queries if 'FROM "core_datacollectingtype"' in query["sql"]]


@pytest.fixture
def list_url(afghanistan: BusinessArea) -> str:
    return reverse("api:payments:payment-lists-global-list", kwargs={"business_area_slug": afghanistan.slug})


@pytest.fixture
def user() -> Any:
    return UserFactory(partner=PartnerFactory(name="TestPartner"))


@pytest.fixture
def client(api_client: Callable, user: Any) -> Any:
    return api_client(user)


@pytest.fixture
def id_search_program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan, status=Program.ACTIVE)


@pytest.fixture
def searched_hoh(afghanistan: BusinessArea, id_search_program: Program) -> Individual:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    return IndividualFactory(household=household, unicef_id="IND-99-0000.0001")


@pytest.fixture
def plan_with_two_payments_of_searched_hoh(id_search_program: Program, searched_hoh: Individual) -> PaymentList:
    # two payments of one head in one plan: the plan must come back once
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(
        parent=payment_list, household=searched_hoh.household, head_of_household=searched_hoh, collector=searched_hoh
    )
    PaymentFactory(parent=payment_list, head_of_household=searched_hoh, collector=searched_hoh)
    return payment_list


@pytest.fixture
def plan_with_searched_id_in_hoh_text_field(request: Any, searched_hoh: Individual) -> PaymentList:
    # IND- narrows the search to unicef_id, so a head whose name or phone contains the ID must not match.
    program = searched_hoh.program
    household = HouseholdFactory(program=program, business_area=program.business_area)
    head = IndividualFactory(household=household, **{request.param: f"x {searched_hoh.unicef_id} x"})
    payment_list = PaymentListFactory(program_cycle=program.cycles.first(), status=PaymentList.Status.ACCEPTED)
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)
    return payment_list


@pytest.fixture
def plan_with_searched_id_in_hoh_name(afghanistan: BusinessArea, id_search_program: Program) -> PaymentList:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    head = IndividualFactory(household=household, full_name="x IND-99-0000.0001 x")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)
    return payment_list


@pytest.fixture
def plan_with_hoh_named_like_id_prefix(afghanistan: BusinessArea, id_search_program: Program) -> PaymentList:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    head = IndividualFactory(household=household, full_name="Jan IND-Kowalski")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)
    return payment_list


@pytest.fixture
def plan_of_searched_hoh_copy_in_finished_program(afghanistan: BusinessArea, searched_hoh: Individual) -> PaymentList:
    program = ProgramFactory(business_area=afghanistan, status=Program.FINISHED)
    household = HouseholdFactory(program=program, business_area=afghanistan)
    head = IndividualFactory(household=household, unicef_id=searched_hoh.unicef_id)
    payment_list = PaymentListFactory(program_cycle=program.cycles.first(), status=PaymentList.Status.ACCEPTED)
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)
    return payment_list


@pytest.fixture
def plan_of_removed_hoh(afghanistan: BusinessArea, id_search_program: Program) -> PaymentList:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    head = IndividualFactory(household=household, unicef_id="IND-99-0000.0002", is_removed=True)
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)
    return payment_list


@pytest.fixture
def plan_of_pending_hoh(afghanistan: BusinessArea, id_search_program: Program) -> PaymentList:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    head = PendingIndividualFactory(household=household, unicef_id="IND-99-0000.0003")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)
    return payment_list


@pytest.fixture
def plan_with_removed_payment_of_hoh(afghanistan: BusinessArea, id_search_program: Program) -> PaymentList:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    head = IndividualFactory(household=household, unicef_id="IND-99-0000.0004")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head, is_removed=True)
    return payment_list


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_VIEW_LIST], status.HTTP_200_OK),
    ],
)
def test_search_payment_list_by_individual_unicef_id_permissions(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_hoh: PaymentList,
    searched_hoh: Individual,
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=permissions, business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": searched_hoh.unicef_id})

    assert response.status_code == expected_status


def test_search_payment_list_by_hoh_unicef_id_returns_plan_once(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_hoh: PaymentList,
    searched_hoh: Individual,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": searched_hoh.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_two_payments_of_searched_hoh.id)]


@pytest.mark.parametrize(
    "plan_with_searched_id_in_hoh_text_field",
    ["full_name", "given_name", "family_name_latin", "phone_no"],
    indirect=True,
)
def test_search_payment_list_by_individual_unicef_id_ignores_id_in_hoh_name_or_phone(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_hoh: PaymentList,
    searched_hoh: Individual,
    plan_with_searched_id_in_hoh_text_field: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": searched_hoh.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_two_payments_of_searched_hoh.id)]


@pytest.mark.parametrize("truncated_id", ["IND-9", "IND-99-0000", "IND-99-0000.00"])
def test_search_payment_list_by_truncated_individual_unicef_id_returns_nothing(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_searched_id_in_hoh_name: PaymentList,
    truncated_id: str,
    create_user_role_with_permissions: Callable,
) -> None:
    # the head's name contains every truncated id: equality on unicef_id must not fall back to the text search
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": truncated_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []


@pytest.mark.parametrize("value", ["IND-", "IND-Kowal"])
def test_search_payment_list_by_id_prefix_without_digit_searches_hoh_names(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_hoh_named_like_id_prefix: PaymentList,
    value: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": value})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_hoh_named_like_id_prefix.id)]


def test_search_payment_list_by_individual_unicef_id_returns_plans_of_copies_in_all_programs(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_hoh: PaymentList,
    searched_hoh: Individual,
    plan_of_searched_hoh_copy_in_finished_program: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": searched_hoh.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert {r["id"] for r in response.data["results"]} == {
        str(plan_with_two_payments_of_searched_hoh.id),
        str(plan_of_searched_hoh_copy_in_finished_program.id),
    }


def test_search_payment_list_by_individual_unicef_id_with_active_programs_only_returns_active_copy(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_hoh: PaymentList,
    searched_hoh: Individual,
    plan_of_searched_hoh_copy_in_finished_program: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": searched_hoh.unicef_id, "active_programs_only": "true"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_two_payments_of_searched_hoh.id)]


def test_search_payment_list_by_removed_hoh_unicef_id_returns_plan(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_of_removed_hoh: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    # a join over a foreign key ignores the default manager's is_removed filter
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "IND-99-0000.0002"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_of_removed_hoh.id)]


def test_search_payment_list_by_pending_hoh_unicef_id_returns_plan(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_of_pending_hoh: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "IND-99-0000.0003"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_of_pending_hoh.id)]


def test_search_payment_list_by_hoh_unicef_id_returns_plan_with_only_removed_payment_of_hoh(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_removed_payment_of_hoh: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    # the payment_items join ignored Payment's is_removed filter; the ID path keeps that
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "IND-99-0000.0004"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_removed_payment_of_hoh.id)]


def test_search_payment_list_by_individual_unicef_id_query_count_and_no_like_or_distinct(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_hoh: PaymentList,
    searched_hoh: Individual,
    create_user_role_with_permissions: Callable,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    with django_assert_num_queries(13) as captured:
        response = client.get(list_url, {"office_search": searched_hoh.unicef_id})

    assert response.status_code == status.HTTP_200_OK
    assert "LIKE" not in " ".join(q["sql"] for q in captured.captured_queries)
    page_queries = [q["sql"] for q in captured.captured_queries if q["sql"].endswith("LIMIT 50")]
    assert len(page_queries) == 1
    assert "DISTINCT" not in page_queries[0]


@pytest.fixture
def count_url(afghanistan: BusinessArea) -> str:
    return reverse("api:payments:payment-lists-global-count", kwargs={"business_area_slug": afghanistan.slug})


@pytest.fixture
def searched_household(afghanistan: BusinessArea, id_search_program: Program) -> Household:
    return HouseholdFactory(program=id_search_program, business_area=afghanistan, unicef_id="HH-99-0000.0001")


@pytest.fixture
def plan_with_two_payments_of_searched_household(
    id_search_program: Program, searched_household: Household
) -> PaymentList:
    # two payments of one household in one plan: the plan must come back once
    # the constraint allows one non-removed payment of a household per plan; the removed one is the second row
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=searched_household)
    PaymentFactory(parent=payment_list, household=searched_household, is_removed=True)
    return payment_list


@pytest.fixture
def two_plans_with_payment_of_searched_household(
    id_search_program: Program, searched_household: Household
) -> list[PaymentList]:
    payment_lists = PaymentListFactory.create_batch(
        2, program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_lists[0], household=searched_household)
    PaymentFactory(parent=payment_lists[1], household=searched_household)
    return payment_lists


@pytest.fixture
def plan_with_only_removed_payment_of_searched_household(
    id_search_program: Program, searched_household: Household
) -> PaymentList:
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=searched_household, is_removed=True)
    return payment_list


@pytest.fixture
def plan_of_removed_household(afghanistan: BusinessArea, id_search_program: Program) -> PaymentList:
    household = HouseholdFactory(
        program=id_search_program, business_area=afghanistan, unicef_id="HH-99-0000.0002", is_removed=True
    )
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=household)
    return payment_list


@pytest.fixture
def plan_of_searched_household_copy_in_finished_program(
    afghanistan: BusinessArea, searched_household: Household
) -> PaymentList:
    program = ProgramFactory(business_area=afghanistan, status=Program.FINISHED)
    household = HouseholdFactory(program=program, business_area=afghanistan, unicef_id=searched_household.unicef_id)
    payment_list = PaymentListFactory(program_cycle=program.cycles.first(), status=PaymentList.Status.ACCEPTED)
    PaymentFactory(parent=payment_list, household=household)
    return payment_list


@pytest.fixture
def plan_with_searched_payment(id_search_program: Program) -> PaymentList:
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    payment = PaymentFactory(parent=payment_list)
    # the insert trigger overwrites unicef_id, so the fixed value is set afterwards
    Payment.all_objects.filter(pk=payment.pk).update(unicef_id="RCPT-9999-99-0.000.001")
    return payment_list


@pytest.fixture
def plan_with_removed_searched_payment(id_search_program: Program) -> PaymentList:
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    payment = PaymentFactory(parent=payment_list, is_removed=True)
    Payment.all_objects.filter(pk=payment.pk).update(unicef_id="RCPT-9999-99-0.000.001")
    return payment_list


@pytest.fixture
def plan_with_hoh_named_like_grievance_id(afghanistan: BusinessArea, id_search_program: Program) -> PaymentList:
    household = HouseholdFactory(program=id_search_program, business_area=afghanistan)
    head = IndividualFactory(household=household, full_name="x GRV-0000001 x")
    payment_list = PaymentListFactory(
        program_cycle=id_search_program.cycles.first(), status=PaymentList.Status.ACCEPTED
    )
    PaymentFactory(parent=payment_list, household=household, head_of_household=head, collector=head)
    return payment_list


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_VIEW_LIST], status.HTTP_200_OK),
    ],
)
def test_search_payment_list_by_household_unicef_id_permissions(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_household: PaymentList,
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=permissions, business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == expected_status


def test_search_payment_list_by_household_unicef_id_returns_plan_once(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_household: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_two_payments_of_searched_household.id)]


def test_count_payment_lists_by_household_unicef_id_counts_plan_once(
    client: Any,
    count_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_household: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(count_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 1


def test_search_payment_list_by_household_unicef_id_returns_each_plan_of_household_once(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    two_plans_with_payment_of_searched_household: list[PaymentList],
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    assert sorted(r["id"] for r in response.data["results"]) == sorted(
        str(payment_list.id) for payment_list in two_plans_with_payment_of_searched_household
    )


def test_search_payment_list_by_household_unicef_id_returns_plan_with_only_removed_payment_of_household(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_only_removed_payment_of_searched_household: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    # the payment_items join ignored Payment's is_removed filter; the ID path keeps that
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_only_removed_payment_of_searched_household.id)]


def test_search_payment_list_by_removed_household_unicef_id_returns_plan(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_of_removed_household: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    # a join over a foreign key ignores the default manager's is_removed filter
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "HH-99-0000.0002"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_of_removed_household.id)]


def test_search_payment_list_by_household_unicef_id_with_active_programs_only_returns_active_copy(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    two_plans_with_payment_of_searched_household: list[PaymentList],
    plan_of_searched_household_copy_in_finished_program: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "HH-99-0000.0001", "active_programs_only": "true"})

    assert response.status_code == status.HTTP_200_OK
    assert sorted(r["id"] for r in response.data["results"]) == sorted(
        str(payment_list.id) for payment_list in two_plans_with_payment_of_searched_household
    )


@pytest.mark.parametrize("truncated_id", ["HH-99-0000", "HH-99-0000.000"])
def test_search_payment_list_by_truncated_household_unicef_id_returns_nothing(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_household: PaymentList,
    truncated_id: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": truncated_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []


def test_search_payment_list_by_household_unicef_id_query_count_and_no_distinct(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_household: PaymentList,
    create_user_role_with_permissions: Callable,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    with django_assert_num_queries(13) as captured:
        response = client.get(list_url, {"office_search": "HH-99-0000.0001"})

    assert response.status_code == status.HTTP_200_OK
    page_queries = [q["sql"] for q in captured.captured_queries if q["sql"].endswith("LIMIT 50")]
    assert len(page_queries) == 1
    assert "DISTINCT" not in page_queries[0]


@pytest.mark.parametrize(
    ("permissions", "expected_status"),
    [
        ([], status.HTTP_403_FORBIDDEN),
        ([Permissions.PM_VIEW_LIST], status.HTTP_200_OK),
    ],
)
def test_search_payment_list_by_payment_unicef_id_permissions(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_searched_payment: PaymentList,
    permissions: list,
    expected_status: int,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=permissions, business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "RCPT-9999-99-0.000.001"})

    assert response.status_code == expected_status


def test_search_payment_list_by_removed_payment_unicef_id_returns_plan(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_removed_searched_payment: PaymentList,
    create_user_role_with_permissions: Callable,
) -> None:
    # the payment_items join ignored Payment's is_removed filter; the ID path keeps that
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": "RCPT-9999-99-0.000.001"})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_removed_searched_payment.id)]


@pytest.mark.parametrize("truncated_id", ["RCPT-9999-99-0.000", "RCPT-9999-99-0.000.00"])
def test_search_payment_list_by_truncated_payment_unicef_id_returns_nothing(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_searched_payment: PaymentList,
    truncated_id: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": truncated_id})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []


def test_search_payment_list_by_payment_unicef_id_query_count_and_no_distinct(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_searched_payment: PaymentList,
    create_user_role_with_permissions: Callable,
    django_assert_num_queries: Any,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    with django_assert_num_queries(13) as captured:
        response = client.get(list_url, {"office_search": "RCPT-9999-99-0.000.001"})

    assert response.status_code == status.HTTP_200_OK
    page_queries = [q["sql"] for q in captured.captured_queries if q["sql"].endswith("LIMIT 50")]
    assert len(page_queries) == 1
    assert "DISTINCT" not in page_queries[0]


@pytest.mark.parametrize("value", ["hh-99-0000.0001", "Hh-99-0000.0001"])
def test_search_payment_list_by_lowercase_household_unicef_id_returns_plan(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_two_payments_of_searched_household: PaymentList,
    value: str,
    create_user_role_with_permissions: Callable,
) -> None:
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    response = client.get(list_url, {"office_search": value})

    assert response.status_code == status.HTTP_200_OK
    assert [r["id"] for r in response.data["results"]] == [str(plan_with_two_payments_of_searched_household.id)]


@pytest.mark.parametrize("value", ["GRV-0000001", "grv-0000001"])
def test_search_payment_list_by_grievance_unicef_id_returns_nothing_without_text_search(
    client: Any,
    list_url: str,
    user: Any,
    afghanistan: BusinessArea,
    plan_with_hoh_named_like_grievance_id: PaymentList,
    value: str,
    create_user_role_with_permissions: Callable,
) -> None:
    # payment lists have no GRV- handler; the head's name contains the ID, so a text search would match
    create_user_role_with_permissions(
        user=user, permissions=[Permissions.PM_VIEW_LIST], business_area=afghanistan, whole_business_area_access=True
    )

    with CaptureQueriesContext(connection) as captured:
        response = client.get(list_url, {"office_search": value})

    assert response.status_code == status.HTTP_200_OK
    assert response.data["results"] == []
    assert "LIKE" not in " ".join(q["sql"] for q in captured.captured_queries)

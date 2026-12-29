from typing import Any

import pytest
from rest_framework.exceptions import ValidationError

from extras.test_utils.factories import (
    BusinessAreaFactory,
    HouseholdFactory,
    IndividualFactory,
    IndividualRoleInHouseholdFactory,
    ProgramFactory,
    UserFactory,
)
from hope.apps.grievance.services.reassign_roles_services import reassign_roles_on_disable_individual_service
from hope.apps.household.const import HEAD, ROLE_ALTERNATE, ROLE_PRIMARY
from hope.models import HdeIndividualChange, Household, Individual, IndividualRoleInHousehold

pytestmark = pytest.mark.django_db


@pytest.fixture
def base_context() -> dict[str, Any]:
    business_area = BusinessAreaFactory(slug="afghanistan")
    program = ProgramFactory(name="Test program ONE", business_area=business_area)
    user = UserFactory()

    household = HouseholdFactory(
        program=program,
        business_area=business_area,
        create_role=False,
    )
    primary_collector_individual = household.head_of_household
    primary_role = IndividualRoleInHouseholdFactory(
        household=household,
        individual=primary_collector_individual,
        role=ROLE_PRIMARY,
    )

    alternate_collector_individual = IndividualFactory(
        household=household,
        program=program,
        business_area=business_area,
        registration_data_import=household.registration_data_import,
    )
    alternate_role = IndividualRoleInHouseholdFactory(
        household=household,
        individual=alternate_collector_individual,
        role=ROLE_ALTERNATE,
    )

    no_role_individual = IndividualFactory(
        household=household,
        program=program,
        business_area=business_area,
        registration_data_import=household.registration_data_import,
    )

    return {
        "business_area": business_area,
        "program": program,
        "user": user,
        "household": household,
        "primary_collector_individual": primary_collector_individual,
        "primary_role": primary_role,
        "alternate_collector_individual": alternate_collector_individual,
        "alternate_role": alternate_role,
        "no_role_individual": no_role_individual,
    }


def test_reassign_role_to_another_individual(base_context: dict[str, Any]) -> None:
    household = base_context["household"]
    program = base_context["program"]
    business_area = base_context["business_area"]
    individual = IndividualFactory(
        household=household,
        program=program,
        business_area=business_area,
        registration_data_import=household.registration_data_import,
    )

    role_reassign_data = {
        "HEAD": {
            "role": "HEAD",
            "household": household.id,
            "individual": individual.id,
        },
        str(base_context["primary_role"].id): {
            "role": "PRIMARY",
            "household": household.id,
            "individual": individual.id,
        },
    }

    reassign_roles_on_disable_individual_service(
        base_context["primary_collector_individual"],
        role_reassign_data,
        base_context["user"],
        program,
    )

    individual.refresh_from_db()
    household.refresh_from_db()
    assert household.head_of_household == individual
    assert individual.relationship == HEAD
    role = IndividualRoleInHousehold.objects.get(household=household, individual=individual).role
    assert role == ROLE_PRIMARY


def test_reassign_alternate_role_to_primary_collector(base_context: dict[str, Any]) -> None:
    household = base_context["household"]
    role_reassign_data = {
        str(base_context["alternate_role"].id): {
            "role": "ALTERNATE",
            "household": household.id,
            "individual": base_context["primary_collector_individual"].id,
        },
    }

    with pytest.raises(ValidationError, match="Cannot reassign the role"):
        reassign_roles_on_disable_individual_service(
            base_context["alternate_collector_individual"],
            role_reassign_data,
            base_context["user"],
            base_context["program"],
        )


def test_reassign_alternate_role(base_context: dict[str, Any]) -> None:
    household = base_context["household"]
    program = base_context["program"]
    business_area = base_context["business_area"]
    individual = IndividualFactory(
        household=household,
        program=program,
        business_area=business_area,
        registration_data_import=household.registration_data_import,
    )

    role_reassign_data = {
        str(base_context["alternate_role"].id): {
            "role": "ALTERNATE",
            "household": household.id,
            "individual": individual.id,
        },
    }
    reassign_roles_on_disable_individual_service(
        base_context["alternate_collector_individual"],
        role_reassign_data,
        base_context["user"],
        program,
    )
    role = IndividualRoleInHousehold.objects.get(household=household, individual=individual).role
    assert role == ROLE_ALTERNATE


def test_reassign_primary_role_to_current_alternate_collector(base_context: dict[str, Any]) -> None:
    household = base_context["household"]
    household.head_of_household = base_context["no_role_individual"]
    household.save(update_fields=["head_of_household"])

    role_reassign_data = {
        str(base_context["primary_role"].id): {
            "role": "PRIMARY",
            "household": household.id,
            "individual": base_context["alternate_collector_individual"].id,
        },
    }

    reassign_roles_on_disable_individual_service(
        base_context["primary_collector_individual"],
        role_reassign_data,
        base_context["user"],
        base_context["program"],
    )

    role = IndividualRoleInHousehold.objects.get(
        household=household,
        individual=base_context["alternate_collector_individual"],
    ).role
    assert role == ROLE_PRIMARY

    previous_role = IndividualRoleInHousehold.objects.filter(household=household, role=ROLE_ALTERNATE).first()
    assert previous_role is None


def test_reassign_alternate_role_to_individual_with_primary_role_in_another_household(
    base_context: dict[str, Any],
) -> None:
    program = base_context["program"]
    business_area = base_context["business_area"]
    household = base_context["household"]
    external_household = HouseholdFactory(
        program=program,
        business_area=business_area,
        create_role=False,
    )
    IndividualRoleInHouseholdFactory(
        household=external_household,
        individual=base_context["no_role_individual"],
        role=ROLE_PRIMARY,
    )

    role_reassign_data = {
        str(base_context["alternate_role"].id): {
            "role": "ALTERNATE",
            "household": household.id,
            "individual": base_context["no_role_individual"].id,
        },
    }

    reassign_roles_on_disable_individual_service(
        base_context["alternate_collector_individual"],
        role_reassign_data,
        base_context["user"],
        program,
    )

    role = IndividualRoleInHousehold.objects.get(
        household=household,
        individual=base_context["no_role_individual"],
    ).role
    assert role == ROLE_ALTERNATE

    external_role = IndividualRoleInHousehold.objects.get(
        household=external_household,
        individual=base_context["no_role_individual"],
    ).role
    assert external_role == ROLE_PRIMARY


@pytest.fixture
def household_in_hde(base_context: dict[str, Any]) -> Household:
    for key, country_workspace_id in (
        ("primary_collector_individual", "cw-old-head"),
        ("alternate_collector_individual", "cw-other-member"),
        ("no_role_individual", "cw-new-head"),
    ):
        base_context[key].country_workspace_id = country_workspace_id
        base_context[key].save(update_fields=["country_workspace_id"])
    return base_context["household"]


def test_reassign_head_on_disable_individual_stores_updates_for_hde_for_whole_household(
    base_context: dict[str, Any], household_in_hde: Household
) -> None:
    new_head = base_context["no_role_individual"]
    role_reassign_data = {
        HEAD: {"role": HEAD, "household": household_in_hde.id, "individual": new_head.id},
        ROLE_PRIMARY: {"role": ROLE_PRIMARY, "household": household_in_hde.id, "individual": new_head.id},
    }

    reassign_roles_on_disable_individual_service(
        base_context["primary_collector_individual"],
        role_reassign_data,
        base_context["user"],
        base_context["program"],
    )

    new_head.refresh_from_db()
    assert new_head.relationship == HEAD
    assert sorted(HdeIndividualChange.objects.values_list("program", "country_workspace_id", "operation")) == [
        (household_in_hde.program_id, "cw-new-head", "upsert"),
        (household_in_hde.program_id, "cw-old-head", "upsert"),
        (household_in_hde.program_id, "cw-other-member", "upsert"),
    ]


def test_reassign_only_collector_on_disable_individual_stores_nothing_for_hde(
    base_context: dict[str, Any], household_in_hde: Household
) -> None:
    new_collector = base_context["no_role_individual"]
    role_reassign_data = {
        ROLE_ALTERNATE: {"role": ROLE_ALTERNATE, "household": household_in_hde.id, "individual": new_collector.id}
    }

    reassign_roles_on_disable_individual_service(
        base_context["alternate_collector_individual"],
        role_reassign_data,
        base_context["user"],
        base_context["program"],
    )

    assert household_in_hde.individuals_and_roles.get(role=ROLE_ALTERNATE).individual == new_collector
    assert not HdeIndividualChange.objects.exists()


@pytest.fixture
def individual_in_other_household(base_context: dict[str, Any]) -> Individual:
    other_household = HouseholdFactory(program=base_context["program"], business_area=base_context["business_area"])
    return IndividualFactory(
        household=other_household,
        program=base_context["program"],
        business_area=base_context["business_area"],
        registration_data_import=other_household.registration_data_import,
        country_workspace_id="cw-outside-head",
    )


def test_reassign_head_to_individual_from_other_household_stores_their_update_for_hde(
    base_context: dict[str, Any], household_in_hde: Household, individual_in_other_household: Individual
) -> None:
    # The API accepts a head from another household, although the UI does not offer one.
    role_reassign_data = {
        HEAD: {"role": HEAD, "household": household_in_hde.id, "individual": individual_in_other_household.id},
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "household": household_in_hde.id,
            "individual": individual_in_other_household.id,
        },
    }

    reassign_roles_on_disable_individual_service(
        base_context["primary_collector_individual"],
        role_reassign_data,
        base_context["user"],
        base_context["program"],
    )

    individual_in_other_household.refresh_from_db()
    assert individual_in_other_household.relationship == HEAD
    assert sorted(HdeIndividualChange.objects.values_list("country_workspace_id", flat=True)) == [
        "cw-new-head",
        "cw-old-head",
        "cw-other-member",
        "cw-outside-head",
    ]

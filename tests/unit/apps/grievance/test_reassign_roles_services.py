from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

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
from hope.apps.grievance.services.reassign_roles_services import (
    _validate_role_reassignment,
    reassign_roles_on_marking_as_duplicate_individual_service,
)
from hope.apps.household.const import HEAD, RELATIONSHIP_UNKNOWN, ROLE_ALTERNATE, ROLE_PRIMARY
from hope.models import HdeIndividualChange, Household, Individual, IndividualRoleInHousehold

pytestmark = pytest.mark.django_db


@pytest.fixture
def base_context() -> dict[str, Any]:
    business_area = BusinessAreaFactory(slug="afghanistan")
    program_one = ProgramFactory(name="Test program ONE", business_area=business_area)
    household = HouseholdFactory(
        program=program_one,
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
        program=program_one,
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
        program=program_one,
        business_area=business_area,
        registration_data_import=household.registration_data_import,
    )
    user = UserFactory()

    return {
        "business_area": business_area,
        "program_one": program_one,
        "household": household,
        "primary_collector_individual": primary_collector_individual,
        "primary_role": primary_role,
        "alternate_collector_individual": alternate_collector_individual,
        "alternate_role": alternate_role,
        "no_role_individual": no_role_individual,
        "user": user,
    }


@pytest.fixture
def program_two(base_context: dict[str, Any]):
    return ProgramFactory(name="Test program TWO", business_area=base_context["business_area"])


@pytest.fixture
def alternate_collector_of_household_without_primary(base_context: dict[str, Any]) -> Individual:
    household = HouseholdFactory(
        program=base_context["program_one"],
        business_area=base_context["business_area"],
        create_role=False,
    )
    alternate_collector = IndividualFactory(
        household=household,
        program=base_context["program_one"],
        business_area=base_context["business_area"],
        registration_data_import=household.registration_data_import,
    )
    IndividualRoleInHouseholdFactory(household=household, individual=alternate_collector, role=ROLE_ALTERNATE)
    return alternate_collector


@pytest.fixture
def housemate_sorted_before_head(base_context: dict[str, Any]) -> Individual:
    return IndividualFactory(
        id=UUID("00000000-0000-0000-0000-000000000001"),
        household=base_context["household"],
        program=base_context["program_one"],
        business_area=base_context["business_area"],
        registration_data_import=base_context["household"].registration_data_import,
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service(base_context: dict[str, Any]) -> None:
    duplicated_individuals = Individual.objects.filter(id=base_context["primary_collector_individual"].id)
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    reassign_roles_on_marking_as_duplicate_individual_service(
        role_reassign_data,
        base_context["user"],
        duplicated_individuals,
    )
    assert (
        IndividualRoleInHousehold.objects.filter(
            household=base_context["household"],
            individual=base_context["no_role_individual"],
            role=ROLE_PRIMARY,
        ).count()
        == 1
    )
    assert (
        IndividualRoleInHousehold.objects.filter(
            household=base_context["household"],
            individual=base_context["primary_collector_individual"],
            role=ROLE_PRIMARY,
        ).count()
        == 0
    )
    base_context["household"].refresh_from_db()
    assert base_context["household"].head_of_household == base_context["no_role_individual"]

    base_context["primary_collector_individual"].refresh_from_db()
    assert base_context["primary_collector_individual"].relationship == RELATIONSHIP_UNKNOWN

    base_context["alternate_collector_individual"].refresh_from_db()
    assert base_context["alternate_collector_individual"].relationship == RELATIONSHIP_UNKNOWN


def test_reassign_roles_on_marking_as_duplicate_individual_service_wrong_program(
    base_context: dict[str, Any],
    program_two,
) -> None:
    base_context["no_role_individual"].program = program_two
    base_context["no_role_individual"].save(update_fields=["program"])
    duplicated_individuals = Individual.objects.filter(id=base_context["primary_collector_individual"].id)
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert str(error.value.detail[0]) == "A role can only be reassigned to an individual from the same programme."


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_without_duplicate(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.none()
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }

    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert (
        str(error.value.detail[0])
        == f"The role of individual {base_context['primary_collector_individual'].unicef_id} cannot be reassigned: "
        "they are not marked as duplicate."
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_new_individual_is_duplicate(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.filter(
        id__in=[
            base_context["no_role_individual"].id,
            base_context["primary_collector_individual"].id,
        ]
    )
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }

    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert (
        str(error.value.detail[0])
        == f"Individual {base_context['no_role_individual'].unicef_id} cannot be given a role because "
        "they are marked as duplicate."
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_from_alternate_to_primary(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.filter(id__in=[base_context["primary_collector_individual"].id])
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["alternate_collector_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }

    reassign_roles_on_marking_as_duplicate_individual_service(
        role_reassign_data,
        base_context["user"],
        duplicated_individuals,
    )
    assert (
        IndividualRoleInHousehold.objects.filter(
            household=base_context["household"],
            individual=base_context["alternate_collector_individual"],
            role=ROLE_PRIMARY,
        ).count()
        == 1
    )
    assert (
        IndividualRoleInHousehold.objects.filter(
            household=base_context["household"],
            individual=base_context["alternate_collector_individual"],
        ).count()
        == 1
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_from_primary_to_alternate(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.filter(id__in=[base_context["alternate_collector_individual"].id])
    role_reassign_data = {
        ROLE_ALTERNATE: {
            "role": ROLE_ALTERNATE,
            "new_individual": str(base_context["primary_collector_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["alternate_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }

    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert str(error.value.detail[0]) == "Cannot reassign the role. Selected individual has primary collector role."


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_wrong_role(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.filter(id__in=[base_context["primary_collector_individual"].id])
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": "WRONG_ROLE",
            "new_individual": str(base_context["alternate_collector_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert str(error.value.detail[0]) == "Invalid role name"


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_from_wrong_person(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.filter(id__in=[base_context["alternate_collector_individual"].id])
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["primary_collector_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["alternate_collector_individual"].id),
        },
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert (
        str(error.value.detail[0])
        == f"Individual {base_context['alternate_collector_individual'].unicef_id} is not the primary collector "
        f"of household {base_context['household'].unicef_id}."
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_hoh_not_reassigned(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.filter(id__in=[base_context["primary_collector_individual"].id])
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["alternate_collector_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert (
        str(error.value.detail[0])
        == f"Individual {base_context['primary_collector_individual'].unicef_id} is the head of household "
        f"{base_context['household'].unicef_id}. Choose a new head of household before marking them as duplicate."
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_hoh_and_housemate_duplicated_names_hoh(
    base_context: dict[str, Any],
    housemate_sorted_before_head: Individual,
) -> None:
    duplicated_individuals = Individual.objects.filter(
        id__in=[base_context["primary_collector_individual"].id, housemate_sorted_before_head.id]
    )
    role_reassign_data = {
        ROLE_PRIMARY: {
            "role": ROLE_PRIMARY,
            "new_individual": str(base_context["alternate_collector_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert (
        str(error.value.detail[0])
        == f"Individual {base_context['primary_collector_individual'].unicef_id} is the head of household "
        f"{base_context['household'].unicef_id}. Choose a new head of household before marking them as duplicate."
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_primary_not_reassigned(
    base_context: dict[str, Any],
) -> None:
    duplicated_individuals = Individual.objects.filter(id__in=[base_context["primary_collector_individual"].id])
    role_reassign_data = {
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            role_reassign_data,
            base_context["user"],
            duplicated_individuals,
        )
    assert (
        str(error.value.detail[0])
        == f"Individual {base_context['primary_collector_individual'].unicef_id} is the primary collector of household "
        f"{base_context['household'].unicef_id}. Choose a new primary collector before marking them as duplicate."
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_household_without_primary_collector(
    base_context: dict[str, Any],
    alternate_collector_of_household_without_primary: Individual,
) -> None:
    duplicated_individuals = Individual.objects.filter(id=alternate_collector_of_household_without_primary.id)

    with pytest.raises(ValidationError) as error:
        reassign_roles_on_marking_as_duplicate_individual_service(
            {},
            base_context["user"],
            duplicated_individuals,
        )

    assert (
        str(error.value.detail[0])
        == f"Household {alternate_collector_of_household_without_primary.household.unicef_id} has no primary collector."
    )


def test_reassign_roles_on_marking_as_duplicate_individual_service_reassign_primary_hh_withdrawn(
    base_context: dict[str, Any],
) -> None:
    base_context["household"].withdrawn = True
    base_context["household"].save(update_fields=["withdrawn"])
    duplicated_individuals = Individual.objects.filter(id__in=[base_context["primary_collector_individual"].id])
    role_reassign_data = {
        str(base_context["primary_collector_individual"].id): {
            "role": "HEAD",
            "new_individual": str(base_context["no_role_individual"].id),
            "household": str(base_context["household"].id),
            "individual": str(base_context["primary_collector_individual"].id),
        },
    }
    reassign_roles_on_marking_as_duplicate_individual_service(
        role_reassign_data,
        base_context["user"],
        duplicated_individuals,
    )
    assert (
        IndividualRoleInHousehold.objects.filter(individual=base_context["primary_collector_individual"]).count() == 1
    )


# ============================================================================
# _validate_role_reassignment unit tests (mock-based, no DB needed)
# ============================================================================


def test_validate_role_reassignment_raises_when_programs_differ():
    new_individual = MagicMock()
    new_individual.program = MagicMock()
    individual_which_loses_role = MagicMock()
    individual_which_loses_role.program = MagicMock()

    with pytest.raises(
        ValidationError, match="A role can only be reassigned to an individual from the same programme."
    ):
        _validate_role_reassignment([], ROLE_PRIMARY, new_individual, individual_which_loses_role)


def test_validate_role_reassignment_raises_when_loser_not_in_duplicated_ids():
    program = MagicMock()
    new_individual = MagicMock()
    new_individual.program = program
    new_individual.id = "new-id"
    individual_which_loses_role = MagicMock()
    individual_which_loses_role.program = program
    individual_which_loses_role.id = "loser-id"
    individual_which_loses_role.unicef_id = "IND-001"

    with pytest.raises(ValidationError, match="they are not marked as duplicate"):
        _validate_role_reassignment(["other-id"], ROLE_PRIMARY, new_individual, individual_which_loses_role)


def test_validate_role_reassignment_raises_when_new_individual_in_duplicated_ids():
    program = MagicMock()
    new_individual = MagicMock()
    new_individual.program = program
    new_individual.id = "new-id"
    new_individual.unicef_id = "IND-002"
    individual_which_loses_role = MagicMock()
    individual_which_loses_role.program = program
    individual_which_loses_role.id = "loser-id"
    individual_which_loses_role.unicef_id = "IND-001"

    with pytest.raises(ValidationError, match="they are marked as duplicate"):
        _validate_role_reassignment(["loser-id", "new-id"], ROLE_PRIMARY, new_individual, individual_which_loses_role)


def test_validate_role_reassignment_passes_when_all_conditions_met():
    program = MagicMock()
    new_individual = MagicMock()
    new_individual.program = program
    new_individual.id = "new-id"
    individual_which_loses_role = MagicMock()
    individual_which_loses_role.program = program
    individual_which_loses_role.id = "loser-id"

    # Should not raise
    _validate_role_reassignment(["loser-id"], ROLE_PRIMARY, new_individual, individual_which_loses_role)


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


def test_reassign_head_on_marking_as_duplicate_stores_updates_for_hde_for_whole_household(
    base_context: dict[str, Any], household_in_hde: Household
) -> None:
    old_head = base_context["primary_collector_individual"]
    new_head = base_context["no_role_individual"]
    reassignment = {
        "new_individual": str(new_head.id),
        "household": str(household_in_hde.id),
        "individual": str(old_head.id),
    }
    role_reassign_data = {
        HEAD: {"role": HEAD, **reassignment},
        ROLE_PRIMARY: {"role": ROLE_PRIMARY, **reassignment},
    }

    reassign_roles_on_marking_as_duplicate_individual_service(
        role_reassign_data, base_context["user"], Individual.objects.filter(id=old_head.id)
    )

    new_head.refresh_from_db()
    assert new_head.relationship == HEAD
    assert sorted(HdeIndividualChange.objects.values_list("program", "country_workspace_id", "operation")) == [
        (household_in_hde.program_id, "cw-new-head", "upsert"),
        (household_in_hde.program_id, "cw-old-head", "upsert"),
        (household_in_hde.program_id, "cw-other-member", "upsert"),
    ]


def test_reassign_only_collector_on_marking_as_duplicate_stores_nothing_for_hde(
    base_context: dict[str, Any], household_in_hde: Household
) -> None:
    old_collector = base_context["alternate_collector_individual"]
    new_collector = base_context["no_role_individual"]
    role_reassign_data = {
        ROLE_ALTERNATE: {
            "role": ROLE_ALTERNATE,
            "new_individual": str(new_collector.id),
            "household": str(household_in_hde.id),
            "individual": str(old_collector.id),
        }
    }

    reassign_roles_on_marking_as_duplicate_individual_service(
        role_reassign_data, base_context["user"], Individual.objects.filter(id=old_collector.id)
    )

    assert household_in_hde.individuals_and_roles.get(role=ROLE_ALTERNATE).individual == new_collector
    assert not HdeIndividualChange.objects.exists()

import pytest

from extras.test_utils.factories import BusinessAreaFactory, HouseholdFactory, ProgramFactory
from hope.apps.core.management.commands.demo_data.household import generate_implementing_partners
from hope.models import BusinessArea, Household, Program

pytestmark = pytest.mark.django_db


@pytest.fixture
def afghanistan() -> BusinessArea:
    return BusinessAreaFactory(slug="afghanistan", name="Afghanistan")


@pytest.fixture
def program(afghanistan: BusinessArea) -> Program:
    return ProgramFactory(business_area=afghanistan)


@pytest.fixture
def afghanistan_households(afghanistan: BusinessArea, program: Program) -> list[Household]:
    return HouseholdFactory.create_batch(5, business_area=afghanistan, program=program)


@pytest.fixture
def household_outside_afghanistan() -> Household:
    business_area = BusinessAreaFactory(slug="croatia", name="Croatia")
    return HouseholdFactory(business_area=business_area, program=ProgramFactory(business_area=business_area))


def test_generate_implementing_partners_cycles_partner_names_over_afghanistan_households(
    afghanistan_households: list[Household],
) -> None:
    generate_implementing_partners()

    assert list(
        Household.objects.filter(business_area__slug="afghanistan")
        .order_by("created_at", "pk")
        .values_list("org_name_enumerator", flat=True)
    ) == ["Plan International", "CARE", "World Vision", "Plan International", "CARE"]


def test_generate_implementing_partners_leaves_other_business_areas_unchanged(
    afghanistan_households: list[Household], household_outside_afghanistan: Household
) -> None:
    generate_implementing_partners()

    assert Household.objects.get(pk=household_outside_afghanistan.pk).org_name_enumerator == ""

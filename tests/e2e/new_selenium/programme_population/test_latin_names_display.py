import pytest

from e2e.new_selenium.programme_population.conftest import label
from extras.test_utils.factories import HouseholdFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BusinessArea, Household, Program

pytestmark = pytest.mark.django_db()


@pytest.fixture
def household_with_cyrillic_head(program: Program, business_area: BusinessArea) -> Household:
    household = HouseholdFactory(business_area=business_area, program=program)
    head = household.head_of_household
    head.given_name = "Олександр"
    head.middle_name = "Іванович"
    head.family_name = "Шевченко"
    head.full_name = "Олександр Іванович Шевченко"
    head.given_name_latin = "Oleksandr"
    head.middle_name_latin = "Ivanovych"
    head.family_name_latin = "Shevchenko"
    head.full_name_latin = "Oleksandr Ivanovych Shevchenko"
    head.save()
    return household


def test_individual_details_show_names_with_latin_twins(
    login: HopeTestBrowser,
    program: Program,
    household_with_cyrillic_head: Household,
) -> None:
    head = household_with_cyrillic_head.head_of_household
    login.open(f"/{program.business_area.slug}/programs/{program.code}/population/individuals/{head.pk}")

    login.assert_exact_text("Олександр Іванович Шевченко\nOleksandr Ivanovych Shevchenko", label("Full Name"))
    login.assert_exact_text("Олександр\nOleksandr", label("Given Name"))
    login.assert_exact_text("Шевченко\nShevchenko", label("Family Name"))


def test_household_details_show_head_name_with_latin_twin(
    login: HopeTestBrowser,
    program: Program,
    household_with_cyrillic_head: Household,
) -> None:
    login.open(
        f"/{program.business_area.slug}/programs/{program.code}/population/household/{household_with_cyrillic_head.pk}"
    )

    login.assert_exact_text(
        "Олександр Іванович Шевченко\nOleksandr Ivanovych Shevchenko",
        label(f"Head of {program.beneficiary_group.group_label}"),
    )
    login.assert_exact_text(
        "Олександр Іванович Шевченко\nOleksandr Ivanovych Shevchenko",
        'tr[data-cy="household-members-row"] td:nth-child(2)',
    )
    login.assert_exact_text(
        "Олександр Іванович Шевченко\nOleksandr Ivanovych Shevchenko", 'tr[data-cy="collectors-row"] td:nth-child(2)'
    )


def test_individuals_list_shows_names_with_latin_twins(
    login: HopeTestBrowser,
    program: Program,
    household_with_cyrillic_head: Household,
) -> None:
    login.open(f"/{program.business_area.slug}/programs/{program.code}/population/individuals")

    login.assert_exact_text(
        "Олександр Іванович Шевченко\nOleksandr Ivanovych Shevchenko",
        'tr[data-cy="individual-table-row"] td:nth-child(3)',
    )

import pytest

from extras.test_utils.factories import HouseholdFactory, IndividualFactory, ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BusinessArea, Household, Individual, Program

pytestmark = pytest.mark.django_db()


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area)


@pytest.fixture
def household(business_area: BusinessArea, program: Program) -> Household:
    return HouseholdFactory(business_area=business_area, program=program)


@pytest.fixture
def individual(business_area: BusinessArea, program: Program, household: Household) -> Individual:
    return IndividualFactory(business_area=business_area, program=program, household=household)


def search(browser: HopeTestBrowser, search_for: str, value: str) -> None:
    browser.wait_for_element_clickable('a[data-cy="nav-Country Search"]').click()
    browser.assert_exact_text("Country Search", 'h5[data-cy="page-header-title"]')
    browser.click("#search-for")
    browser.wait_for_element_visible(f'ul[role="listbox"] li[data-value="{search_for}"]').click()
    browser.wait_for_element_absent('ul[role="listbox"]')
    browser.type('div[data-cy="office-filters-search"] input', value)
    browser.click('button[data-cy="button-filters-apply"]')


@pytest.mark.parametrize(
    ("beneficiary_fixture", "search_for", "programme_column"),
    [
        pytest.param("household", "HH", 2, id="household"),
        pytest.param("individual", "IND", 3, id="individual"),
    ],
)
def test_country_search_finds_beneficiary_by_id(
    request: pytest.FixtureRequest,
    program: Program,
    login: HopeTestBrowser,
    beneficiary_fixture: str,
    search_for: str,
    programme_column: int,
) -> None:
    beneficiary = request.getfixturevalue(beneficiary_fixture)

    search(login, search_for, beneficiary.unicef_id)

    login.assert_exact_text(beneficiary.unicef_id, 'div[data-cy="page-details-container"] tbody td:nth-child(1)')
    login.assert_exact_text(
        program.name, f'div[data-cy="page-details-container"] tbody td:nth-child({programme_column})'
    )


def test_country_search_shows_no_results_for_unknown_id(household: Household, login: HopeTestBrowser) -> None:
    search(login, "HH", "HH-00-0000.0000")

    # The message has no element of its own (an empty <h6> precedes it), and it is prose: a substring match is enough.
    login.assert_text(
        "No results found. Please adjust your search criteria and try again.",
        'div[data-cy="page-details-container"]',
    )

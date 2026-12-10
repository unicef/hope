import pytest

from e2e.new_selenium.accountability.conftest import (
    PROGRAM_NAME,
    assert_exact_texts,
    open_accountability_page,
)
from extras.test_utils.factories import SurveyFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import Household, PaymentPlan, Program, Survey, User

pytestmark = pytest.mark.django_db()

SURVEY_TITLE = "Test survey"


@pytest.fixture
def survey(program: Program, target_population: PaymentPlan, author: User, household: Household) -> Survey:
    survey = SurveyFactory(
        title=SURVEY_TITLE,
        category=Survey.CATEGORY_MANUAL,
        business_area=program.business_area,
        program=program,
        payment_plan=target_population,
        created_by=author,
        number_of_recipients=1,
    )
    survey.recipients.add(household)
    return survey


def test_surveys_list_shows_survey(survey: Survey, program: Program, login: HopeTestBrowser) -> None:
    open_accountability_page(login, program, "Surveys")

    login.assert_exact_text("NEW SURVEY", 'button[data-cy="button-new-survey"]')
    assert_exact_texts(
        login,
        {
            'div[data-cy="filters-search"]': "Search",
            'div[data-cy="filters-target-population-autocomplete"]': "Target Population",
            'div[data-cy="Target Population-input"]': "Target Population",
            'div[data-cy="filters-created-by-autocomplete"]': "Created by",
            'div[data-cy="Created by-input"]': "Created by",
            'div[data-cy="filters-creation-date-from"]': "From",
            'div[data-cy="filters-creation-date-to"]': "To",
            'button[data-cy="button-filters-clear"]': "CLEAR",
            'button[data-cy="button-filters-apply"]': "APPLY",
        },
    )
    login.assert_exact_text("Surveys List", 'h6[data-cy="table-title"]')
    # "sorted descending" is the screen-reader label of the sorted column.
    login.assert_exact_text(
        "Survey ID\nSurvey Title\nCategory\nNumber of Recipients\nCreated by\nCreation Date\nsorted descending",
        "thead tr",
    )
    login.assert_exact_text(survey.unicef_id, 'tr[role="checkbox"] td:nth-child(1)')
    login.assert_exact_text(SURVEY_TITLE, 'tr[role="checkbox"] td:nth-child(2)')
    login.assert_exact_text("Alice Author", 'tr[role="checkbox"] td:nth-child(5)')
    assert len(login.find_elements('tr[role="checkbox"]')) == 1
    login.assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')


def test_survey_details_shows_survey_and_recipient(
    survey: Survey, household: Household, program: Program, login: HopeTestBrowser
) -> None:
    open_accountability_page(login, program, "Surveys")

    login.click('tr[role="checkbox"]')

    login.assert_exact_text(survey.unicef_id, 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("Survey with manual process", 'div[data-cy="label-Category"]')
    login.assert_exact_text(SURVEY_TITLE, 'div[data-cy="label-Survey Title"]')
    login.assert_exact_text("Alice Author", 'div[data-cy="label-Created By"]')
    login.assert_exact_text(survey.created_at.strftime("%-d %b %Y"), 'div[data-cy="label-Date Created"]')
    login.assert_exact_text(PROGRAM_NAME, 'div[data-cy="label-Programme"]')
    login.assert_exact_text(
        "Items Group ID\nStatus\nHead of Items Group\nItems Group Size\nAdministrative Level 2\nResidence Status\n"
        "Registration Date",
        "thead tr",
    )
    login.assert_exact_text(household.unicef_id, 'tr[role="checkbox"] td:nth-child(1)')
    assert len(login.find_elements('tr[role="checkbox"]')) == 1
    login.assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')

from collections.abc import Callable

import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, Feedback, Household, Individual, Program

from .conftest import DRAFT_FEEDBACK_PROGRAM_NAME, FEEDBACK_HEAD_NAME, FEEDBACK_PROGRAM_NAME

pytestmark = pytest.mark.django_db()

PAGE_TITLE = 'h5[data-cy="page-header-title"]'
ROWS = 'tr[role="checkbox"]'
TABLE_ROW = 'tr[data-cy="table-row"]'
NEXT = 'button[data-cy="button-submit"]'
MAIN_CONTENT = 'div[data-cy="main-content"]'
CONSENT = '[data-cy="input-consent"]'
DESCRIPTION = 'textarea[data-cy="input-description"]'
LABEL_CATEGORY = 'div[data-cy="label-Category"]'
LABEL_ISSUE_TYPE = 'div[data-cy="label-Issue Type"]'
# All Programmes pages use the default beneficiary group labels.
LABEL_HOUSEHOLD_ID = 'div[data-cy="label-Group ID"]'
LABEL_PROGRAMME = 'div[data-cy="label-Programme"]'
LABEL_DESCRIPTION = 'div[data-cy="label-Description"]'
LIST_FILTERS = {
    'div[data-cy="filters-search"]': "Search",
    'div[data-cy="Created by-input"]': "Created by",
    'div[data-cy="filters-creation-date-from"]': "From",
    'div[data-cy="filters-creation-date-to"]': "To",
    'button[data-cy="button-filters-clear"]': "CLEAR",
    'button[data-cy="button-filters-apply"]': "APPLY",
}
LIST_COLUMNS = {
    "thead th:nth-child(1)": "Feedback ID",
    "thead th:nth-child(2)": "Issue Type",
    "thead th:nth-child(3)": "Group ID",
    "thead th:nth-child(4)": "Linked Grievance",
    "thead th:nth-child(5)": "Created by",
    "thead th:nth-child(6)": "Creation Date",
    "thead th:nth-child(7)": "Programme",
}


def feedback_list_url(business_area: BusinessArea) -> str:
    return f"/{business_area.slug}/programs/all/grievance/feedback"


def row_with(text: str) -> str:
    return f'//tr[@role="checkbox"][contains(., "{text}")]'


def assert_texts(browser: HopeTestBrowser, expected: dict[str, str]) -> None:
    for selector, text in expected.items():
        browser.assert_text(text, selector)


def open_feedback(browser: HopeTestBrowser, feedback: Feedback) -> None:
    browser.open(feedback_list_url(feedback.business_area))
    browser.click(row_with(feedback.unicef_id), by="xpath")
    browser.wait_for_text(f"Feedback ID: {feedback.unicef_id}", PAGE_TITLE)


def start_new_feedback(browser: HopeTestBrowser, business_area: BusinessArea, issue_type: str) -> None:
    browser.open(feedback_list_url(business_area))
    browser.click('a[data-cy="button-submit-new-feedback"]')
    browser.wait_for_text("New Feedback", PAGE_TITLE)
    browser.select_dropdown_option("issueType", issue_type)
    browser.click(NEXT)
    browser.wait_for_element_visible('button[data-cy="look-up-household"]')


def confirm_consent_and_describe(browser: HopeTestBrowser, description: str) -> None:
    browser.click(NEXT)
    browser.check_checkbox(CONSENT)
    browser.click(NEXT)
    browser.assert_text("Feedback", LABEL_CATEGORY)
    browser.type(DESCRIPTION, description)
    browser.click(NEXT)


def pick_household(browser: HopeTestBrowser, household: Household) -> None:
    browser.click(f'//tr[@data-cy="household-table-row"][contains(., "{household.unicef_id}")]', by="xpath")


def pick_member(browser: HopeTestBrowser, individual: Individual) -> None:
    browser.click('button[data-cy="look-up-individual"]')
    browser.click(f'//tr[@data-cy="individual-table-row"][contains(., "{individual.unicef_id}")]', by="xpath")


def member(household: Household) -> Individual:
    return household.individuals.exclude(id=household.head_of_household_id).order_by("unicef_id").first()


def select_household(browser: HopeTestBrowser, household: Household) -> None:
    pick_household(browser, household)


def select_household_and_member(browser: HopeTestBrowser, household: Household) -> None:
    pick_household(browser, household)
    pick_member(browser, member(household))


def select_member(browser: HopeTestBrowser, household: Household) -> None:
    pick_member(browser, member(household))


def answer_questionnaire(browser: HopeTestBrowser, answers: dict[str, tuple[str, str]]) -> None:
    """Tick each questionnaire checkbox and assert the value it reveals."""
    for field, (label, value) in answers.items():
        browser.click(f'[data-cy="input-questionnaire_{field}"]')
        browser.assert_exact_text(value, f'div[data-cy="label-{label}"]')


def test_feedback_list_shows_feedbacks(
    login: HopeTestBrowser, positive_feedback: Feedback, negative_feedback: Feedback
) -> None:
    login.open_nav_section("Grievance")
    login.click('a[data-cy="nav-Feedback"]')

    login.wait_for_text("Feedback", PAGE_TITLE)
    login.assert_text("SUBMIT NEW FEEDBACK", 'a[data-cy="button-submit-new-feedback"]')
    assert_texts(login, LIST_FILTERS)
    login.assert_element_visible('div[data-cy="filters-issue-type"]')
    login.assert_text("Feedbacks List", 'h6[data-cy="table-title"]')
    assert_texts(login, LIST_COLUMNS)
    login.assert_text("Positive Feedback", row_with(positive_feedback.unicef_id), by="xpath")
    login.assert_text("Negative Feedback", row_with(negative_feedback.unicef_id), by="xpath")
    login.assert_text("Fiona Feedback", row_with(negative_feedback.unicef_id), by="xpath")
    assert len(login.find_elements(ROWS)) == 2


def test_feedback_details_shows_feedback(login: HopeTestBrowser, negative_feedback: Feedback) -> None:
    open_feedback(login, negative_feedback)

    login.assert_text("EDIT", 'a[data-cy="button-edit"]')
    login.assert_text("CREATE LINKED TICKET", 'button[data-cy="button-create-linked-ticket"]')
    assert_texts(
        login,
        {
            LABEL_CATEGORY: "Feedback",
            LABEL_ISSUE_TYPE: "Negative Feedback",
            'div[data-cy="label-Created By"]': "Fiona Feedback",
            'div[data-cy="label-Date Created"]': negative_feedback.created_at.strftime("%-d %b %Y"),
            'div[data-cy="label-Administrative Level 2"]': "Shakardara",
            'div[data-cy="label-Area / Village / Pay point"]': "Abkamari",
            'div[data-cy="label-Languages Spoken"]': "Dari",
            LABEL_DESCRIPTION: "Negative feedback description",
            'div[data-cy="label-Comments"]': "Negative feedback comment",
        },
    )
    login.assert_exact_text("-", LABEL_PROGRAMME)
    login.assert_element_visible('div[data-cy="label-Last Modified Date"]')


@pytest.mark.parametrize(
    ("issue_type", "label", "value"),
    [
        pytest.param("Positive feedback", "Positive Feedback", Feedback.POSITIVE_FEEDBACK, id="positive"),
        pytest.param("Negative feedback", "Negative Feedback", Feedback.NEGATIVE_FEEDBACK, id="negative"),
    ],
)
def test_create_feedback_without_beneficiary(
    login: HopeTestBrowser, business_area: BusinessArea, issue_type: str, label: str, value: str
) -> None:
    start_new_feedback(login, business_area, issue_type)
    login.assert_text("No results", TABLE_ROW)
    confirm_consent_and_describe(login, "Feedback without beneficiary")

    login.wait_for_element_visible('button[data-cy="button-create-linked-ticket"]')
    login.assert_text(label, LABEL_ISSUE_TYPE)
    login.assert_exact_text("-", LABEL_HOUSEHOLD_ID)
    login.assert_exact_text("-", LABEL_PROGRAMME)
    login.assert_text("Feedback without beneficiary", LABEL_DESCRIPTION)
    feedback = Feedback.objects.get(description="Feedback without beneficiary")
    assert feedback.issue_type == value
    assert feedback.program is None


@pytest.mark.parametrize(
    ("select", "linked_household", "linked_member"),
    [
        pytest.param(select_household, True, False, id="household"),
        pytest.param(select_household_and_member, True, True, id="household-and-member"),
        # Picking a member links their household too.
        pytest.param(select_member, True, True, id="member"),
    ],
)
def test_create_feedback_linked_to_beneficiary(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    feedback_household: Household,
    select: Callable[[HopeTestBrowser, Household], None],
    linked_household: bool,
    linked_member: bool,
) -> None:
    start_new_feedback(login, business_area, "Negative feedback")
    select(login, feedback_household)
    confirm_consent_and_describe(login, "Feedback about a beneficiary")

    login.wait_for_text(FEEDBACK_PROGRAM_NAME, LABEL_PROGRAMME)
    feedback = Feedback.objects.get(description="Feedback about a beneficiary")
    assert feedback.program.name == FEEDBACK_PROGRAM_NAME
    assert (feedback.household_lookup == feedback_household) is linked_household
    assert (feedback.individual_lookup == member(feedback_household)) is linked_member


def test_programme_feedback_list_shows_only_programme_feedback(
    login: HopeTestBrowser, positive_feedback: Feedback, programme_feedback: Feedback
) -> None:
    login.select_global_program(FEEDBACK_PROGRAM_NAME)
    login.open_nav_section("Grievance")
    login.click('a[data-cy="nav-Feedback"]')

    login.wait_for_element_visible(row_with(programme_feedback.unicef_id), by="xpath")
    login.assert_element_absent(row_with(positive_feedback.unicef_id), by="xpath")
    assert len(login.find_elements(ROWS)) == 1


@pytest.mark.usefixtures("draft_feedback_program")
def test_feedback_list_of_programme_without_feedback_is_empty(
    login: HopeTestBrowser, programme_feedback: Feedback
) -> None:
    login.select_global_program(DRAFT_FEEDBACK_PROGRAM_NAME)
    login.open_nav_section("Grievance")
    login.click('a[data-cy="nav-Feedback"]')

    login.wait_for_text("No results", TABLE_ROW)
    login.assert_element_absent(ROWS)


def test_edit_feedback(login: HopeTestBrowser, positive_feedback: Feedback, feedback_program: Program) -> None:
    open_feedback(login, positive_feedback)
    login.assert_exact_text("-", LABEL_PROGRAMME)
    login.click('a[data-cy="button-edit"]')

    login.select_dropdown_option("programId", FEEDBACK_PROGRAM_NAME)
    login.type(DESCRIPTION, "New description")
    login.type('textarea[data-cy="input-comments"]', "New comment, new comment. New comment?")
    login.type('input[data-cy="input-area"]', "Abkamari")
    login.type('textarea[data-cy="input-language"]', "English")
    login.click('div[data-cy="admin-area-autocomplete"]')
    login.select_listbox_element("Shakardara")
    login.click(NEXT)

    login.wait_for_text(FEEDBACK_PROGRAM_NAME, LABEL_PROGRAMME)
    assert_texts(
        login,
        {
            LABEL_DESCRIPTION: "New description",
            'div[data-cy="label-Comments"]': "New comment, new comment. New comment?",
            'div[data-cy="label-Area / Village / Pay point"]': "Abkamari",
            'div[data-cy="label-Languages Spoken"]': "English",
            'div[data-cy="label-Administrative Level 2"]': "Shakardara",
        },
    )
    positive_feedback.refresh_from_db()
    assert positive_feedback.program == feedback_program
    assert positive_feedback.description == "New description"


# Tickets outside any programme are visible only in a business area that has a programme.
@pytest.mark.usefixtures("feedback_program")
def test_create_linked_ticket_from_feedback(login: HopeTestBrowser, negative_feedback: Feedback) -> None:
    open_feedback(login, negative_feedback)
    login.click('button[data-cy="button-create-linked-ticket"]')
    login.select_dropdown_option("category", "Referral")
    login.click(NEXT)
    login.wait_for_element_visible('button[data-cy="look-up-household"]')
    login.assert_text("No results", TABLE_ROW)
    login.click(NEXT)
    login.check_checkbox(CONSENT)
    login.click(NEXT)
    login.type('textarea[name="description"]', "Linked Ticket Referral")
    login.click(NEXT)

    login.wait_for_text("Linked Ticket Referral", LABEL_DESCRIPTION)
    ticket = GrievanceTicket.objects.get(description="Linked Ticket Referral")
    negative_feedback.refresh_from_db()
    assert negative_feedback.linked_grievance == ticket

    login.open(feedback_list_url(negative_feedback.business_area))
    login.assert_text(ticket.unicef_id, row_with(negative_feedback.unicef_id), by="xpath")
    login.click(row_with(negative_feedback.unicef_id), by="xpath")
    login.wait_for_text(ticket.unicef_id, 'div[data-cy="label-Ticket Id"]')
    login.assert_element_absent('button[data-cy="button-create-linked-ticket"]')


def test_create_feedback_shows_required_errors(login: HopeTestBrowser, business_area: BusinessArea) -> None:
    login.open(feedback_list_url(business_area))
    login.click('a[data-cy="button-submit-new-feedback"]')
    login.click(NEXT)
    login.wait_for_text("Issue Type is required", MAIN_CONTENT)
    login.select_dropdown_option("issueType", "Negative feedback")
    login.click(NEXT)
    login.wait_for_element_visible('button[data-cy="look-up-household"]')
    login.click(NEXT)
    login.wait_for_element_visible(CONSENT)
    login.click(NEXT)
    login.assert_text("Consent is required", 'p[data-cy="checkbox-error"]')
    login.check_checkbox(CONSENT)
    login.click(NEXT)
    login.wait_for_element_visible(DESCRIPTION)
    login.click(NEXT)
    login.assert_text("Description is required", 'div[data-cy="input-description"]')
    login.type(DESCRIPTION, "New description")
    login.click(NEXT)

    login.wait_for_text("New description", LABEL_DESCRIPTION)
    assert Feedback.objects.filter(description="New description").exists()


def test_identity_verification_shows_household_and_member_data(
    login: HopeTestBrowser, business_area: BusinessArea, feedback_household: Household
) -> None:
    start_new_feedback(login, business_area, "Negative feedback")
    pick_household(login, feedback_household)
    pick_member(login, feedback_household.head_of_household)
    login.click(NEXT)

    login.wait_for_element_visible('[data-cy="input-questionnaire_size"]')
    answer_questionnaire(
        login,
        {
            "maleChildrenCount": ("Number of Male Children", "1"),
            "femaleChildrenCount": ("Number of Female Children", "2"),
            "childrenDisabledCount": ("Number of Disabled Children", "-"),
            "village": ("Village", "Wroclaw"),
            "address": ("Address", "Karta-e-Mamorin"),
            "admin1": ("Administrative Level 1", "Kabul"),
            "admin2": ("Administrative Level 2", "Shakardara"),
            "admin3": ("Administrative Level 3", "-"),
            "fullName": ("Member full name", FEEDBACK_HEAD_NAME),
            "birthDate": ("Birth Date", feedback_household.head_of_household.birth_date.isoformat()),
            "relationship": ("Head of Group", FEEDBACK_HEAD_NAME),
        },
    )
    login.check_checkbox(CONSENT)
    login.click(NEXT)
    login.assert_text("Feedback", LABEL_CATEGORY)

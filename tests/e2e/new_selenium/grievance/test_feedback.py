from collections.abc import Callable

import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, Feedback, Household, Individual, Program

from .conftest import DRAFT_FEEDBACK_PROGRAM_NAME, FEEDBACK_HEAD_NAME, FEEDBACK_PROGRAM_NAME

pytestmark = pytest.mark.django_db()


def feedback_list_url(business_area: BusinessArea) -> str:
    return f"/{business_area.slug}/programs/all/grievance/feedback"


def feedback_row(feedback: Feedback) -> str:
    return f'tr[data-cy="feedback-row-{feedback.unicef_id}"]'


def open_feedback(browser: HopeTestBrowser, feedback: Feedback) -> None:
    browser.open(feedback_list_url(feedback.business_area))
    browser.click(feedback_row(feedback))
    browser.assert_exact_text(f"Feedback ID: {feedback.unicef_id}", 'h5[data-cy="page-header-title"]')


def start_new_feedback(browser: HopeTestBrowser, business_area: BusinessArea, issue_type: str) -> None:
    browser.open(feedback_list_url(business_area))
    browser.click('a[data-cy="button-submit-new-feedback"]')
    browser.assert_exact_text("New Feedback", 'h5[data-cy="page-header-title"]')
    browser.select_dropdown_option("issueType", issue_type)
    browser.click('button[data-cy="button-submit"]')
    browser.wait_for_element_visible('button[data-cy="look-up-household"]')


def confirm_consent_and_describe(browser: HopeTestBrowser, description: str) -> None:
    browser.click('button[data-cy="button-submit"]')
    browser.check_checkbox('[data-cy="input-consent"]')
    browser.click('button[data-cy="button-submit"]')
    assert_labels(browser, {"Category": "Feedback"})
    browser.type('textarea[data-cy="input-description"]', description)
    browser.click('button[data-cy="button-submit"]')


def pick_household(browser: HopeTestBrowser, household: Household) -> None:
    browser.click(f'tr[data-cy="household-table-row"]:has(td[data-cy="household-id-{household.unicef_id}"])')


def pick_member(browser: HopeTestBrowser, individual: Individual) -> None:
    browser.click('button[data-cy="look-up-individual"]')
    browser.click(f'tr[data-cy="individual-table-row"]:has(td[data-cy="individual-id-{individual.unicef_id}"])')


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

    login.assert_exact_text("Feedback", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("SUBMIT NEW FEEDBACK", 'a[data-cy="button-submit-new-feedback"]')
    login.assert_exact_text("Search", 'div[data-cy="filters-search"]')
    login.assert_exact_text("Created by", 'div[data-cy="Created by-input"]')
    login.assert_exact_text("From", 'div[data-cy="filters-creation-date-from"]')
    login.assert_exact_text("To", 'div[data-cy="filters-creation-date-to"]')
    login.assert_exact_text("CLEAR", 'button[data-cy="button-filters-clear"]')
    login.assert_exact_text("APPLY", 'button[data-cy="button-filters-apply"]')
    login.assert_element_visible('div[data-cy="filters-issue-type"]')
    login.assert_exact_text("Feedbacks List", 'h6[data-cy="table-title"]')
    login.assert_exact_text(
        "Feedback ID\nIssue Type\nGroup ID\nLinked Grievance\nCreated by\nCreation Date\nProgramme", "thead tr"
    )
    login.assert_exact_text("Positive Feedback", f"{feedback_row(positive_feedback)} td:nth-child(2)")
    login.assert_exact_text("Negative Feedback", f"{feedback_row(negative_feedback)} td:nth-child(2)")
    login.assert_exact_text("Fiona Feedback", f"{feedback_row(negative_feedback)} td:nth-child(5)")
    assert len(login.find_elements('tr[role="checkbox"]')) == 2


def test_feedback_details_shows_feedback(login: HopeTestBrowser, negative_feedback: Feedback) -> None:
    open_feedback(login, negative_feedback)

    login.assert_exact_text("EDIT", 'a[data-cy="button-edit"]')
    login.assert_exact_text("CREATE LINKED TICKET", 'button[data-cy="button-create-linked-ticket"]')
    assert_labels(
        login,
        {
            "Category": "Feedback",
            "Issue Type": "Negative Feedback",
            "Created By": "Fiona Feedback",
            "Date Created": negative_feedback.created_at.strftime("%-d %b %Y"),
            "Administrative Level 2": "Shakardara",
            "Area / Village / Pay point": "Abkamari",
            "Languages Spoken": "Dari",
            "Description": "Negative feedback description",
            "Comments": "Negative feedback comment",
            "Programme": "-",
        },
    )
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
    login.assert_exact_text(
        "No results\nTry adjusting your search or your filters to find what you are looking for.",
        'tr[data-cy="table-row"]',
    )
    confirm_consent_and_describe(login, "Feedback without beneficiary")

    login.wait_for_element_visible('button[data-cy="button-create-linked-ticket"]')
    # All Programmes pages use the default beneficiary group labels.
    assert_labels(
        login,
        {
            "Issue Type": label,
            "Group ID": "-",
            "Programme": "-",
            "Description": "Feedback without beneficiary",
        },
    )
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

    assert_labels(login, {"Programme": FEEDBACK_PROGRAM_NAME})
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

    login.assert_exact_text(programme_feedback.unicef_id, f"{feedback_row(programme_feedback)} td:nth-child(1)")
    login.assert_element_absent(feedback_row(positive_feedback))
    assert len(login.find_elements('tr[role="checkbox"]')) == 1


@pytest.mark.usefixtures("draft_feedback_program")
def test_feedback_list_of_programme_without_feedback_is_empty(
    login: HopeTestBrowser, programme_feedback: Feedback
) -> None:
    login.select_global_program(DRAFT_FEEDBACK_PROGRAM_NAME)
    login.open_nav_section("Grievance")
    login.click('a[data-cy="nav-Feedback"]')

    login.assert_exact_text(
        "No results\nTry adjusting your search or your filters to find what you are looking for.",
        'tr[data-cy="table-row"]',
    )
    login.assert_element_absent('tr[role="checkbox"]')


def test_edit_feedback(login: HopeTestBrowser, positive_feedback: Feedback, feedback_program: Program) -> None:
    open_feedback(login, positive_feedback)
    assert_labels(login, {"Programme": "-"})
    login.click('a[data-cy="button-edit"]')

    login.select_dropdown_option("programId", FEEDBACK_PROGRAM_NAME)
    login.type('textarea[data-cy="input-description"]', "New description")
    login.type('textarea[data-cy="input-comments"]', "New comment, new comment. New comment?")
    login.type('input[data-cy="input-area"]', "Abkamari")
    login.type('textarea[data-cy="input-language"]', "English")
    login.click('div[data-cy="admin-area-autocomplete"]')
    login.select_listbox_element("Shakardara")
    login.click('button[data-cy="button-submit"]')

    assert_labels(
        login,
        {
            "Programme": FEEDBACK_PROGRAM_NAME,
            "Description": "New description",
            "Comments": "New comment, new comment. New comment?",
            "Area / Village / Pay point": "Abkamari",
            "Languages Spoken": "English",
            "Administrative Level 2": "Shakardara",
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
    login.click('button[data-cy="button-submit"]')
    login.wait_for_element_visible('button[data-cy="look-up-household"]')
    login.assert_exact_text(
        "No results\nTry adjusting your search or your filters to find what you are looking for.",
        'tr[data-cy="table-row"]',
    )
    login.click('button[data-cy="button-submit"]')
    login.check_checkbox('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')
    login.type('textarea[name="description"]', "Linked Ticket Referral")
    login.click('button[data-cy="button-submit"]')

    assert_labels(login, {"Description": "Linked Ticket Referral"})
    ticket = GrievanceTicket.objects.get(description="Linked Ticket Referral")
    negative_feedback.refresh_from_db()
    assert negative_feedback.linked_grievance == ticket

    login.open(feedback_list_url(negative_feedback.business_area))
    login.assert_exact_text(ticket.unicef_id, f"{feedback_row(negative_feedback)} td:nth-child(4)")
    login.click(feedback_row(negative_feedback))
    assert_labels(login, {"Ticket Id": ticket.unicef_id})
    login.assert_element_absent('button[data-cy="button-create-linked-ticket"]')


def test_create_feedback_shows_required_errors(login: HopeTestBrowser, business_area: BusinessArea) -> None:
    login.open(feedback_list_url(business_area))
    login.click('a[data-cy="button-submit-new-feedback"]')
    login.click('button[data-cy="button-submit"]')
    login.assert_exact_text("Issue Type is required", 'p[data-cy="helper-text-issueType"]')
    login.select_dropdown_option("issueType", "Negative feedback")
    login.click('button[data-cy="button-submit"]')
    login.wait_for_element_visible('button[data-cy="look-up-household"]')
    login.click('button[data-cy="button-submit"]')
    login.wait_for_element_visible('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')
    login.assert_exact_text("Consent is required", 'p[data-cy="checkbox-error"]')
    login.check_checkbox('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')
    login.wait_for_element_visible('textarea[data-cy="input-description"]')
    login.click('button[data-cy="button-submit"]')
    login.assert_exact_text("Description is required", 'p[data-cy="helper-text-description"]')
    login.type('textarea[data-cy="input-description"]', "New description")
    login.click('button[data-cy="button-submit"]')

    assert_labels(login, {"Description": "New description"})
    assert Feedback.objects.filter(description="New description").exists()


def test_identity_verification_shows_household_and_member_data(
    login: HopeTestBrowser, business_area: BusinessArea, feedback_household: Household
) -> None:
    start_new_feedback(login, business_area, "Negative feedback")
    pick_household(login, feedback_household)
    pick_member(login, feedback_household.head_of_household)
    login.click('button[data-cy="button-submit"]')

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
    login.check_checkbox('[data-cy="input-consent"]')
    login.click('button[data-cy="button-submit"]')
    assert_labels(login, {"Category": "Feedback"})

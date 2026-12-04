from datetime import date

import pytest

from extras.test_utils.selenium import HopeTestBrowser, ui_date
from hope.apps.grievance.models import GrievanceTicket
from hope.models import User

pytestmark = pytest.mark.django_db()

PAGE_HEADER_TITLE = 'h5[data-cy="page-header-title"]'
NOTE_ROW = '[data-cy="note-row"]'


def open_ticket(browser: HopeTestBrowser, ticket: GrievanceTicket) -> None:
    """Open the ticket from the Grievance Tickets list reached through the side menu."""
    browser.open_nav_section("Grievance")
    browser.click('a[data-cy="nav-Grievance Tickets"]')
    browser.assert_text("Grievance Tickets", PAGE_HEADER_TITLE)
    browser.click(f'tr[data-cy="ticket-row-{ticket.unicef_id}"]')
    browser.assert_text(f"Ticket ID: {ticket.unicef_id}", PAGE_HEADER_TITLE)


def assert_labels(browser: HopeTestBrowser, labels: dict[str, str]) -> None:
    for label, text in labels.items():
        browser.assert_exact_text(text, f'div[data-cy="label-{label}"]')


@pytest.mark.parametrize(
    ("programme", "id_labels"),
    [
        pytest.param("All Programmes", {"Target ID": "household"}, id="all-programmes"),
        pytest.param("Referral Program", {"Items Group ID": "household", "Item ID": "individual"}, id="programme"),
    ],
)
def test_referral_details(
    login: HopeTestBrowser,
    referral_ticket: GrievanceTicket,
    system_generated_ticket: GrievanceTicket,
    programme: str,
    id_labels: dict[str, str],
) -> None:
    details = referral_ticket.referral_ticket_details
    unicef_ids = {"household": details.household.unicef_id, "individual": details.individual.unicef_id}

    login.select_global_program(programme)
    open_ticket(login, referral_ticket)

    login.assert_text("EDIT", 'a[data-cy="button-edit"]')
    login.assert_text("SEND BACK", 'button[data-cy="button-send-back"]')
    login.assert_text("CLOSE TICKET", 'button[data-cy="button-close-ticket"]')
    assert_labels(
        login,
        {
            "Status": "For Approval",
            "Priority": "Medium",
            "Urgency": "Urgent",
            "Assigned to": "-",
            "Category": "Referral",
            "Payment ID": "-",
            "Payment Plan": "-",
            "Payment Plan Verification": "-",
            "Programme": "Referral Program",
            "Administrative Level 2": "Shakardara",
            "Area / Village / Pay point": "Village 1",
            "Languages Spoken": "English | English",
            "Grievance Supporting Documents": "-",
            "Description": "Test 4",
        },
    )
    assert_labels(login, {label: unicef_ids[target] for label, target in id_labels.items()})
    login.assert_exact_text("", 'textarea[data-cy="input-newNote"]')
    login.assert_text("ADD NEW NOTE", 'button[data-cy="button-add-note"]')


def test_ticket_details_in_social_worker_programme(
    login: HopeTestBrowser,
    social_worker_referral: GrievanceTicket,
) -> None:
    person = social_worker_referral.referral_ticket_details.individual

    login.select_global_program("Social Program")
    open_ticket(login, social_worker_referral)

    login.assert_text("EDIT", 'a[data-cy="button-edit"]')
    login.assert_text("ASSIGN", 'button[data-cy="button-assign"]')
    assert_labels(
        login,
        {
            "Status": "New",
            "Priority": "High",
            "Urgency": "Very urgent",
            "Category": "Referral",
            "Programme": "Social Program",
            "Target ID": person.unicef_id,
        },
    )


def test_add_note_shows_author_date_and_text(
    login: HopeTestBrowser,
    new_referral: GrievanceTicket,
    me: User,
) -> None:
    open_ticket(login, new_referral)

    login.type('textarea[data-cy="input-newNote"]', "Test adding new note.")
    login.click('button[data-cy="button-add-note"]')

    login.wait_for_text("Test adding new note.", NOTE_ROW)
    assert len(login.find_elements(NOTE_ROW)) == 1
    login.assert_text(f"{me.first_name} {me.last_name}", f'{NOTE_ROW} [data-cy="note-name"]')
    login.assert_text(ui_date(date.today()), NOTE_ROW)


def test_activity_log_shows_status_change(
    login: HopeTestBrowser,
    new_referral: GrievanceTicket,
) -> None:
    open_ticket(login, new_referral)

    login.click('button[data-cy="button-assign"]')
    login.click('button[data-cy="button-confirm-assign"]')
    login.assert_text("Assigned", 'div[data-cy="label-Status"]')
    login.click('button[data-cy="button-set-to-in-progress"]')
    login.assert_text("In Progress", 'div[data-cy="label-Status"]')
    login.refresh()
    login.click('button[data-cy="expand-collapse-button"]')
    # a status change also stamps user_modified, so the entry lists several changes and opens on click
    login.click('div[data-cy^="log-row-"]')

    login.assert_text("Assigned", 'div[data-cy="detail-row-status"]')
    login.assert_text("In Progress", 'div[data-cy="detail-row-status"]')


def test_admin_button_opens_ticket_in_admin_panel(
    login: HopeTestBrowser,
    new_referral: GrievanceTicket,
) -> None:
    open_ticket(login, new_referral)

    login.click('div[data-cy="button-admin"] a')

    login.assert_text(new_referral.unicef_id, "#content h2")
    login.assert_text("grievance_ticket_1", "#content h2")

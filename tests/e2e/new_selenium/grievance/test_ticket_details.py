import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.models import GrievanceTicket, TicketNote
from hope.models import User

pytestmark = pytest.mark.django_db()


def open_ticket(browser: HopeTestBrowser, ticket: GrievanceTicket) -> None:
    """Open the ticket from the Grievance Tickets list reached through the side menu."""
    browser.open_nav_section("Grievance")
    browser.click('a[data-cy="nav-Grievance Tickets"]')
    browser.assert_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]')
    browser.click(f'tr[data-cy="ticket-row-{ticket.unicef_id}"]')
    browser.assert_exact_text(f"Ticket ID: {ticket.unicef_id}", 'h5[data-cy="page-header-title"]')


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
    programme: str,
    id_labels: dict[str, str],
) -> None:
    details = referral_ticket.referral_ticket_details
    unicef_ids = {"household": details.household.unicef_id, "individual": details.individual.unicef_id}

    login.select_global_program(programme)
    open_ticket(login, referral_ticket)

    login.assert_exact_text("EDIT", 'a[data-cy="button-edit"]')
    login.assert_exact_text("SEND BACK", 'button[data-cy="button-send-back"]')
    login.assert_exact_text("CLOSE TICKET", 'button[data-cy="button-close-ticket"]')
    assert_labels(
        login,
        {
            "Status": "For Approval",
            "Priority": "Medium",
            "Urgency": "Urgent",
            "Assigned to": "-",
            "Category": "Referral",
            "Payment ID": "-",
            "Payment List": "-",
            "Payment List Verification": "-",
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
    login.assert_exact_text("ADD NEW NOTE", 'button[data-cy="button-add-note"]')


def test_ticket_details_in_social_worker_programme(
    login: HopeTestBrowser,
    social_worker_referral: GrievanceTicket,
) -> None:
    person = social_worker_referral.referral_ticket_details.individual

    login.select_global_program("Social Program")
    open_ticket(login, social_worker_referral)

    login.assert_exact_text("EDIT", 'a[data-cy="button-edit"]')
    login.assert_exact_text("ASSIGN", 'button[data-cy="button-assign"]')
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

    login.assert_exact_text("Test adding new note.", 'p[data-cy="note-description"]')
    assert len(login.find_elements('[data-cy="note-row"]')) == 1
    login.assert_exact_text(f"{me.first_name} {me.last_name}", 'span[data-cy="note-author"]')
    note = TicketNote.objects.get(ticket=new_referral)
    # The business area's timezone is UTC.
    login.assert_exact_text(note.created_at.strftime("%-d %b %Y %-I:%M %p"), 'span[data-cy="note-date"]')


def test_activity_log_shows_status_change(
    login: HopeTestBrowser,
    new_referral: GrievanceTicket,
) -> None:
    open_ticket(login, new_referral)

    login.click('button[data-cy="button-assign"]')
    login.click('button[data-cy="button-confirm-assign"]')
    assert_labels(login, {"Status": "Assigned"})
    login.click('button[data-cy="button-set-to-in-progress"]')
    assert_labels(login, {"Status": "In Progress"})
    login.refresh()
    login.click('button[data-cy="expand-collapse-button"]')
    # a status change also stamps user_modified, so the entry lists several changes and opens on click
    login.click('div[data-cy^="log-row-"]')

    login.assert_exact_text("status\nAssigned\nIn Progress", 'div[data-cy="detail-row-status"]')


def test_admin_button_opens_ticket_in_admin_panel(
    login: HopeTestBrowser,
    new_referral: GrievanceTicket,
) -> None:
    open_ticket(login, new_referral)

    login.click('div[data-cy="button-admin"] a')

    login.assert_exact_text(f"{new_referral.unicef_id} - grievance_ticket_1", "#content h2")

import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.constants import PRIORITY_MEDIUM, URGENCY_URGENT
from hope.apps.grievance.models import GrievanceTicket

pytestmark = pytest.mark.django_db()


def open_ticket_list(browser: HopeTestBrowser) -> None:
    browser.open_nav_section("Grievance")
    browser.click('a[data-cy="nav-Grievance Tickets"]')
    browser.assert_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]')


@pytest.mark.parametrize(
    ("tab", "shown", "hidden"),
    [
        pytest.param("USER-GENERATED", "referral_ticket", "system_generated_ticket", id="user-generated"),
        pytest.param("SYSTEM-GENERATED", "system_generated_ticket", "referral_ticket", id="system-generated"),
    ],
)
def test_ticket_list_shows_tickets_and_bulk_actions(
    login: HopeTestBrowser,
    request: pytest.FixtureRequest,
    tab: str,
    shown: str,
    hidden: str,
) -> None:
    shown_ticket: GrievanceTicket = request.getfixturevalue(shown)
    hidden_ticket: GrievanceTicket = request.getfixturevalue(hidden)

    open_ticket_list(login)
    login.click(f'button[data-cy="tab-{tab}"]')

    login.wait_for_element_visible(f'tr[data-cy="ticket-row-{shown_ticket.unicef_id}"]')
    login.assert_element_absent(f'tr[data-cy="ticket-row-{hidden_ticket.unicef_id}"]')
    assert len(login.find_elements('tr[data-cy^="ticket-row-"]')) == 1
    assert [label.text for label in login.find_elements('span[data-cy="table-label"]')] == [
        "Ticket ID",
        "Status",
        "Assigned to",
        "Category",
        "Issue Type",
        "Target ID",
        "Priority",
        "Urgency",
        "Linked Tickets",
        "Creation Date\nsorted descending",
        "Last Modified Date",
        "Total Days",
        "Programmes",
    ]

    login.check_checkbox('span[data-cy="checkbox-select-all"]')
    login.assert_exact_text("NEW TICKET", 'a[data-cy="button-new-ticket"]')
    login.assert_exact_text("ASSIGN", 'button[data-cy="button-Assign"]')
    login.assert_exact_text("SET PRIORITY", 'button[data-cy="button-Set priority"]')
    login.assert_exact_text("SET URGENCY", 'button[data-cy="button-Set Urgency"]')
    login.assert_exact_text("ADD NOTE", 'button[data-cy="button-add note"]')


@pytest.mark.parametrize(
    ("button", "option", "column", "shown_text", "saved"),
    [
        pytest.param(
            "Assign",
            "test@example.com",
            3,
            "Assigned",
            {"status": GrievanceTicket.STATUS_ASSIGNED, "assigned_to__email": "test@example.com"},
            id="assign",
        ),
        pytest.param("Set priority", "Medium", 8, "Medium", {"priority": PRIORITY_MEDIUM}, id="set-priority"),
        pytest.param("Set Urgency", "Urgent", 9, "Urgent", {"urgency": URGENCY_URGENT}, id="set-urgency"),
    ],
)
def test_bulk_action_updates_selected_tickets(
    login: HopeTestBrowser,
    unassigned_referrals: list[GrievanceTicket],
    button: str,
    option: str,
    column: int,
    shown_text: str,
    saved: dict[str, object],
) -> None:
    ticket_ids = sorted(ticket.unicef_id for ticket in unassigned_referrals)

    open_ticket_list(login)
    login.wait_for_element_visible(f'tr[data-cy="ticket-row-{ticket_ids[0]}"]')
    login.check_checkbox('span[data-cy="checkbox-select-all"]')
    login.click(f'button[data-cy="button-{button}"]')
    assert sorted(login.get_text('span[data-cy="selected-tickets"]').split(", ")) == ticket_ids
    login.click('div[data-cy="dropdown"]')
    login.select_listbox_element(option)
    login.click('button[data-cy="button-save"]')

    login.wait_for_element_absent('button[data-cy="button-save"]')
    # `column` counts the checkbox cell: Status is the 3rd cell, Priority the 8th, Urgency the 9th.
    cells = f'tr[data-cy^="ticket-row-"] td:nth-child({column})'
    login.assert_exact_text(shown_text, f'tr[data-cy="ticket-row-{ticket_ids[0]}"] td:nth-child({column})')
    assert [cell.text for cell in login.find_elements(cells)] == [shown_text] * 4
    assert set(GrievanceTicket.objects.values_list(*saved)) == {tuple(saved.values())}

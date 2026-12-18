import pytest

from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.models import GrievanceTicket, TicketNeedsAdjudicationDetails
from hope.models import Household, Individual

from .conftest import (
    DESCRIPTION,
    GRIEVANCE_PROGRAM_NAME,
    NEXT,
    PAGE_TITLE,
    choose_ticket_type,
    give_consent,
    select_household,
    start_new_ticket,
)

pytestmark = pytest.mark.django_db()

LABEL_STATUS = 'div[data-cy="label-Status"]'
BUTTON_CONFIRM = 'button[data-cy="button-confirm"]'
PERSON_ICON = 'svg[data-cy="person-icon"]'
PEOPLE_ICON = 'svg[data-cy="people-icon"]'


def duplicate_row(individual: Individual) -> str:
    return f'tr[data-cy="possible-duplicate-row-{individual.unicef_id}"]'


def individual_row(individual: Individual) -> str:
    return f'tr[data-cy="individual-table-row"]:has(a[href$="/individuals/{individual.pk}"])'


def test_approved_group_data_update_updates_household(login: HopeTestBrowser, ticket_household: Household) -> None:
    start_new_ticket(login)
    choose_ticket_type(login, "Data Change", "Group Data Update")
    select_household(login, ticket_household)
    give_consent(login)
    login.type(DESCRIPTION, "Update males age 0 - 5")
    login.click('div[data-cy="select-householdDataUpdateFields[0].fieldName"]')
    login.select_listbox_element("Males Age 0 - 5")
    login.type('input[data-cy="input-householdDataUpdateFields[0].fieldValue"]', "5")
    login.click(NEXT)

    login.click('button[data-cy="button-assign"]')
    login.click('button[data-cy="button-confirm-assign"]')
    login.assert_exact_text("Assigned", LABEL_STATUS)
    login.click('button[data-cy="button-set-to-in-progress"]')
    login.assert_exact_text("In Progress", LABEL_STATUS)
    login.click('button[data-cy="button-send-for-approval"]')
    login.assert_exact_text("For Approval", LABEL_STATUS)
    login.check_checkbox('span[data-cy="checkbox-household-data"]')
    login.click('button[data-cy="button-approve"]')
    login.wait_for_text("Changes Approved")
    login.click('button[data-cy="button-close-ticket"]')
    login.click(BUTTON_CONFIRM)

    login.assert_exact_text("Closed", LABEL_STATUS)
    login.assert_element_visible('[data-cy="green-tick"]')
    ticket_household.refresh_from_db()
    assert ticket_household.male_age_group_0_5_count == 5


def test_needs_adjudication_decisions_on_ticket_details(
    login: HopeTestBrowser,
    na_ticket_on_details: TicketNeedsAdjudicationDetails,
) -> None:
    ticket = na_ticket_on_details.ticket
    golden = na_ticket_on_details.golden_records_individual
    first, second = na_ticket_on_details.possible_duplicates.order_by("unicef_id")

    login.open_nav_section("Grievance")
    login.click('a[data-cy="nav-Grievance Tickets"]')
    login.assert_exact_text("Grievance Tickets", PAGE_TITLE)
    login.click('button[data-cy="tab-SYSTEM-GENERATED"]')
    login.click(f'tr[data-cy="ticket-row-{ticket.unicef_id}"]')
    login.assert_exact_text(f"Ticket ID: {ticket.unicef_id}", PAGE_TITLE)

    # the golden record starts marked as distinct
    login.assert_element_visible(f"{duplicate_row(golden)} {PERSON_ICON}")
    login.assert_elements_absent(
        f"{duplicate_row(golden)} {PEOPLE_ICON}",
        f"{duplicate_row(first)} svg[data-cy$='-icon']",
        f"{duplicate_row(second)} svg[data-cy$='-icon']",
    )

    login.check_checkbox('span[data-cy="select-all-checkbox"]')
    login.click('button[data-cy="button-clear"]')
    login.click(BUTTON_CONFIRM)
    login.wait_for_element_absent(PERSON_ICON)
    login.assert_element_absent(PEOPLE_ICON)

    login.check_checkbox(f'{duplicate_row(second)} span[data-cy="select-checkbox"]')
    login.click('button[data-cy="button-mark-distinct"]')
    login.click(BUTTON_CONFIRM)
    login.assert_element_visible(f"{duplicate_row(second)} {PERSON_ICON}")

    login.check_checkbox(f'{duplicate_row(golden)} span[data-cy="checkbox-individual"]')
    login.check_checkbox(f'{duplicate_row(first)} span[data-cy="select-checkbox"]')
    login.click('button[data-cy="button-mark-duplicate"]')
    login.click(BUTTON_CONFIRM)
    login.assert_element_visible(f"{duplicate_row(golden)} {PEOPLE_ICON}")
    login.assert_element_visible(f"{duplicate_row(first)} {PEOPLE_ICON}")
    login.assert_element_visible(f"{duplicate_row(second)} {PERSON_ICON}")

    login.click('button[data-cy="button-close-ticket"]')
    login.click(BUTTON_CONFIRM)
    login.assert_exact_text("Closed", LABEL_STATUS)
    ticket.refresh_from_db()
    assert ticket.status == GrievanceTicket.STATUS_CLOSED

    login.select_global_program(GRIEVANCE_PROGRAM_NAME)
    login.open_nav_section("Main Menu")
    login.click('a[data-cy="nav-Items"]')
    confirmed_duplicate = 'svg[aria-label="Confirmed Duplicate"]'
    login.assert_element_visible(f"{individual_row(golden)} {confirmed_duplicate}")
    login.assert_element_visible(f"{individual_row(first)} {confirmed_duplicate}")
    login.assert_element_absent(f"{individual_row(second)} {confirmed_duplicate}")
    duplicates = dict(
        Individual.all_objects.filter(pk__in=[golden.pk, first.pk, second.pk]).values_list("unicef_id", "duplicate")
    )
    assert duplicates == {golden.unicef_id: True, first.unicef_id: True, second.unicef_id: False}

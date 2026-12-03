from datetime import timedelta

from django.utils import timezone
import pytest

from extras.test_utils.factories.grievance import GrievanceTicketFactory, TicketReferralDetailsFactory
from extras.test_utils.factories.program import ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, Program

pytestmark = pytest.mark.django_db()

PAGE_TITLE = 'h5[data-cy="page-header-title"]'
STATUS = 'div[data-cy="status-container"]'
TOTAL = 'div[data-cy="total-number-of-tickets-top-number"]'
TOTAL_SYSTEM = 'div[data-cy="labelized-field-container-total-number-of-tickets-system-generated"]'
TOTAL_USER = 'div[data-cy="labelized-field-container-total-number-of-tickets-user-generated"]'
CLOSED = 'div[data-cy="total-number-of-closed-tickets-top-number"]'
CLOSED_SYSTEM = 'div[data-cy="labelized-field-container-total-number-of-closed-tickets-system-generated"]'
CLOSED_USER = 'div[data-cy="labelized-field-container-total-number-of-closed-tickets-user-generated"]'
RESOLUTION = 'div[data-cy="tickets-average-resolution-top-number"]'
RESOLUTION_SYSTEM = 'div[data-cy="labelized-field-container-tickets-average-resolution-system-generated"]'
RESOLUTION_USER = 'div[data-cy="labelized-field-container-tickets-average-resolution-user-generated"]'


def _ticket(business_area: BusinessArea, system_generated: bool, status: int, age_days: int, resolution_days: int = 0):
    """A ticket without a programme, created `age_days` ago and last updated `resolution_days` later.

    Referral tickets count as user generated, Needs Adjudication ones as system generated.
    The dates are written with `update()` because the model sets them on save.
    """
    if system_generated:
        ticket = GrievanceTicketFactory(
            business_area=business_area,
            category=GrievanceTicket.CATEGORY_NEEDS_ADJUDICATION,
            issue_type=GrievanceTicket.ISSUE_TYPE_UNIQUE_IDENTIFIERS_SIMILARITY,
            status=status,
        )
    else:
        ticket = TicketReferralDetailsFactory(ticket__business_area=business_area, ticket__status=status).ticket
    created_at = timezone.now() - timedelta(days=age_days)
    GrievanceTicket.objects.filter(pk=ticket.pk).update(
        created_at=created_at, updated_at=created_at + timedelta(days=resolution_days)
    )
    ticket.refresh_from_db()
    return ticket


@pytest.fixture
def dashboard_tickets(business_area: BusinessArea) -> None:
    """5 user generated tickets (3 closed in 10, 20, 30 days) and 2 system generated ones (1 closed in 45 days)."""
    _ticket(business_area, False, GrievanceTicket.STATUS_NEW, age_days=5)
    _ticket(business_area, False, GrievanceTicket.STATUS_IN_PROGRESS, age_days=5)
    _ticket(business_area, False, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=10)
    _ticket(business_area, False, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=20)
    _ticket(business_area, False, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=30)
    _ticket(business_area, True, GrievanceTicket.STATUS_NEW, age_days=5)
    _ticket(business_area, True, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=45)


@pytest.fixture
def ticket_to_close(business_area: BusinessArea) -> GrievanceTicket:
    """A user generated ticket opened 20 days ago, next to two older open tickets.

    The ticket list hides every ticket from a user without access to any programme, so one is created.
    """
    ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    _ticket(business_area, False, GrievanceTicket.STATUS_NEW, age_days=40)
    _ticket(business_area, True, GrievanceTicket.STATUS_NEW, age_days=60)
    return _ticket(business_area, False, GrievanceTicket.STATUS_NEW, age_days=20)


def open_dashboard(browser: HopeTestBrowser) -> None:
    browser.open_nav_section("Grievance")
    browser.click('a[data-cy="nav-Grievance Dashboard"]')
    browser.wait_for_text("Grievance Dashboard", PAGE_TITLE)


def assert_dashboard(browser: HopeTestBrowser, expected: dict[str, str]) -> None:
    for selector, text in expected.items():
        browser.assert_text(text, selector)


def test_grievance_dashboard_shows_ticket_counts_and_resolution(
    login: HopeTestBrowser, dashboard_tickets: None
) -> None:
    open_dashboard(login)

    assert_dashboard(
        login,
        {
            TOTAL: "7",
            TOTAL_SYSTEM: "2",
            TOTAL_USER: "5",
            CLOSED: "4",
            CLOSED_SYSTEM: "1",
            CLOSED_USER: "3",
            RESOLUTION: "26.25 days",
            RESOLUTION_SYSTEM: "45 days",
            RESOLUTION_USER: "20 days",
        },
    )


def test_closing_ticket_updates_dashboard(login: HopeTestBrowser, ticket_to_close: GrievanceTicket) -> None:
    open_dashboard(login)
    assert_dashboard(
        login,
        {
            TOTAL: "3",
            TOTAL_SYSTEM: "1",
            TOTAL_USER: "2",
            CLOSED: "0",
            CLOSED_SYSTEM: "0",
            CLOSED_USER: "0",
            RESOLUTION: "0 days",
            RESOLUTION_SYSTEM: "0 days",
            RESOLUTION_USER: "0 days",
        },
    )

    login.click('a[data-cy="nav-Grievance Tickets"]')
    login.wait_for_text("Grievance Tickets", PAGE_TITLE)
    login.click(f'//tr[@role="checkbox"][contains(., "{ticket_to_close.unicef_id}")]', by="xpath")
    login.wait_for_text("New", STATUS)
    login.wait_for_element_clickable('button[data-cy="button-assign"]').click()
    login.wait_for_element_clickable('button[data-cy="button-confirm-assign"]').click()
    login.wait_for_element_clickable('button[data-cy="button-set-to-in-progress"]').click()
    login.wait_for_text("In Progress", STATUS)
    login.wait_for_element_clickable('button[data-cy="button-close-ticket"]').click()
    login.wait_for_element_clickable('button[data-cy="button-confirm"]').click()
    login.wait_for_text("Closed", STATUS)

    open_dashboard(login)
    login.wait_for_text("1", CLOSED_USER)
    assert_dashboard(
        login,
        {
            TOTAL: "3",
            TOTAL_SYSTEM: "1",
            TOTAL_USER: "2",
            CLOSED: "1",
            CLOSED_SYSTEM: "0",
            CLOSED_USER: "1",
            RESOLUTION: "20.00 days",
            RESOLUTION_SYSTEM: "0 days",
            RESOLUTION_USER: "20 days",
        },
    )
    ticket_to_close.refresh_from_db()
    assert ticket_to_close.status == GrievanceTicket.STATUS_CLOSED

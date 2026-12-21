from datetime import timedelta

from django.utils import timezone
import pytest

from extras.test_utils.factories.grievance import GrievanceTicketFactory, TicketReferralDetailsFactory
from extras.test_utils.factories.program import ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, Program

pytestmark = pytest.mark.django_db()


def assert_counts(browser: HopeTestBrowser, section: str, total: str, system: str, user: str) -> None:
    """Assert one dashboard card: its top number and its system / user generated split."""
    browser.assert_exact_text(total, f'div[data-cy="{section}-top-number"]')
    browser.assert_exact_text(
        system,
        f'div[data-cy="labelized-field-container-{section}-system-generated"] div[data-cy="label-SYSTEM-GENERATED"]',
    )
    browser.assert_exact_text(
        user, f'div[data-cy="labelized-field-container-{section}-user-generated"] div[data-cy="label-USER-GENERATED"]'
    )


def _backdate(ticket: GrievanceTicket, age_days: int, resolution_days: int) -> GrievanceTicket:
    """Set the ticket as created `age_days` ago and last updated `resolution_days` later.

    The dates are written with `update()` because the model sets them on save.
    """
    created_at = timezone.now() - timedelta(days=age_days)
    GrievanceTicket.objects.filter(pk=ticket.pk).update(
        created_at=created_at, updated_at=created_at + timedelta(days=resolution_days)
    )
    ticket.refresh_from_db()
    return ticket


def _user_ticket(business_area: BusinessArea, status: int, age_days: int, resolution_days: int = 0) -> GrievanceTicket:
    """A user generated (Referral) ticket without a programme."""
    ticket = TicketReferralDetailsFactory(ticket__business_area=business_area, ticket__status=status).ticket
    return _backdate(ticket, age_days, resolution_days)


def _system_ticket(
    business_area: BusinessArea, status: int, age_days: int, resolution_days: int = 0
) -> GrievanceTicket:
    """A system generated (Needs Adjudication) ticket without a programme."""
    ticket = GrievanceTicketFactory(
        business_area=business_area,
        category=GrievanceTicket.CATEGORY_NEEDS_ADJUDICATION,
        issue_type=GrievanceTicket.ISSUE_TYPE_UNIQUE_IDENTIFIERS_SIMILARITY,
        status=status,
    )
    return _backdate(ticket, age_days, resolution_days)


@pytest.fixture
def dashboard_tickets(business_area: BusinessArea) -> None:
    """5 user generated tickets (3 closed in 10, 20, 30 days) and 2 system generated ones (1 closed in 45 days)."""
    _user_ticket(business_area, GrievanceTicket.STATUS_NEW, age_days=5)
    _user_ticket(business_area, GrievanceTicket.STATUS_IN_PROGRESS, age_days=5)
    _user_ticket(business_area, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=10)
    _user_ticket(business_area, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=20)
    _user_ticket(business_area, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=30)
    _system_ticket(business_area, GrievanceTicket.STATUS_NEW, age_days=5)
    _system_ticket(business_area, GrievanceTicket.STATUS_CLOSED, age_days=100, resolution_days=45)


@pytest.fixture
def ticket_to_close(business_area: BusinessArea) -> GrievanceTicket:
    """A user generated ticket opened 20 days ago, next to two older open tickets.

    The ticket list hides every ticket from a user without access to any programme, so one is created.
    """
    ProgramFactory(business_area=business_area, status=Program.ACTIVE)
    _user_ticket(business_area, GrievanceTicket.STATUS_NEW, age_days=40)
    _system_ticket(business_area, GrievanceTicket.STATUS_NEW, age_days=60)
    return _user_ticket(business_area, GrievanceTicket.STATUS_NEW, age_days=20)


def open_dashboard(browser: HopeTestBrowser) -> None:
    browser.open_nav_section("Grievance")
    browser.click('a[data-cy="nav-Grievance Dashboard"]')
    browser.assert_exact_text("Grievance Dashboard", 'h5[data-cy="page-header-title"]')


def test_grievance_dashboard_shows_ticket_counts_and_resolution(
    login: HopeTestBrowser, dashboard_tickets: None
) -> None:
    open_dashboard(login)

    assert_counts(login, "total-number-of-tickets", "7", "2", "5")
    assert_counts(login, "total-number-of-closed-tickets", "4", "1", "3")
    assert_counts(login, "tickets-average-resolution", "26.25 days", "45 days", "20 days")


def test_closing_ticket_updates_dashboard(login: HopeTestBrowser, ticket_to_close: GrievanceTicket) -> None:
    open_dashboard(login)
    assert_counts(login, "total-number-of-tickets", "3", "1", "2")
    assert_counts(login, "total-number-of-closed-tickets", "0", "0", "0")
    assert_counts(login, "tickets-average-resolution", "0 days", "0 days", "0 days")

    login.click('a[data-cy="nav-Grievance Tickets"]')
    login.assert_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]')
    login.click(f'tr[data-cy="ticket-row-{ticket_to_close.unicef_id}"]')
    login.assert_exact_text("New", 'div[data-cy="status-container"]')
    login.wait_for_element_clickable('button[data-cy="button-assign"]').click()
    login.wait_for_element_clickable('button[data-cy="button-confirm-assign"]').click()
    login.wait_for_element_clickable('button[data-cy="button-set-to-in-progress"]').click()
    login.assert_exact_text("In Progress", 'div[data-cy="status-container"]')
    login.wait_for_element_clickable('button[data-cy="button-close-ticket"]').click()
    login.wait_for_element_clickable('button[data-cy="button-confirm"]').click()
    login.assert_exact_text("Closed", 'div[data-cy="status-container"]')

    open_dashboard(login)
    assert_counts(login, "total-number-of-tickets", "3", "1", "2")
    assert_counts(login, "total-number-of-closed-tickets", "1", "0", "1")
    assert_counts(login, "tickets-average-resolution", "20.00 days", "0 days", "20 days")
    ticket_to_close.refresh_from_db()
    assert ticket_to_close.status == GrievanceTicket.STATUS_CLOSED

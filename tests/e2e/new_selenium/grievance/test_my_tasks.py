from datetime import datetime, timedelta
from urllib.parse import urlsplit

from dateutil.relativedelta import relativedelta
from django.utils import timezone
import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.factories.account import UserFactory
from extras.test_utils.factories.core import BeneficiaryGroupFactory
from extras.test_utils.factories.grievance import GrievanceTicketFactory, MyTasksTrackingFactory
from extras.test_utils.factories.program import ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.apps.grievance.constants import PRESET_MINE, PRESET_NEEDS_ASSIGNMENT
from hope.apps.grievance.models import GrievanceTicket, MyTasksTracking
from hope.apps.grievance.utils import my_tasks_url
from hope.models import BusinessArea, Program, User

pytestmark = pytest.mark.django_db()

# --- My Tasks ------------------------------------------------------------------------
#
# The My Tasks page has three tabs: Needs Assignment (unassigned, active), Assigned To Me and
# Pending Approval (waiting for an approval the user may give). The My Tasks emails link into them
# with ?tab=; the sensitivity and overdue filters travel in the URL as ?sensitive= and ?overdue=.
# Every fixture below is one ticket placed on exactly one side of one of those axes, so each test
# can list a handful and state which of them must show.
#
# A ticket is unread when somebody else created, assigned, edited or annotated it after the user
# was last tracked (the ``tracking`` fixture) or last opened it. Unread rows and tabs carry a dot.


def _ticket(
    program: Program,
    *,
    category: int,
    issue_type: int,
    assigned_to: User | None = None,
    created_by: User | None = None,
    status: int = GrievanceTicket.STATUS_NEW,
    age: timedelta | None = None,
) -> GrievanceTicket:
    """One ticket in ``program``, optionally backdated by ``age`` so it counts as overdue.

    ``created_at`` is ``auto_now_add`` and the live server runs in its own thread, so the
    backdate is a queryset update rather than freezegun. ``unicef_id`` comes from a DB trigger.
    """
    ticket = GrievanceTicketFactory(
        business_area=program.business_area,
        category=category,
        issue_type=issue_type,
        assigned_to=assigned_to,
        created_by=created_by,
        status=status,
    )
    ticket.programs.set([program])
    if age is not None:
        GrievanceTicket.objects.filter(pk=ticket.pk).update(created_at=timezone.now() - age)
    ticket.refresh_from_db()
    return ticket


def _complaint(program: Program, **kwargs: object) -> GrievanceTicket:
    return _ticket(
        program,
        category=GrievanceTicket.CATEGORY_GRIEVANCE_COMPLAINT,
        issue_type=GrievanceTicket.ISSUE_TYPE_FSP_COMPLAINT,
        **kwargs,
    )


def _sensitive(program: Program, **kwargs: object) -> GrievanceTicket:
    return _ticket(
        program,
        category=GrievanceTicket.CATEGORY_SENSITIVE_GRIEVANCE,
        issue_type=GrievanceTicket.ISSUE_TYPE_DATA_BREACH,
        **kwargs,
    )


@pytest.fixture
def my_tasks_program(business_area: BusinessArea) -> Program:
    """Active, so the all-programmes list (``is_active_program=true``) includes its tickets."""
    beneficiary_group = BeneficiaryGroupFactory(
        name="My Tasks Household Group",
        group_label="Household",
        group_label_plural="Households",
        member_label="Individual",
        member_label_plural="Individuals",
    )
    return ProgramFactory(
        name="My Tasks Program",
        status=Program.ACTIVE,
        business_area=business_area,
        beneficiary_group=beneficiary_group,
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )


@pytest.fixture
def other_user() -> User:
    return UserFactory()


@pytest.fixture
def unassigned_complaint(my_tasks_program: Program) -> GrievanceTicket:
    return _complaint(my_tasks_program)


@pytest.fixture
def unassigned_sensitive(my_tasks_program: Program) -> GrievanceTicket:
    return _sensitive(my_tasks_program)


@pytest.fixture
def unassigned_closed(my_tasks_program: Program) -> GrievanceTicket:
    """Closed without ever being assigned - Needs Assignment must never offer it."""
    return _complaint(my_tasks_program, status=GrievanceTicket.STATUS_CLOSED)


@pytest.fixture
def unassigned_in_other_program(business_area: BusinessArea) -> GrievanceTicket:
    """An unassigned ticket in a second active programme.

    The all-programmes page lists it; the programme-scoped page must not.
    """
    other_program = ProgramFactory(
        name="Other My Tasks Program",
        status=Program.ACTIVE,
        business_area=business_area,
        start_date=datetime.now() - relativedelta(months=1),
        end_date=datetime.now() + relativedelta(months=1),
    )
    return _complaint(other_program)


@pytest.fixture
def my_complaint(my_tasks_program: Program, me: User) -> GrievanceTicket:
    return _complaint(my_tasks_program, assigned_to=me, status=GrievanceTicket.STATUS_ASSIGNED)


@pytest.fixture
def my_sensitive(my_tasks_program: Program, me: User) -> GrievanceTicket:
    return _sensitive(my_tasks_program, assigned_to=me, status=GrievanceTicket.STATUS_ASSIGNED)


@pytest.fixture
def my_closed(my_tasks_program: Program, me: User) -> GrievanceTicket:
    """Hidden by the default "Active Tickets" status filter."""
    return _complaint(my_tasks_program, assigned_to=me, status=GrievanceTicket.STATUS_CLOSED)


@pytest.fixture
def my_overdue_complaint(my_tasks_program: Program, me: User) -> GrievanceTicket:
    """Past the 30-day default threshold for non-sensitive tickets."""
    return _complaint(
        my_tasks_program,
        assigned_to=me,
        status=GrievanceTicket.STATUS_ASSIGNED,
        age=timedelta(days=40),
    )


@pytest.fixture
def my_recent_sensitive_overdue(my_tasks_program: Program, me: User) -> GrievanceTicket:
    """Past the 1-day sensitive threshold but well inside the 30-day one.

    Only listed as overdue if the filter applies the threshold of the ticket's own category.
    """
    return _sensitive(
        my_tasks_program,
        assigned_to=me,
        status=GrievanceTicket.STATUS_ASSIGNED,
        age=timedelta(days=2),
    )


@pytest.fixture
def someone_elses_complaint(my_tasks_program: Program, other_user: User) -> GrievanceTicket:
    return _complaint(my_tasks_program, assigned_to=other_user, status=GrievanceTicket.STATUS_ASSIGNED)


@pytest.fixture
def restricted_user_complaint(my_tasks_program: Program, user_with_no_permissions: User) -> GrievanceTicket:
    """Assigned to the user who holds only the non-sensitive grant."""
    return _complaint(my_tasks_program, assigned_to=user_with_no_permissions, status=GrievanceTicket.STATUS_ASSIGNED)


@pytest.fixture
def restricted_user_sensitive(my_tasks_program: Program, user_with_no_permissions: User) -> GrievanceTicket:
    """Assigned to the same user, who must never see it."""
    return _sensitive(my_tasks_program, assigned_to=user_with_no_permissions, status=GrievanceTicket.STATUS_ASSIGNED)


@pytest.fixture
def for_approval_complaint(my_tasks_program: Program, other_user: User) -> GrievanceTicket:
    """Waiting for approval; a complaint is approved by whoever may close tickets."""
    return _complaint(my_tasks_program, assigned_to=other_user, status=GrievanceTicket.STATUS_FOR_APPROVAL)


@pytest.fixture
def restricted_user_for_approval(my_tasks_program: Program, user_with_no_permissions: User) -> GrievanceTicket:
    return _complaint(
        my_tasks_program, assigned_to=user_with_no_permissions, status=GrievanceTicket.STATUS_FOR_APPROVAL
    )


@pytest.fixture
def tracking(me: User, business_area: BusinessArea) -> MyTasksTracking:
    """Tracking that started yesterday, so a ticket created now by somebody else is unread.

    Without it the first page visit starts the tracking, after every ticket of the test exists.
    """
    tracking = MyTasksTrackingFactory(user=me, business_area=business_area)
    MyTasksTracking.objects.filter(pk=tracking.pk).update(created_at=timezone.now() - timedelta(days=1))
    return tracking


@pytest.fixture
def unread_complaint(
    my_tasks_program: Program, me: User, other_user: User, tracking: MyTasksTracking
) -> GrievanceTicket:
    """Created today by a colleague and assigned to me."""
    return _complaint(my_tasks_program, assigned_to=me, created_by=other_user, status=GrievanceTicket.STATUS_ASSIGNED)


@pytest.fixture
def unread_sensitive(
    my_tasks_program: Program, me: User, other_user: User, tracking: MyTasksTracking
) -> GrievanceTicket:
    return _sensitive(my_tasks_program, assigned_to=me, created_by=other_user, status=GrievanceTicket.STATUS_ASSIGNED)


@pytest.fixture
def complaint_from_before_tracking(
    my_tasks_program: Program, me: User, other_user: User, tracking: MyTasksTracking
) -> GrievanceTicket:
    """Created by a colleague two days ago, before the tracking started: nothing new to read."""
    return _complaint(
        my_tasks_program,
        assigned_to=me,
        created_by=other_user,
        status=GrievanceTicket.STATUS_ASSIGNED,
        age=timedelta(days=2),
    )


def _open(browser: HopeTestBrowser, business_area: BusinessArea, query: str = "") -> None:
    browser.open(f"/{business_area.slug}/programs/all/grievance/my-tasks{query}")
    browser.assert_exact_text("My Tasks", 'h5[data-cy="page-header-title"]', timeout=60)


def _open_url(browser: HopeTestBrowser, url: str) -> None:
    """Open an absolute My Tasks URL (as the email carries it), minus the host the live server replaces."""
    parts = urlsplit(url)
    browser.open(f"{parts.path}?{parts.query}")
    browser.assert_exact_text("My Tasks", 'h5[data-cy="page-header-title"]', timeout=60)


def _wait_for_rows(browser: HopeTestBrowser, *tickets: GrievanceTicket) -> None:
    """Wait until the list holds exactly ``tickets``.

    The rows of the previous query stay on screen under a progress bar while the next one loads,
    so the bar going away is what says the new rows have arrived - the count alone can be the
    same before and after. The count comes from a separate query, hence its own wait. MUI writes
    it with an en dash.
    """
    browser.wait_for_element_absent('[data-cy="table-fetching-progress"]', timeout=30)
    browser.assert_exact_text(f"Rows per page:\n10\n1–{len(tickets)} of {len(tickets)}", '[data-cy="table-pagination"]')
    # The ID is the second cell: the first holds the checkbox.
    shown = [cell.text for cell in browser.find_elements('tbody tr[role="checkbox"] td:nth-child(2)')]
    assert sorted(shown) == sorted(ticket.unicef_id for ticket in tickets)


def _pick_filter(browser: HopeTestBrowser, selector: str, option: str) -> None:
    browser.click(selector)
    browser.select_listbox_element(option)


def _apply(browser: HopeTestBrowser) -> None:
    browser.click('button[data-cy="button-filters-apply"]')


def _tick(browser: HopeTestBrowser, ticket: GrievanceTicket) -> None:
    """Select a row. MUI renders the native checkbox with opacity 0, hence js_click."""
    browser.js_click(f'[data-cy="ticket-row-{ticket.unicef_id}"] input[type="checkbox"]')


def _unread_row(ticket: GrievanceTicket) -> str:
    return f'[data-cy="ticket-row-{ticket.unicef_id}"][data-unread="true"]'


# --- Navigation ----------------------------------------------------------------------


@pytest.mark.usefixtures("unassigned_complaint")
def test_my_tasks_button_opens_the_page_from_the_ticket_list(
    login: HopeTestBrowser, business_area: BusinessArea
) -> None:
    login.open(f"/{business_area.slug}/programs/all/grievance/tickets/user-generated")
    login.assert_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]', timeout=60)

    login.click('button[data-cy="button-my-tasks"]')

    login.assert_exact_text("My Tasks", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("My Tasks", '[data-cy="table-title"]')
    # A bare /my-tasks gets its tab written into the URL, so the page is shareable as opened.
    login.assert_true("tab=needs-assignment" in login.get_current_url())
    login.assert_element('[data-cy="tab-needs-assignment"][aria-selected="true"]')


# --- Needs Assignment ----------------------------------------------------------------


@pytest.mark.usefixtures("unassigned_closed", "my_complaint")
def test_needs_assignment_lists_only_unassigned_active_tickets(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    unassigned_complaint: GrievanceTicket,
    unassigned_sensitive: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=needs-assignment")

    _wait_for_rows(login, unassigned_complaint, unassigned_sensitive)


@pytest.mark.usefixtures("unassigned_complaint", "my_complaint")
def test_needs_assignment_hides_status_filter_and_bulk_close(
    login: HopeTestBrowser, business_area: BusinessArea
) -> None:
    _open(login, business_area, "?tab=needs-assignment")
    login.wait_for_element_visible('div[data-cy="filters-overdue"]')

    # Every ticket here is unassigned and active: no status to choose, nothing closable.
    login.assert_element_absent('div[data-cy="filters-active-tickets"]')
    login.assert_element_absent('button[data-cy="button-close tickets"]')

    login.click('[data-cy="tab-mine"]')

    login.wait_for_element_visible('div[data-cy="filters-active-tickets"]')
    login.wait_for_element_visible('button[data-cy="button-close tickets"]')


# --- Assigned To Me ------------------------------------------------------------------


@pytest.mark.usefixtures("my_closed", "someone_elses_complaint", "unassigned_complaint")
def test_assigned_to_me_lists_only_my_active_tickets(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
    my_sensitive: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")

    _wait_for_rows(login, my_complaint, my_sensitive)


def test_assigned_to_me_all_tickets_includes_closed(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
    my_closed: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, my_complaint)

    _pick_filter(login, 'div[data-cy="filters-active-tickets"]', "All Tickets")
    _apply(login)

    _wait_for_rows(login, my_complaint, my_closed)


# --- Pending Approval ----------------------------------------------------------------


@pytest.mark.usefixtures("my_complaint", "unassigned_complaint")
def test_pending_approval_lists_only_tickets_waiting_for_approval(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    for_approval_complaint: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=pending-approval")

    login.assert_element('[data-cy="tab-pending-approval"][aria-selected="true"]')
    _wait_for_rows(login, for_approval_complaint)
    # Every ticket here waits for approval, so there is no status to choose.
    login.assert_element_absent('div[data-cy="filters-active-tickets"]')


# --- Sensitivity filter --------------------------------------------------------------


def test_sensitive_filter_lists_only_sensitive_tickets(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
    my_sensitive: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, my_complaint, my_sensitive)

    _pick_filter(login, 'div[data-cy="filters-sensitive"]', "Sensitive")

    # The category is settled, so its select gives way to the sensitive issue types.
    login.wait_for_element_visible('div[data-cy="filters-issue-type"]')
    login.assert_element_absent('div[data-cy="filters-category"]')

    _apply(login)

    _wait_for_rows(login, my_sensitive)


def test_non_sensitive_filter_excludes_sensitive_tickets(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
    my_sensitive: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, my_complaint, my_sensitive)

    _pick_filter(login, 'div[data-cy="filters-sensitive"]', "Non-Sensitive")
    _apply(login)

    _wait_for_rows(login, my_complaint)
    login.assert_element_visible('div[data-cy="filters-category"]')


# --- Overdue filter ------------------------------------------------------------------


def test_overdue_filter_uses_the_per_category_threshold(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
    my_overdue_complaint: GrievanceTicket,
    my_recent_sensitive_overdue: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, my_complaint, my_overdue_complaint, my_recent_sensitive_overdue)

    _pick_filter(login, 'div[data-cy="filters-overdue"]', "Overdue Only")
    _apply(login)

    # Two days is overdue for a sensitive ticket and not for a complaint.
    _wait_for_rows(login, my_overdue_complaint, my_recent_sensitive_overdue)


def test_list_is_ordered_by_total_days_descending(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
    my_overdue_complaint: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, my_complaint, my_overdue_complaint)

    login.assert_exact_text(my_overdue_complaint.unicef_id, 'tbody tr[role="checkbox"]:first-child td:nth-child(2)')


@pytest.mark.usefixtures("my_complaint")
def test_my_tasks_uses_the_narrow_column_set(login: HopeTestBrowser, business_area: BusinessArea) -> None:
    _open(login, business_area, "?tab=mine")
    login.wait_for_element_visible('th[data-cy="totalDays"]')

    # Across every programme the list gains a Programmes column, whatever the page asked for.
    login.assert_element_visible('th[data-cy="programs"]')
    # Each tab already pins the assignee and the status, so those columns carry nothing.
    login.assert_element_absent('th[data-cy="status"]')
    login.assert_element_absent('th[data-cy="assignedTo"]')


@pytest.mark.usefixtures("unassigned_in_other_program")
def test_program_scoped_page_lists_only_that_programs_tickets(
    login: HopeTestBrowser,
    my_tasks_program: Program,
    unassigned_complaint: GrievanceTicket,
) -> None:
    # Where the ticket list's My Tasks button lands while a programme is selected: a different
    # endpoint from the all-programmes page, with the tab's pinned params on top of the programme.
    login.open(f"/{my_tasks_program.business_area.slug}/programs/{my_tasks_program.code}/grievance/my-tasks")
    login.assert_exact_text("My Tasks", 'h5[data-cy="page-header-title"]', timeout=60)

    _wait_for_rows(login, unassigned_complaint)
    login.assert_element_absent('th[data-cy="programs"]')


# --- URL parameters ------------------------------------------------------------------


@pytest.mark.usefixtures("my_sensitive", "my_overdue_complaint")
def test_url_with_overdue_and_sensitive_lands_on_the_filtered_mine_tab(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_recent_sensitive_overdue: GrievanceTicket,
) -> None:
    _open_url(login, f"{my_tasks_url(business_area, PRESET_MINE)}&overdue=true&sensitive=true")

    login.assert_element('[data-cy="tab-mine"][aria-selected="true"]')
    login.assert_exact_text("Overdue Only", 'div[data-cy="filters-overdue"]')
    login.assert_exact_text("Sensitive", 'div[data-cy="filters-sensitive"]')
    login.assert_element_absent('div[data-cy="filters-category"]')
    _wait_for_rows(login, my_recent_sensitive_overdue)


@pytest.mark.usefixtures("unassigned_sensitive", "my_complaint")
def test_email_link_selects_the_needs_assignment_tab(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    unassigned_complaint: GrievanceTicket,
) -> None:
    _open_url(login, f"{my_tasks_url(business_area, PRESET_NEEDS_ASSIGNMENT)}&sensitive=false")

    login.assert_element('[data-cy="tab-needs-assignment"][aria-selected="true"]')
    login.assert_exact_text("Non-Sensitive", 'div[data-cy="filters-sensitive"]')
    _wait_for_rows(login, unassigned_complaint)


# --- Cross-tab state -----------------------------------------------------------------


@pytest.mark.usefixtures("unassigned_complaint")
def test_tab_switch_clears_category_but_keeps_overdue(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_overdue_complaint: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine&overdue=true")
    _wait_for_rows(login, my_overdue_complaint)

    _pick_filter(login, 'div[data-cy="filters-category"]', "Grievance Complaint")
    _apply(login)
    _wait_for_rows(login, my_overdue_complaint)
    login.assert_true("category=" in login.get_current_url())

    login.click('[data-cy="tab-needs-assignment"]')
    login.wait_for_element_visible('[data-cy="tab-needs-assignment"][aria-selected="true"]')

    # The category belonged to the previous tab's list; the overdue narrowing is the reader's own.
    url = login.get_current_url()
    login.assert_true("tab=needs-assignment" in url)
    login.assert_true("overdue=true" in url)
    login.assert_true("category=" not in url)
    login.assert_exact_text("Overdue Only", 'div[data-cy="filters-overdue"]')
    login.assert_text_not_visible("Grievance Complaint", 'div[data-cy="filters-category"]')


@pytest.mark.usefixtures("unassigned_complaint")
def test_clear_filters_drops_overdue_and_sensitive(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
    my_recent_sensitive_overdue: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine&overdue=true&sensitive=true")
    _wait_for_rows(login, my_recent_sensitive_overdue)

    login.click('button[data-cy="button-filters-clear"]')

    # Overdue has to clear to "unset", not to false - `overdue=false` would be its own filter.
    _wait_for_rows(login, my_complaint, my_recent_sensitive_overdue)
    login.assert_exact_text("All Tickets", 'div[data-cy="filters-overdue"]')
    login.assert_exact_text("All Categories", 'div[data-cy="filters-sensitive"]')
    url = login.get_current_url()
    login.assert_true("tab=mine" in url)
    login.assert_true("overdue=" not in url)
    login.assert_true("sensitive=" not in url)


# --- Bulk actions --------------------------------------------------------------------


@pytest.mark.usefixtures("unassigned_sensitive")
def test_bulk_assign_moves_the_ticket_to_assigned_to_me(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    me: User,
    unassigned_complaint: GrievanceTicket,
    unassigned_sensitive: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=needs-assignment")
    _wait_for_rows(login, unassigned_complaint, unassigned_sensitive)

    _tick(login, unassigned_complaint)
    login.wait_for_element_clickable('button[data-cy="button-Assign"]').click()
    login.wait_for_text(unassigned_complaint.unicef_id, '[data-cy="selected-tickets"]')
    login.click('[data-cy="dropdown"] [data-cy="assigned-to-dropdown"] input')
    login.select_listbox_element(me.email)
    login.click('button[data-cy="button-save"]')

    # The tab lists unassigned tickets only, so the assigned one leaves it...
    _wait_for_rows(login, unassigned_sensitive)
    # ...and turns up on the other tab, now carrying the assignee.
    login.click('[data-cy="tab-mine"]')
    _wait_for_rows(login, unassigned_complaint)
    unassigned_complaint.refresh_from_db()
    assert str(unassigned_complaint.assigned_to_id) == str(me.id)


@pytest.mark.usefixtures("unassigned_complaint")
def test_selection_is_dropped_when_the_query_changes(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    my_complaint: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, my_complaint)

    _tick(login, my_complaint)
    login.wait_for_element_clickable('button[data-cy="button-Assign"]')

    login.click('[data-cy="tab-needs-assignment"]')

    # A ticket ticked on the previous list is no longer on screen and must not ride along into
    # the next bulk action, so the action goes back to having nothing to act on.
    login.wait_for_element_visible('[data-cy="tab-needs-assignment"][aria-selected="true"]')
    login.wait_for_element_present('button[data-cy="button-Assign"][disabled]')


# --- Unread --------------------------------------------------------------------------


def test_a_colleagues_ticket_is_unread_and_an_older_one_is_not(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    unread_complaint: GrievanceTicket,
    complaint_from_before_tracking: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, unread_complaint, complaint_from_before_tracking)

    login.wait_for_element_present(_unread_row(unread_complaint))
    login.assert_element_present(f'{_unread_row(unread_complaint)} [data-cy="ticket-unread-dot"]')
    login.assert_element_absent(_unread_row(complaint_from_before_tracking))
    login.assert_element_present('[data-cy="tab-unread-dot-mine"]')
    login.assert_element_absent('[data-cy="tab-unread-dot-needs-assignment"]')


def test_opening_the_ticket_clears_its_highlight(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    unread_complaint: GrievanceTicket,
    complaint_from_before_tracking: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    login.wait_for_element_present(_unread_row(unread_complaint))

    # The first cell is the checkbox, which swallows the click; the ID cell opens the ticket.
    login.click(f'[data-cy="ticket-row-{unread_complaint.unicef_id}"] td:nth-child(2)')
    login.assert_exact_text(f"Ticket ID: {unread_complaint.unicef_id}", 'h5[data-cy="page-header-title"]')
    login.go_back()

    # Opening the ticket marked it seen, and the list is fetched again on the way back.
    _wait_for_rows(login, unread_complaint, complaint_from_before_tracking)
    login.wait_for_element_absent(_unread_row(unread_complaint))
    login.assert_element_absent('[data-cy="tab-unread-dot-mine"]')


@pytest.mark.usefixtures("complaint_from_before_tracking")
def test_mark_all_as_read_clears_the_tab(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    unread_complaint: GrievanceTicket,
    unread_sensitive: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    login.wait_for_element_present(_unread_row(unread_complaint))
    login.wait_for_element_present(_unread_row(unread_sensitive))

    login.click('button[data-cy="button-mark-all-read"]')

    login.wait_for_element_absent(_unread_row(unread_complaint))
    login.assert_element_absent(_unread_row(unread_sensitive))
    login.assert_element_absent('[data-cy="tab-unread-dot-mine"]')
    # Nothing left to mark, so the button has nothing to do.
    login.wait_for_element_present('button[data-cy="button-mark-all-read"][disabled]')


def test_only_unread_filter_hides_the_read_rows(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    unread_complaint: GrievanceTicket,
    complaint_from_before_tracking: GrievanceTicket,
) -> None:
    _open(login, business_area, "?tab=mine")
    _wait_for_rows(login, unread_complaint, complaint_from_before_tracking)

    login.check_checkbox('[data-cy="filters-unread"]')
    _apply(login)

    _wait_for_rows(login, unread_complaint)
    login.assert_true("unread=true" in login.get_current_url())


# --- Permissions ---------------------------------------------------------------------


@pytest.mark.usefixtures("restricted_user_sensitive")
def test_user_without_assign_permission_only_gets_assigned_to_me(
    browser: HopeTestBrowser,
    business_area: BusinessArea,
    user_with_no_permissions: User,
    restricted_user_complaint: GrievanceTicket,
) -> None:
    # The programme grant is what the app shell needs to list programmes at all; without it the
    # global 403 handler replaces every page.
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE,
    ):
        browser.login(username="noperm_user", wait_for_drawer=False)
        _open(browser, business_area)

        browser.wait_for_element_visible('[data-cy="tab-mine"]')
        browser.assert_element_absent('[data-cy="tab-needs-assignment"]')
        browser.assert_element_absent('[data-cy="tab-pending-approval"]')
        # Holding only the non-sensitive grant leaves nothing to choose, so the filter is gone
        # and the sensitive ticket with it.
        browser.assert_element_absent('div[data-cy="filters-sensitive"]')
        _wait_for_rows(browser, restricted_user_complaint)


@pytest.mark.usefixtures("restricted_user_complaint")
def test_user_who_may_close_tickets_gets_pending_approval(
    browser: HopeTestBrowser,
    business_area: BusinessArea,
    user_with_no_permissions: User,
    restricted_user_for_approval: GrievanceTicket,
) -> None:
    # A complaint has no approve permission of its own: whoever may close it approves it.
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS,
        Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE,
        Permissions.GRIEVANCES_CLOSE_TICKET_EXCLUDING_FEEDBACK,
    ):
        browser.login(username="noperm_user", wait_for_drawer=False)
        _open(browser, business_area, "?tab=pending-approval")

        browser.wait_for_element_visible('[data-cy="tab-pending-approval"][aria-selected="true"]')
        _wait_for_rows(browser, restricted_user_for_approval)


def test_user_with_no_my_tasks_permissions_is_denied(
    browser: HopeTestBrowser,
    business_area: BusinessArea,
    user_with_no_permissions: User,
) -> None:
    # A user who can open the app but holds neither My Tasks grant. (With no permissions at all the
    # page never leaves its loading state, and without the programme grant the shell itself 403s.)
    with grant_permission(user_with_no_permissions, business_area, Permissions.PROGRAMME_VIEW_LIST_AND_DETAILS):
        browser.login(username="noperm_user", wait_for_drawer=False)
        browser.open(f"/{business_area.slug}/programs/all/grievance/my-tasks")

        browser.assert_exact_text("Permission Denied", 'div[data-cy="permission-denied-title"]', timeout=60)
        # The page joins every tab's permission list, so names repeat: compare the distinct names.
        shown = browser.get_text('div[data-cy="permission-denied-permission"]').split(", ")
        assert set(shown) == {
            "GRIEVANCES_APPROVE_DATA_CHANGE",
            "GRIEVANCES_APPROVE_DATA_CHANGE_AS_CREATOR",
            "GRIEVANCES_APPROVE_DATA_CHANGE_AS_OWNER",
            "GRIEVANCES_APPROVE_FLAG_AND_DEDUPE",
            "GRIEVANCES_APPROVE_FLAG_AND_DEDUPE_AS_CREATOR",
            "GRIEVANCES_APPROVE_FLAG_AND_DEDUPE_AS_OWNER",
            "GRIEVANCES_APPROVE_PAYMENT_VERIFICATION",
            "GRIEVANCES_APPROVE_PAYMENT_VERIFICATION_AS_CREATOR",
            "GRIEVANCES_APPROVE_PAYMENT_VERIFICATION_AS_OWNER",
            "GRIEVANCES_CLOSE_TICKET_EXCLUDING_FEEDBACK",
            "GRIEVANCES_CLOSE_TICKET_EXCLUDING_FEEDBACK_AS_CREATOR",
            "GRIEVANCES_CLOSE_TICKET_EXCLUDING_FEEDBACK_AS_OWNER",
            "GRIEVANCES_CLOSE_TICKET_FEEDBACK",
            "GRIEVANCES_CLOSE_TICKET_FEEDBACK_AS_CREATOR",
            "GRIEVANCES_CLOSE_TICKET_FEEDBACK_AS_OWNER",
            "GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE",
            "GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE_AS_CREATOR",
            "GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE_AS_OWNER",
            "GRIEVANCES_VIEW_LIST_SENSITIVE",
            "GRIEVANCES_VIEW_LIST_SENSITIVE_AS_CREATOR",
            "GRIEVANCES_VIEW_LIST_SENSITIVE_AS_OWNER",
            "GRIEVANCE_ASSIGN",
        }

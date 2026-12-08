from collections.abc import Callable

import pytest

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.apps.grievance.models import GrievanceTicket
from hope.models import BusinessArea, Household, Payment, User

from .conftest import (
    DESCRIPTION,
    DIALOG_SUBMIT,
    DOCUMENT_EXAMPLE,
    GRIEVANCE_PROGRAM_NAME,
    LOOK_UP_HOUSEHOLD,
    NEXT,
    choose_ticket_type,
    give_consent,
    look_up_button,
    select_household,
    select_household_and_member,
    start_new_ticket,
)

LINKED_TICKET_ID = 'span[data-cy="linked-ticket-id"]'
SELECT_ALL = 'span[data-cy="checkbox-select-all"]'

pytestmark = pytest.mark.django_db()


@pytest.mark.usefixtures("social_worker_program")
def test_create_new_ticket_referral(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        Permissions.GRIEVANCES_VIEW_LIST_EXCLUDING_SENSITIVE,
        Permissions.GRIEVANCES_CREATE,
        Permissions.GRIEVANCES_VIEW_DETAILS_EXCLUDING_SENSITIVE,
        Permissions.GEO_VIEW_LIST,
        Permissions.RDI_VIEW_DETAILS,
        Permissions.POPULATION_VIEW_INDIVIDUALS_LIST,
        Permissions.POPULATION_VIEW_INDIVIDUALS_DETAILS,
    ):
        browser.login(username="noperm_user", wait_for_drawer=False)
        browser.open(f"/{business_area.slug}/programs/all/grievance/tickets/user-generated")
        browser.wait_for_exact_text("Grievance Tickets", 'h5[data-cy="page-header-title"]', timeout=60)

        browser.click('a[data-cy="button-new-ticket"]')
        browser.select_dropdown_option("category", "Referral")
        browser.click('button[data-cy="button-submit"]')

        browser.wait_for_ready_state_complete()
        browser.wait_for_element_visible('button[data-cy="look-up-household"]').click()
        browser.assert_exact_text(
            "No results\nTry adjusting your search or your filters to find what you are looking for.",
            '[data-cy="table-row"]',
        )

        browser.click('button[data-cy="button-submit"]')
        browser.wait_for_ready_state_complete()
        browser.check_checkbox('[data-cy="input-consent"]')
        browser.click('button[data-cy="button-submit"]')
        browser.type('textarea[name="description"]', "Happy path test 1234!")
        browser.click('button[data-cy="button-submit"]')

        browser.assert_exact_text("Happy path test 1234!", 'div[data-cy="label-Description"]')
        browser.assert_exact_text("Referral", 'div[data-cy="label-Category"]')
        browser.assert_exact_text("New", 'div[data-cy="label-Status"]')
        browser.assert_exact_text("Not set", 'div[data-cy="label-Priority"]')
        browser.assert_exact_text("Not set", 'div[data-cy="label-Urgency"]')


@pytest.mark.parametrize(
    ("category", "issue_type", "select"),
    [
        pytest.param("Sensitive Grievance", "Miscellaneous", select_household_and_member, id="sensitive-miscellaneous"),
        pytest.param(
            "Sensitive Grievance", "Personal disputes", select_household_and_member, id="sensitive-personal-disputes"
        ),
        pytest.param("Grievance Complaint", "Other Complaint", select_household_and_member, id="complaint-other"),
        pytest.param(
            "Grievance Complaint",
            "Registration Related Complaint",
            select_household_and_member,
            id="complaint-registration",
        ),
        pytest.param("Grievance Complaint", "FSP Related Complaint", select_household_and_member, id="complaint-fsp"),
        pytest.param("Data Change", "Withdraw Member", select_household_and_member, id="withdraw-member"),
        pytest.param("Data Change", "Withdraw Group", select_household, id="withdraw-group"),
    ],
)
def test_create_new_ticket(
    login: HopeTestBrowser,
    ticket_household: Household,
    category: str,
    issue_type: str,
    select: Callable[[HopeTestBrowser, Household], None],
) -> None:
    start_new_ticket(login)
    choose_ticket_type(login, category, issue_type)
    select(login, ticket_household)
    give_consent(login)
    login.type(DESCRIPTION, "Happy path test 1234!")
    login.click('div[data-cy="select-submissionChannel"]')
    login.select_listbox_element("Call Center")
    login.assert_exact_text("Call Center", 'div[data-cy="select-submissionChannel"]')
    login.click(NEXT)

    login.assert_exact_text("Happy path test 1234!", 'div[data-cy="label-Description"]')
    login.assert_exact_text(GRIEVANCE_PROGRAM_NAME, 'div[data-cy="label-Programme"]')
    login.assert_exact_text("Test Selenium", 'div[data-cy="label-Created By"]')
    login.assert_exact_text(category, 'div[data-cy="label-Category"]')
    login.assert_exact_text(issue_type, 'div[data-cy="label-Issue Type"]')
    login.assert_exact_text("New", 'div[data-cy="label-Status"]')
    login.assert_exact_text("Not set", 'div[data-cy="label-Priority"]')
    login.assert_exact_text("Not set", 'div[data-cy="label-Urgency"]')
    login.assert_exact_text("Call Center", 'div[data-cy="label-Submission Channel"]')


@pytest.mark.usefixtures("social_worker_household")
def test_social_worker_programme_disables_household_data_change_types(login: HopeTestBrowser) -> None:
    login.select_global_program("Social Program")
    start_new_ticket(login)
    login.select_dropdown_option("category", "Data Change")
    login.click('[data-cy="select-issueType"]')

    option = 'ul[role="listbox"] li:nth-of-type({})'
    login.assert_exact_text("Household Data Update", option.format(1))
    login.assert_exact_text("Individual Data Update", option.format(2))
    login.assert_exact_text("Withdraw Individual", option.format(3))
    login.assert_exact_text("Add Individual", option.format(4))
    login.assert_exact_text("Withdraw Household", option.format(5))
    login.assert_exact_text("Update Delegate", option.format(6))
    login.assert_element_absent(option.format(7))
    login.assert_attribute(option.format(1), "aria-disabled", "true")
    login.assert_attribute(option.format(4), "aria-disabled", "true")
    login.assert_attribute(option.format(5), "aria-disabled", "true")
    login.assert_element_absent('ul[role="listbox"] li[aria-disabled="true"]:nth-of-type(2)')
    login.assert_element_absent('ul[role="listbox"] li[aria-disabled="true"]:nth-of-type(3)')
    login.assert_element_absent('ul[role="listbox"] li[aria-disabled="true"]:nth-of-type(6)')


@pytest.mark.usefixtures("ticket_household")
def test_create_partner_related_complaint(login: HopeTestBrowser) -> None:
    start_new_ticket(login)
    choose_ticket_type(login, "Grievance Complaint", "Partner Related Complaint")
    give_consent(login)
    login.select_dropdown_option("partner", "UNICEF HQ")
    login.type(DESCRIPTION, "Test !@#$ OK")
    login.click(NEXT)

    login.assert_exact_text("UNICEF HQ", 'div[data-cy="label-Partner"]')
    ticket = GrievanceTicket.objects.get(description="Test !@#$ OK")
    assert ticket.issue_type == GrievanceTicket.ISSUE_TYPE_PARTNER_COMPLAINT
    assert ticket.partner.name == "UNICEF HQ"


def test_create_payment_related_complaint(
    login: HopeTestBrowser,
    ticket_household: Household,
    ticket_payment: Payment,
) -> None:
    start_new_ticket(login)
    choose_ticket_type(login, "Grievance Complaint", "Payment Related Complaint")
    select_household(login, ticket_household)
    give_consent(login)
    login.type(DESCRIPTION, "TEST Payment Related Complaint")
    login.click(look_up_button("Look up Payment Record"))
    login.check_checkbox(SELECT_ALL)
    login.click(DIALOG_SUBMIT)
    login.assert_exact_text(ticket_payment.unicef_id, 'span[data-cy="payment-record"]')
    login.click(NEXT)

    login.assert_exact_text(ticket_payment.unicef_id, 'div[data-cy="label-Payment ID"]')
    ticket = GrievanceTicket.objects.get(description="TEST Payment Related Complaint")
    assert ticket.complaint_ticket_details.payment == ticket_payment


@pytest.mark.usefixtures("ticket_household")
def test_create_ticket_with_linked_ticket(login: HopeTestBrowser, linkable_referral: GrievanceTicket) -> None:
    start_new_ticket(login)
    login.select_dropdown_option("category", "Referral")
    login.click(NEXT)
    login.wait_for_element_visible(LOOK_UP_HOUSEHOLD)
    give_consent(login)
    login.type(DESCRIPTION, "TEST Linked Ticket")

    login.click(look_up_button("Look up Linked Ticket"))
    login.check_checkbox(SELECT_ALL)
    login.click(DIALOG_SUBMIT)
    login.assert_exact_text(linkable_referral.unicef_id, LINKED_TICKET_ID)
    login.click('svg[data-cy="button-edit"]')
    login.click(DIALOG_SUBMIT)
    login.click('svg[data-cy="button-delete"]')
    login.assert_element_absent(LINKED_TICKET_ID)

    login.click(look_up_button("Look up Linked Ticket"))
    login.check_checkbox(SELECT_ALL)
    login.click(DIALOG_SUBMIT)
    login.assert_exact_text(linkable_referral.unicef_id, LINKED_TICKET_ID)
    login.click(NEXT)

    login.assert_exact_text(linkable_referral.unicef_id, 'div[data-cy="label-Tickets"]')
    ticket = GrievanceTicket.objects.get(description="TEST Linked Ticket")
    assert list(ticket.linked_tickets.all()) == [linkable_referral]


@pytest.mark.usefixtures("ticket_household")
def test_create_ticket_with_supporting_document(login: HopeTestBrowser) -> None:
    start_new_ticket(login)
    login.select_dropdown_option("category", "Referral")
    login.click(NEXT)
    login.wait_for_element_visible(LOOK_UP_HOUSEHOLD)
    give_consent(login)
    login.type(DESCRIPTION, "Ticket with a document")
    login.click('button[data-cy="add-documentation"]')
    login.type('input[data-cy="input-documentation[0].name"]', "example")
    login.choose_file('input[type="file"]', DOCUMENT_EXAMPLE)
    login.click(NEXT)

    show_photo = 'a[data-cy="link-show-photo"]'
    login.assert_exact_text("example", show_photo)
    login.click(show_photo)
    login.click('button[data-cy="button-rotate-image"]')
    login.click('button[data-cy="button-cancel"]')
    login.assert_exact_text("example", show_photo)
    ticket = GrievanceTicket.objects.get(description="Ticket with a document")
    assert list(ticket.support_documents.values_list("name", flat=True)) == ["example"]


def test_next_is_disabled_until_category_is_selected(login: HopeTestBrowser) -> None:
    start_new_ticket(login)

    login.assert_attribute(NEXT, "disabled")
    login.assert_element_absent(LOOK_UP_HOUSEHOLD)

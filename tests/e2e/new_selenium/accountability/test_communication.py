import pytest

from e2e.new_selenium.accountability.conftest import (
    TARGET_POPULATION_NAME,
    assert_exact_texts,
    open_accountability_page,
)
from extras.test_utils.factories import CommunicationMessageFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import Message, PaymentPlan, Program, User

pytestmark = pytest.mark.django_db()

MESSAGE_TITLE = "You got credit of USD 100"
MESSAGE_BODY = "Greetings, we have sent you USD 100 in your registered account on 2022-09-19 20:00:00 UTC"


@pytest.fixture
def message(program: Program, target_population: PaymentPlan, author: User) -> Message:
    return CommunicationMessageFactory(
        title=MESSAGE_TITLE,
        body=MESSAGE_BODY,
        business_area=program.business_area,
        program=program,
        payment_plan=target_population,
        created_by=author,
    )


def test_communication_list_shows_message(message: Message, program: Program, login: HopeTestBrowser) -> None:
    open_accountability_page(login, program, "Communication")

    login.assert_exact_text("NEW MESSAGE", 'a[data-cy="button-communication-create-new"]')
    assert_exact_texts(
        login,
        {
            'div[data-cy="filters-target-population-autocomplete"]': "Target Population",
            'div[data-cy="Target Population-input"]': "Target Population",
            'div[data-cy="filters-created-by-autocomplete"]': "Created by",
            'div[data-cy="Created by-input"]': "Created by",
            'div[data-cy="filters-creation-date-from"]': "From",
            'div[data-cy="filters-creation-date-to"]': "To",
            'button[data-cy="button-filters-clear"]': "CLEAR",
            'button[data-cy="button-filters-apply"]': "APPLY",
        },
    )
    login.assert_exact_text("Messages List", 'h6[data-cy="table-title"]')
    login.assert_exact_text(
        "Message ID\nTitle\nNumber of Recipients\nCreated by\nCreation Date",
        "thead tr",
    )
    login.assert_exact_text(message.unicef_id, 'tr[role="checkbox"] td:nth-child(1)')
    login.assert_exact_text(MESSAGE_TITLE, 'tr[role="checkbox"] td:nth-child(2)')
    login.assert_exact_text("Alice Author", 'tr[role="checkbox"] td:nth-child(4)')
    assert len(login.find_elements('tr[role="checkbox"]')) == 1
    login.assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')


def test_communication_details_shows_message(message: Message, program: Program, login: HopeTestBrowser) -> None:
    open_accountability_page(login, program, "Communication")

    login.click('tr[role="checkbox"]')

    login.assert_exact_text(message.unicef_id, 'h5[data-cy="page-header-title"]')
    login.assert_exact_text("Alice Author", 'div[data-cy="label-Created By"]')
    login.assert_exact_text(message.created_at.strftime("%-d %b %Y"), 'div[data-cy="label-Date Created"]')
    login.assert_exact_text(TARGET_POPULATION_NAME, 'div[data-cy="label-Target Population"]')
    login.assert_exact_text(
        f"Message\nAlice Author\n{message.created_at.strftime('%-d %b %Y %-I:%M %p')}\n{MESSAGE_TITLE}\n{MESSAGE_BODY}",
        'div[data-cy="communication-message-details"]',
    )
    login.assert_exact_text("Recipients", 'h6[data-cy="table-title"]')
    login.assert_exact_text(
        "Items Group ID\nStatus\nHead of Items Group\nItems Group Size\nAdministrative Level 2\nResidence Status\n"
        "Registration Date",
        "thead tr",
    )
    login.assert_exact_text(
        "No results\nTry adjusting your search or your filters to find what you are looking for.",
        'tr[data-cy="table-row"]',
    )
    login.assert_exact_text("Rows per page:\n10\n0–0 of 0", 'div[data-cy="table-pagination"]')

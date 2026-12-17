import pytest

from e2e.new_selenium.programme_population.conftest import label
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import Area, Partner, PaymentPlanPurpose, Program, User

from .conftest import choose_partner, open_create_programme_partners_step

pytestmark = pytest.mark.django_db()

SELECTED_PARTNERS = "Only Selected Partners within the business area"
ALL_PARTNERS = "All Current Partners within the business area"
NO_PARTNERS = "None of the Partners should have access"


def partner_names(browser: HopeTestBrowser) -> list[str]:
    """Partners come in the same response as the page header, so callers wait for that first."""
    return [element.text.strip() for element in browser.find_elements('h6[data-cy="label-partner-name"]')]


def test_delete_partner_while_creating_programme(purpose: PaymentPlanPurpose, login: HopeTestBrowser) -> None:
    open_create_programme_partners_step(login)
    login.select_dropdown_option("partnerAccess", SELECTED_PARTNERS)
    choose_partner(login, "UNHCR")
    login.click('button[data-cy="button-add-partner"]')
    login.wait_for_element_visible('div[data-cy="select-partners[1].id"]')

    login.click('button[data-cy="button-delete"]')
    login.click('div[role="dialog"] button[data-cy="button-delete"]')

    login.wait_for_element_absent('div[data-cy="select-partners[1].id"]')
    login.assert_text_not_visible("UNHCR", 'div[data-cy="select-partners[0].id"]')
    choose_partner(login, "TEST")
    login.click('button[data-cy="button-save"]')
    login.wait_for_text("Test Programme", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text(SELECTED_PARTNERS, label("Partner Access"))
    # The details page lists every partner with a role across the business area, UNHCR included,
    # so check which partners got access to the programme itself.
    program = Program.objects.get(name="Test Programme")
    assert list(program.role_assignments.values_list("partner__name", flat=True)) == ["TEST"]


def test_partner_with_admin_area_access(
    superuser_of_unhcr: User, purpose: PaymentPlanPurpose, login: HopeTestBrowser
) -> None:
    kabul = Area.objects.get(p_code="AF01")
    open_create_programme_partners_step(login)
    login.select_dropdown_option("partnerAccess", SELECTED_PARTNERS)
    choose_partner(login, "UNHCR")
    login.js_click('input[type="radio"][value="ADMIN_AREA"]')
    login.js_click(f'input[id="{kabul.id}"]')
    login.click('button[data-cy="button-save"]')

    login.wait_for_text("Test Programme", 'h5[data-cy="page-header-title"]')
    assert partner_names(login) == ["TEST", "UNHCR"]
    login.assert_exact_text("1", label("Admin Area 1"))
    login.assert_exact_text("15", label("Admin Area 2"))


@pytest.mark.parametrize(
    "partner_access",
    [
        pytest.param(NO_PARTNERS, id="none-of-the-partners"),
        pytest.param(ALL_PARTNERS, id="all-partners-within-business-area"),
    ],
)
def test_partner_access_is_saved(purpose: PaymentPlanPurpose, login: HopeTestBrowser, partner_access: str) -> None:
    open_create_programme_partners_step(login)
    login.select_dropdown_option("partnerAccess", partner_access)
    login.click('button[data-cy="button-save"]')

    login.wait_for_text("Test Programme", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text(partner_access, label("Partner Access"))
    login.assert_exact_text("Partial", label("Data Collecting Type"))


def test_only_partners_with_role_in_business_area_can_be_selected(
    partner_in_business_area: Partner,
    partner_without_role: Partner,
    purpose: PaymentPlanPurpose,
    login: HopeTestBrowser,
) -> None:
    open_create_programme_partners_step(login)
    login.select_dropdown_option("partnerAccess", SELECTED_PARTNERS)

    login.click('div[data-cy="select-partners[0].id"]')

    # Wait for the menu to finish fading in; "Test Partner 2" has no role in the business area.
    login.wait_for_element_visible('li[data-cy="select-option-UNHCR"]')
    login.assert_exact_text("TEST\nTest Partner 1\nUNHCR", 'ul[role="listbox"]')


def test_edit_partner_access(
    partner_in_business_area: Partner, purpose: PaymentPlanPurpose, login: HopeTestBrowser
) -> None:
    # Partners with a role across the whole business area are always listed, and
    # TEST, Test Partner 1 and UNHCR all have one, so only the access label changes.
    open_create_programme_partners_step(login, name="Test Program Partners")
    login.select_dropdown_option("partnerAccess", SELECTED_PARTNERS)
    choose_partner(login, "UNHCR")
    login.assert_exact_text("UNHCR", 'div[data-cy="select-partners[0].id"]')
    login.click('button[data-cy="button-save"]')
    login.wait_for_text("Test Program Partners", 'h5[data-cy="page-header-title"]')
    login.assert_exact_text(SELECTED_PARTNERS, label("Partner Access"))
    assert partner_names(login) == ["TEST", "Test Partner 1", "UNHCR"]

    login.click('button[data-cy="button-edit-program"]')
    login.click('li[data-cy="menu-item-edit-partners"]')
    login.select_dropdown_option("partnerAccess", ALL_PARTNERS)
    login.click('button[data-cy="button-save"]')

    login.wait_for_text(ALL_PARTNERS, label("Partner Access"))
    login.assert_exact_text(ALL_PARTNERS, label("Partner Access"))
    assert "/details/" in login.get_current_url()
    assert sorted(partner_names(login)) == ["TEST", "Test Partner 1", "UNHCR"]

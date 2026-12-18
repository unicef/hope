import pytest

from extras.test_utils.factories.program import ProgramFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import BusinessArea, Program

from .conftest import details_url

pytestmark = pytest.mark.django_db()


@pytest.fixture
def program(business_area: BusinessArea) -> Program:
    return ProgramFactory(business_area=business_area, status=Program.ACTIVE)


def test_programme_users_lists_user_with_roles(program: Program, login: HopeTestBrowser) -> None:
    login.open(details_url(program))
    login.wait_for_element_clickable('a[data-cy="nav-Programme Users"]', timeout=60).click()

    login.assert_exact_text("Users List", 'h6[data-cy="table-title"]')
    # The first column, with the expand arrow, has no label.
    login.assert_exact_text("Name\nStatus\nsorted descending\nPartner\nEmail\nLast Login", "thead tr")
    # The only user in the business area is the superuser from create_super_user
    login.assert_exact_text("Test Selenium", "tbody tr td:nth-child(2)")
    login.assert_exact_text("INVITED", 'div[data-cy="status-container"]')
    login.assert_exact_text("UNICEF HQ", "tbody tr td:nth-child(4)")
    login.assert_exact_text("test@example.com", "tbody tr td:nth-child(5)")
    login.assert_exact_text("Status\nsorted descending", 'th[aria-sort="descending"]')
    login.assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')

    login.click('button[data-cy="arrow-down"]')
    login.assert_exact_text("Country / Program / Role", 'div[data-cy="country-role"]')
    login.assert_exact_text("Afghanistan / All / Role", 'div[data-cy="mapped-country-role"]')

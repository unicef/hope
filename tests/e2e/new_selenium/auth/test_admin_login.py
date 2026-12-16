import pytest

from extras.test_utils.factories import UserFactory
from extras.test_utils.selenium import HopeTestBrowser
from hope.models import User

pytestmark = pytest.mark.django_db()

ADMIN_URL = "/api/unicorn/"
NORMAL_USERNAME = "normal_user"
NORMAL_PASSWORD = "normal_password"


@pytest.fixture
def normal_user() -> User:
    user = UserFactory(is_superuser=False, is_staff=True, username=NORMAL_USERNAME, email="normal@user.com")
    user.set_password(NORMAL_PASSWORD)
    user.save()
    return user


def submit_admin_login(browser: HopeTestBrowser, username: str, password: str) -> None:
    browser.open(ADMIN_URL)
    browser.type("#id_username", username)
    browser.type("#id_password", password)
    browser.click('#login-form input[type="submit"]')


@pytest.mark.parametrize(
    ("username", "password", "expected_text", "selector"),
    [
        pytest.param(
            "superuser",
            "testtest2",
            "Permissions",
            '#content-main th a[href*="/auth/permission/"]',
            id="superuser",
        ),
        pytest.param(
            NORMAL_USERNAME,
            NORMAL_PASSWORD,
            "You don't have permission to view or edit anything.",
            "#content-main",
            id="staff-without-permissions",
        ),
    ],
)
def test_admin_login(
    browser: HopeTestBrowser, normal_user: User, username: str, password: str, expected_text: str, selector: str
) -> None:
    submit_admin_login(browser, username, password)

    browser.assert_exact_text(expected_text, selector)


@pytest.mark.parametrize(
    ("username", "password"),
    [
        pytest.param(NORMAL_USERNAME, "wrong", id="invalid-password"),
        pytest.param("wrong", NORMAL_PASSWORD, id="invalid-username"),
        pytest.param("wrong", "wrong123123312", id="invalid-username-and-password"),
    ],
)
def test_admin_login_with_invalid_credentials_shows_error(
    browser: HopeTestBrowser, normal_user: User, username: str, password: str
) -> None:
    submit_admin_login(browser, username, password)

    browser.assert_exact_text(
        "Please enter the correct username and password for a staff account. "
        "Note that both fields may be case-sensitive.",
        "p.errornote",
    )


def test_anonymous_user_sees_login_page(browser: HopeTestBrowser) -> None:
    browser.open("/")

    browser.assert_exact_text("Login via Active Directory", "#root p", timeout=60)


def test_log_out_via_admin_panel(login: HopeTestBrowser) -> None:
    login.open(ADMIN_URL)
    login.click("#logout-form button")

    login.assert_exact_text("Logged out", "#content h1")

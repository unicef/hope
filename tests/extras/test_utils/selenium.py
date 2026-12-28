from contextlib import suppress
from datetime import date
import time

from django.conf import settings
from django.test import Client
from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.remote.webdriver import WebDriver
from seleniumbase import BaseCase

from e2e.helpers.date_picker import fill_mui_date
from hope.models import Program, User


def ui_date(day: date) -> str:
    """Format a date the way the frontend shows it, e.g. "5 Jan 2026"."""
    return day.strftime("%-d %b %Y")


def label(name: str) -> str:
    """The value element of a `LabelizedField` (it holds the value only, not the label)."""
    return f'div[data-cy="label-{name}"]'


CLEAR_BROWSER_STORAGE_JS = """
window.indexedDB.databases().then(dbs => dbs.forEach(db => indexedDB.deleteDatabase(db.name)));
window.localStorage.clear();
window.sessionStorage.clear();
"""


def reset_browser(driver: WebDriver) -> None:
    """Leave the browser as a fresh one would be, ready for the next test."""
    with suppress(WebDriverException):
        driver.switch_to.alert.dismiss()
    with suppress(WebDriverException):
        for handle in driver.window_handles[1:]:
            driver.switch_to.window(handle)
            driver.close()
        driver.switch_to.window(driver.window_handles[0])
    # A test can end inside the dashboard iframe, and storage is per document.
    with suppress(WebDriverException):
        driver.switch_to.default_content()
    with suppress(WebDriverException):
        driver.execute_script(CLEAR_BROWSER_STORAGE_JS)
    with suppress(WebDriverException):
        driver.delete_all_cookies()
    with suppress(WebDriverException):
        driver.get("about:blank")


def session_cookie_for(username: str) -> dict[str, str]:
    """Build an authenticated session cookie for ``username`` without going through the login form.

    Sessions are signed cookies, so ``force_login`` yields a cookie the live server accepts as is.
    """
    client = Client()
    client.force_login(User.objects.get(username=username))
    return {
        "name": settings.SESSION_COOKIE_NAME,
        "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
        "path": "/",
    }


class HopeTestBrowser(BaseCase):
    """SeleniumBase browser wrapper for HOPE E2E tests.

    Modeled on Aurora's AuroraSeleniumTC:
    https://github.com/unicef/hope-aurora/blob/develop/tests/extras/testutils/selenium.py
    """

    live_server_url: str = ""

    def setUp(self):
        super().setUp()

    def tearDown(self):
        super().tearDown()

    def base_method(self):
        pass

    def open(self, url: str):
        # maximize_window() is a no-op in headless Chrome, leaving the small
        # default viewport that breaks layout-sensitive click targets on CI.
        self.set_window_size(1920, 1080)
        # SeleniumBase opens about:blank itself when it reuses the browser between tests.
        if url.startswith("/"):
            url = f"{self.live_server_url}{url}"
        return super().open(url)

    def login(self, username: str = "superuser", *, wait_for_drawer: bool = True):
        # The session is created server side, which skips loading the admin login form and
        # its heavy redirect target. _health is the cheapest same-origin page to attach the cookie to.
        self.open("/_health")
        self.execute_script(CLEAR_BROWSER_STORAGE_JS)
        self.add_cookie(session_cookie_for(username))
        if wait_for_drawer:
            self.open("/")
            self.wait_for_ready_state_complete()
            # wait_for_ready_state_complete only checks document.readyState; the React
            # app mounts after that. Wait for the authenticated layout's drawer so
            # callers can click nav items immediately without racing the first paint.
            self.wait_for_element_visible('[data-cy="drawer-items"]', timeout=30)

    def select_listbox_element(self, name: str, selector: str = 'ul[role="listbox"]', timeout: int = 10):
        self.wait_for_element_visible(selector, timeout=timeout)
        # A click can be dropped during the MUI open transition; if the listbox
        # stays open after the pick, click the option once more.
        self._click_listbox_option(name, selector, timeout)
        if not self._listbox_closed(selector):
            self._click_listbox_option(name, selector, timeout)
        self.wait_for_element_absent(selector)

    def _click_listbox_option(
        self,
        name: str,
        selector: str,
        timeout: int = 10,
        not_found_message: str | None = None,
        label_selector: str = "",
    ) -> None:
        """Click the option labelled exactly `name`, retrying while an async listbox re-renders.

        `label_selector` points at the label inside the option, for options that show more than the label.
        """
        deadline = time.monotonic() + timeout
        labels: list[str] = []
        while True:
            try:
                options = self.find_elements(f"{selector} li {label_selector}".strip())
                labels = [option.text.strip() for option in options]
                matches = [option for option, label in zip(options, labels, strict=True) if label == name]
                if matches:
                    # Clicking the node avoids landing on a neighbour mid-transform.
                    self.execute_script("arguments[0].click()", matches[0])
                    return
            except StaleElementReferenceException:
                labels = []
            if time.monotonic() >= deadline:
                message = not_found_message or f"Option '{name}' not found in listbox"
                raise AssertionError(f"{message}. Available: {labels}")
            time.sleep(0.1)

    def _listbox_closed(self, selector: str, timeout: int = 5) -> bool:
        try:
            self.wait_for_element_absent(selector, timeout=timeout)
            return True
        except Exception:  # noqa: BLE001
            return False

    def select_option_by_name(self, option_name: str, selector: str | None = None) -> None:
        if selector is None:
            selector = f'li[data-cy="select-option-{option_name}"]'
        self._click_menu_option(selector)
        if not self._listbox_closed(selector):
            self._click_menu_option(selector)
        self.wait_for_element_absent(selector)

    def _click_menu_option(self, selector: str) -> None:
        """Click the option matching `selector`, on the node so the click cannot miss mid-transform."""
        option = self.wait_for_element_clickable(selector)
        self.execute_script("arguments[0].click()", option)

    def select_dropdown_option(self, field_name: str, option_name: str) -> None:
        """Open a FormikSelectField by its Formik field name and pick an option by its visible name.

        FormikSelectField sets `data-cy="select-{field_name}"` on the Select trigger and
        `data-cy="select-option-{name}"` on each MenuItem, so callers need only the field
        name and option label — no data-cy strings.
        """
        self.click(f'[data-cy="select-{field_name}"]')
        self.select_option_by_name(option_name)

    def open_nav_section(self, name: str) -> None:
        """Expand the side-nav section `name`, leaving it alone if it is already open.

        Clicking an open section collapses it, so a blind click can hide the link the test wants next.
        """
        selector = f'a[data-cy="nav-{name}"]'
        self.wait_for_element_visible(selector)
        if self.get_attribute(selector, "aria-expanded") != "true":
            self.click(selector)

    def open_from_menu(self, program: Program, *path: str) -> None:
        """Open the programme and follow the side menu: the last item of `path` is a link, the others are sections."""
        *sections, link = path
        self.open(f"/{program.business_area.slug}/programs/{program.code}/details/{program.code}")
        self.assert_exact_text(program.name, 'h5[data-cy="page-header-title"]')
        for section in sections:
            self.open_nav_section(section)
        self.click(f'a[data-cy="nav-{link}"]')

    def select_global_program(self, name: str) -> None:
        """Switch programme with the filter in the top bar, searching for it by name.

        Finished programmes are only listed when searched for. Use "All Programmes" to leave a programme.
        """
        search_input = 'input[data-cy="search-input-gpf"]'
        self.click('button[data-cy="global-program-filter"]')
        self.wait_for_element_visible(search_input)
        if name != "All Programmes":
            self.type(search_input, name)
            self.click('button[data-cy="search-icon"]')
        self._click_listbox_option(name, 'ul[role="listbox"]', label_selector='[data-cy="select-option-name"]')
        self.wait_for_element_absent(search_input)

    def check_checkbox(self, selector: str, attempts: int = 3) -> None:
        """Tick the MUI checkbox matching `selector`, clicking again if the click was dropped.

        Content loading above the checkbox can push it down mid-click, so the click misses.
        """
        checkbox_input = f"{selector} input"
        self.wait_for_element_visible(selector)
        for _ in range(attempts):
            if self.is_selected(checkbox_input):
                return
            self.click(selector)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if self.is_selected(checkbox_input):
                    return
                time.sleep(0.1)
        raise AssertionError(f"Checkbox {selector} could not be ticked")

    def fill_date(self, selector: str, value: str, timeout: int = 10) -> None:
        """Type a yyyy-MM-dd date into a MUI X date picker located by `selector`.

        MUI X v9 fields have no single typeable input; `selector` should match the
        field's hidden value input (e.g. `input[name="startDate"]`), which is not
        visible, so we locate it by presence and drive the editable section list.
        """
        field_element = self.wait_for_element_present(selector, timeout=timeout)
        fill_mui_date(self.driver, field_element, value)

    def pick_calendar_day(self, field_name: str, day: int, *, next_month: bool = False, timeout: int = 10) -> None:
        """Pick a day of the current (or next) month in the calendar popup of the date field `field_name`."""
        calendar = "[data-popper-placement]"
        month_label = ".MuiPickersCalendarHeader-label"
        self.click(
            f"//input[@name='{field_name}']/ancestor::*[contains(@class, 'MuiPickersInputBase-root')][1]//button",
            by="xpath",
        )
        self.wait_for_element_visible(month_label)
        if next_month:
            month = self.get_text(month_label)
            self.click('button[title="Next month"]')
            self.wait_for_text_not_visible(month, month_label)
        # While the month slides, both months are in the DOM, so wait until only one day matches.
        # The day is clicked in JS: the popup animates open, so a native click can land on its neighbour.
        days_xpath = f"//*[@data-timestamp][not(contains(@class, 'dayOutsideMonth'))][normalize-space()='{day}']"
        deadline = time.monotonic() + timeout
        while len(days := self.find_elements(days_xpath, by="xpath")) != 1:
            if time.monotonic() >= deadline:
                raise AssertionError(f"Expected one day {day} in the calendar, found {len(days)}")
            time.sleep(0.1)
        self.execute_script("arguments[0].click()", days[0])
        self.wait_for_element_absent(calendar)

    def assert_value(self, selector: str, expected: str, timeout: int = 10):
        actual = self.get_value(selector, timeout=timeout)
        assert actual == expected, f"Expected value '{expected}' for {selector}, got '{actual}'"

    def assert_labels(self, expected: dict[str, str]) -> None:
        """Assert each labelled field named in `expected` shows exactly its value."""
        for name, value in expected.items():
            self.assert_exact_text(value, label(name))

    def assert_elements_absent(self, *selectors: str) -> None:
        for selector in selectors:
            self.assert_element_absent(selector)

    def select_chip_option(self, name: str, select_selector: str) -> None:
        """Pick one option from a MUI multiple-Select chip field and dismiss the listbox.

        MUI multiple-Select keeps the listbox open after each pick. A JavaScript
        Escape dispatch closes the Popover without requiring a visible backdrop click.
        """
        # Click the inner input rather than the wrapper — when chips are already
        # selected, a click on the wrapper may land on a chip and fail to focus
        # the Autocomplete input.
        inner_input = f"{select_selector} input"
        if self.is_element_present(inner_input):
            self.click(inner_input)
        else:
            self.click(select_selector)
        self.wait_for_element_visible('ul[role="listbox"]')
        self._click_listbox_option(
            name,
            'ul[role="listbox"]',
            not_found_message=f"Chip option '{name}' not found in select",
        )
        self.execute_script(
            "document.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape', keyCode:27, bubbles:true}))"
        )
        self.wait_for_element_absent('ul[role="listbox"]')

    def select_chip_options(self, names: tuple[str, ...], select_selector: str) -> None:
        for name in names:
            self.select_chip_option(name, select_selector)

    def type_slowly(self, selector: str, text: str) -> None:
        """Type one key at a time: the description textarea drops characters when the whole text is sent at once."""
        element = self.wait_for_element_visible(selector)
        element.click()
        for character in text:
            element.send_keys(character)

    def set_value(self, selector: str, text: str) -> None:
        """Type text into a React-controlled input or textarea without macOS autocorrect interference.

        Disables spellcheck on the element before typing so the OS cannot silently
        drop or replace characters mid-input, then restores the original attribute.
        """
        elem = self.find_element(selector)
        original = self.execute_script("return arguments[0].getAttribute('spellcheck')", elem)
        self.execute_script("arguments[0].setAttribute('spellcheck', 'false')", elem)
        self.triple_click(selector)
        self.send_keys(selector, text)
        if original is None:
            self.execute_script("arguments[0].removeAttribute('spellcheck')", elem)
        else:
            self.execute_script("arguments[0].setAttribute('spellcheck', arguments[1])", elem, original)

    def triple_click(self, selector: str):
        """Triple-click an element to select all of its text content."""
        elem = self.find_element(selector)
        actions = ActionChains(self.driver)
        actions.move_to_element(elem).click(elem).click(elem).click(elem).perform()

    def scroll_main_content(self, scroll_by: int = 600):
        self.execute_script(
            f"""
            var container = document.querySelector("div[data-cy='main-content']");
            if (container) container.scrollBy(0, {scroll_by});
            """
        )
        self.wait_for_ready_state_complete()

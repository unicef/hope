from pathlib import Path

import pytest
from selenium.webdriver.support.ui import Select

from e2e.new_selenium.conftest import grant_permission
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, Household, Individual, Program, RegistrationDataImport, User

from .conftest import AFGHANISTAN_PROGRAM_NAME, GENERIC_IMPORT_URL, SOMALIA_PROGRAM_NAME, upload_alert

pytestmark = pytest.mark.django_db()

SOMALIA_FILE_NAME = "e2e_generic_import_somalia.xlsx"
INVALID_FILE_NAME = "e2e_generic_import_invalid.xlsx"

# Selenium cannot drag a file in from the desktop, so the drop event is built in the page.
DROP_FILE_JS = """
const dataTransfer = new DataTransfer();
dataTransfer.items.add(new File(["content"], arguments[1]));
arguments[0].dispatchEvent(new DragEvent("drop", {dataTransfer, bubbles: true, cancelable: true}));
"""

# Keeps the upload request waiting until the test releases it, so the uploading state can be checked.
HOLD_FETCH_JS = """
const originalFetch = window.fetch;
const released = new Promise(resolve => { window.releaseFetch = resolve; });
window.fetch = async (...args) => { await released; return originalFetch(...args); };
"""


def helper_file(name: str) -> str:
    return f"{pytest.SELENIUM_PATH}/helpers/{name}"


def option_labels(browser: HopeTestBrowser, selector: str) -> list[str]:
    return [option.text for option in Select(browser.find_element(selector)).options]


def selected_label(browser: HopeTestBrowser, selector: str) -> str:
    return Select(browser.find_element(selector)).first_selected_option.text


def select_business_area_and_program(browser: HopeTestBrowser, business_area: str, program: str) -> None:
    browser.select_option_by_text("#id_business_area", business_area)
    browser.wait_for_text(program, "#id_program")
    browser.select_option_by_text("#id_program", program)


def submit(browser: HopeTestBrowser) -> None:
    # browser.click() runs scripts after the click, and they dismiss an alert that opens quickly.
    browser.wait_for_element_clickable('button[data-cy="button-submit"]').click()


def test_business_area_is_required(login: HopeTestBrowser, somalia_business_area: BusinessArea) -> None:
    login.open(GENERIC_IMPORT_URL)

    login.assert_exact_text("Generic Import - Upload File", 'h1[data-cy="generic-import-title"]')
    login.assert_exact_text("Business Area *", 'label[for="id_business_area"]')
    assert option_labels(login, "#id_business_area")[0] == "Select Business Area"
    assert sorted(option_labels(login, "#id_business_area")[1:]) == ["Afghanistan", "Somalia"]
    assert login.get_attribute("#id_business_area", "required") == "true"


def test_program_select_disabled_until_business_area_selected(
    login: HopeTestBrowser, somalia_business_area: BusinessArea, afghanistan_program: Program
) -> None:
    login.open(GENERIC_IMPORT_URL)

    assert selected_label(login, "#id_business_area") == "Select Business Area"
    assert not login.is_element_enabled("#id_program")
    assert selected_label(login, "#id_program") == "First select a Business Area"

    login.select_option_by_text("#id_business_area", "Afghanistan")
    login.wait_for_text(AFGHANISTAN_PROGRAM_NAME, "#id_program")
    assert login.is_element_enabled("#id_program")


def test_file_upload_field(login: HopeTestBrowser) -> None:
    login.open(GENERIC_IMPORT_URL)

    login.assert_element_present("#id_file")
    assert login.get_attribute("#id_file", "accept") == ".xlsx,.xls"
    login.assert_element_visible('label[data-cy="file-upload-label"]')
    login.assert_exact_text("Click to upload or drag and drop", 'div[data-cy="file-upload-main-text"]')
    login.assert_exact_text("Excel files (.xlsx, .xls) - Max 50 MB", 'div[data-cy="file-upload-sub-text"]')
    login.assert_element_present("#file-name-display")
    login.assert_element_not_visible("#file-name-display")


def test_invalid_file_extension_is_rejected(
    login: HopeTestBrowser,
    somalia_business_area: BusinessArea,
    afghanistan_program: Program,
    invalid_csv_file: Path,
) -> None:
    login.open(GENERIC_IMPORT_URL)
    select_business_area_and_program(login, "Afghanistan", AFGHANISTAN_PROGRAM_NAME)
    login.choose_file("#id_file", str(invalid_csv_file))
    submit(login)

    alert_text = login.wait_for_and_accept_alert(timeout=30)
    assert alert_text == "Upload failed: Only Excel files (.xlsx, .xls) are allowed."
    assert not RegistrationDataImport.objects.filter(program=afghanistan_program).exists()


def test_programs_load_after_selecting_business_area(
    login: HopeTestBrowser, somalia_program: Program, afghanistan_program: Program
) -> None:
    login.open(GENERIC_IMPORT_URL)
    assert not login.is_element_enabled("#id_program")

    login.select_option_by_text("#id_business_area", "Afghanistan")
    login.wait_for_text(AFGHANISTAN_PROGRAM_NAME, "#id_program")

    assert login.is_element_enabled("#id_program")
    assert option_labels(login, "#id_program") == ["Select Program", AFGHANISTAN_PROGRAM_NAME]


def test_business_area_change_resets_program(
    login: HopeTestBrowser, somalia_program: Program, afghanistan_program: Program
) -> None:
    login.open(GENERIC_IMPORT_URL)
    select_business_area_and_program(login, "Afghanistan", AFGHANISTAN_PROGRAM_NAME)
    assert selected_label(login, "#id_program") == AFGHANISTAN_PROGRAM_NAME

    login.select_option_by_text("#id_business_area", "Somalia")
    login.wait_for_text(SOMALIA_PROGRAM_NAME, "#id_program")

    assert selected_label(login, "#id_program") == "Select Program"
    assert option_labels(login, "#id_program") == ["Select Program", SOMALIA_PROGRAM_NAME]


def test_drag_and_drop_file_upload(login: HopeTestBrowser) -> None:
    login.open(GENERIC_IMPORT_URL)

    login.execute_script(DROP_FILE_JS, login.find_element('label[data-cy="file-upload-label"]'), SOMALIA_FILE_NAME)

    login.wait_for_exact_text(f"Selected file: {SOMALIA_FILE_NAME} (7 Bytes)", "#file-name-display")
    assert login.execute_script("return document.querySelector('#id_file').files[0].name") == SOMALIA_FILE_NAME


@pytest.mark.parametrize(
    ("selector", "expected_options"),
    [
        pytest.param("#id_business_area", ["Select Business Area", "Afghanistan"], id="business-area"),
        pytest.param("#id_program", ["Select Program", AFGHANISTAN_PROGRAM_NAME], id="program"),
    ],
)
def test_single_option_is_preselected(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    afghanistan_program: Program,
    somalia_program: Program,
    selector: str,
    expected_options: list[str],
) -> None:
    with grant_permission(user_with_no_permissions, business_area, Permissions.GENERIC_IMPORT_DATA):
        browser.login(username="noperm_user", wait_for_drawer=False)
        browser.open(GENERIC_IMPORT_URL)

        assert option_labels(browser, selector) == expected_options
        assert selected_label(browser, selector) == expected_options[1]
        assert browser.is_element_enabled(selector)


def test_user_without_generic_import_permission_is_denied(
    browser: HopeTestBrowser, user_with_no_permissions: User, business_area: BusinessArea
) -> None:
    other_permissions = set(Permissions) - {Permissions.GENERIC_IMPORT_DATA}
    with grant_permission(user_with_no_permissions, business_area, *other_permissions):
        browser.login(username="noperm_user", wait_for_drawer=False)
        browser.open(GENERIC_IMPORT_URL)

        browser.assert_exact_text("Permission denied", "#content h1")
        browser.assert_exact_text(
            "You do not have permission to import data. Required permission: GENERIC_IMPORT_DATA", "#content pre"
        )
        assert browser.get_title() == "403 – Permission denied"
        browser.assert_element_absent("#generic-import-form")


def test_import_with_missing_columns_fails_import(login: HopeTestBrowser, somalia_program: Program) -> None:
    login.open(GENERIC_IMPORT_URL)
    select_business_area_and_program(login, "Somalia", SOMALIA_PROGRAM_NAME)
    login.choose_file("#id_file", helper_file(INVALID_FILE_NAME))
    login.wait_for_text(INVALID_FILE_NAME, "#file-name-display")
    submit(login)

    alert_text = login.wait_for_and_accept_alert(timeout=60)
    rdi = RegistrationDataImport.objects.get(program=somalia_program, name__contains="Generic Import")
    assert alert_text == upload_alert(rdi)
    assert rdi.status == RegistrationDataImport.IMPORT_ERROR
    assert "Missing required columns" in rdi.error_message
    assert not Household.all_merge_status_objects.filter(registration_data_import=rdi).exists()
    assert not Individual.all_merge_status_objects.filter(registration_data_import=rdi).exists()


def test_file_size_is_displayed(login: HopeTestBrowser) -> None:
    login.open(GENERIC_IMPORT_URL)

    login.choose_file("#id_file", helper_file(SOMALIA_FILE_NAME))

    size_kb = round(Path(helper_file(SOMALIA_FILE_NAME)).stat().st_size / 1024, 2)
    login.wait_for_exact_text(f"Selected file: {SOMALIA_FILE_NAME} ({size_kb} KB)", "#file-name-display")


def test_submit_button_state_during_upload(login: HopeTestBrowser, somalia_program: Program) -> None:
    login.open(GENERIC_IMPORT_URL)
    select_business_area_and_program(login, "Somalia", SOMALIA_PROGRAM_NAME)
    login.choose_file("#id_file", helper_file(SOMALIA_FILE_NAME))
    login.assert_exact_text("Upload and Process", 'button[data-cy="button-submit"]')
    assert login.is_element_enabled('button[data-cy="button-submit"]')

    login.execute_script(HOLD_FETCH_JS)
    login.click('button[data-cy="button-submit"]')
    login.wait_for_exact_text("Uploading...", 'button[data-cy="button-submit"]')
    assert not login.is_element_enabled('button[data-cy="button-submit"]')

    login.execute_script("window.releaseFetch()")
    alert_text = login.wait_for_and_accept_alert(timeout=60)
    rdi = RegistrationDataImport.objects.get(program=somalia_program, name__contains="Generic Import")
    assert alert_text == upload_alert(rdi)
    login.wait_for_exact_text("Upload and Process", 'button[data-cy="button-submit"]')
    login.wait_for_element_clickable('button[data-cy="button-submit"]')

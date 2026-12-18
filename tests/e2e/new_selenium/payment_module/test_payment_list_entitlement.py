from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from e2e.new_selenium.conftest import grant_permission
from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.account.permissions import Permissions
from hope.models import BusinessArea, PaymentList, Rule, User

from .conftest import PM_VIEW_PERMISSIONS, payment_list_url, payment_plan_url

pytestmark = pytest.mark.django_db()


def entitlement_cell(payment_id: str) -> str:
    return f'tr[data-cy="payment-row-{payment_id}"] td[data-cy="entitlement-quantity-cell"]'


def payment_entitlements(payment_list: PaymentList) -> list[tuple[Decimal, Decimal]]:
    return list(
        payment_list.eligible_payments.order_by("unicef_id").values_list(
            "entitlement_quantity", "entitlement_quantity_usd"
        )
    )


def export_entitlement_xlsx(browser: HopeTestBrowser, payment_list: PaymentList) -> str:
    browser.wait_for_element_clickable('button[data-cy="button-export-xlsx"]').click()
    browser.assert_exact_text("Exporting XLSX started. Please check your email.", 'div[data-cy="snackbar"]')
    payment_list.refresh_from_db()
    filename = Path(payment_list.export_file_entitlement.file.name).name
    browser.delete_downloaded_file_if_present(filename, browser=True)
    browser.wait_for_element_clickable('a[data-cy="button-download-template"]').click()
    browser.assert_downloaded_file(filename, browser=True)
    return browser.get_path_of_downloaded_file(filename, browser=True)


def exported_entitlements(export_path: str) -> list[tuple[str, int]]:
    worksheet = openpyxl.load_workbook(export_path)["Payment List"]
    headers = [cell.value for cell in worksheet[1]]
    return [
        (row[headers.index("payment_id")], row[headers.index("entitlement_quantity")])
        for row in worksheet.iter_rows(min_row=2, values_only=True)
    ]


def save_with_entitlements(export_path: str, upload_path: Path, first: int, second: int) -> None:
    """Save a copy of the exported file with new entitlements for its two payments."""
    workbook = openpyxl.load_workbook(export_path)
    worksheet = workbook["Payment List"]
    column = [cell.value for cell in worksheet[1]].index("entitlement_quantity") + 1
    worksheet.cell(row=2, column=column).value = first
    worksheet.cell(row=3, column=column).value = second
    workbook.save(upload_path)


def upload_entitlement_xlsx(browser: HopeTestBrowser, path: Path | str) -> None:
    browser.wait_for_element_clickable('button[data-cy="button-import"]').click()
    browser.wait_for_element_visible('[data-cy="dialog-import"]')
    browser.choose_file('[data-cy="dialog-import"] [data-cy="file-input"]', str(path))
    browser.wait_for_element_clickable('button[data-cy="button-import-entitlement"]').click()


def test_apply_entitlement_formula(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    locked_entitlement_payment_list: PaymentList,
    household_size_entitlement_rule: Rule,
) -> None:
    payment_list = locked_entitlement_payment_list
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PM_VIEW_PERMISSIONS,
        Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS,
    ):
        browser.login(username="noperm_user")
        browser.open(payment_list_url(payment_list))
        browser.wait_for_element_clickable('div[data-cy="input-entitlement-formula"]').click()
        browser.select_listbox_element(household_size_entitlement_rule.name)
        browser.wait_for_element_clickable('button[data-cy="button-apply-steficon"]').click()
        browser.assert_exact_text("Formula is executing, please wait until completed", 'div[data-cy="snackbar"]')

        browser.assert_exact_text("40 PLN (20 USD)", '[data-cy="total-entitled-quantity-usd"]')
        browser.assert_exact_text("PLN 10.00 (USD 5.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-1"))
        browser.assert_exact_text("PLN 30.00 (USD 15.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-2"))

    payment_list.refresh_from_db()
    assert payment_list.steficon_rule.rule == household_size_entitlement_rule
    assert payment_entitlements(payment_list) == [
        (Decimal("10.00"), Decimal("5.00")),
        (Decimal("30.00"), Decimal("15.00")),
    ]


def test_apply_flat_amount(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    locked_entitlement_payment_list: PaymentList,
) -> None:
    payment_list = locked_entitlement_payment_list
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PM_VIEW_PERMISSIONS,
        Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS,
    ):
        browser.login(username="noperm_user")
        browser.open(payment_list_url(payment_list))
        browser.type('div[data-cy="input-flat-amount"] input', "50")
        browser.wait_for_element_clickable('button[data-cy="button-apply-flat-amount"]').click()
        browser.assert_exact_text(
            "Flat amount is being applied, please wait until completed", 'div[data-cy="snackbar"]'
        )

        browser.assert_exact_text("100 PLN (50 USD)", '[data-cy="total-entitled-quantity-usd"]')
        browser.assert_exact_text("PLN 50.00 (USD 25.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-1"))
        browser.assert_exact_text("PLN 50.00 (USD 25.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-2"))

    payment_list.refresh_from_db()
    assert payment_list.flat_amount_value == Decimal("50.00")
    assert payment_entitlements(payment_list) == [
        (Decimal("50.00"), Decimal("25.00")),
        (Decimal("50.00"), Decimal("25.00")),
    ]


def test_entitlement_xlsx_export_and_import(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    entitled_locked_payment_list: PaymentList,
    tmp_path: Path,
) -> None:
    payment_list = entitled_locked_payment_list
    upload_path = tmp_path / "entitlement_import.xlsx"
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PM_VIEW_PERMISSIONS,
        Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS,
    ):
        browser.login(username="noperm_user")
        browser.open(payment_list_url(payment_list))
        export_path = export_entitlement_xlsx(browser, payment_list)

        assert exported_entitlements(export_path) == [("RCPT-ENTITLEMENT-E2E-1", 10), ("RCPT-ENTITLEMENT-E2E-2", 30)]
        save_with_entitlements(export_path, upload_path, 70, 90)

        upload_entitlement_xlsx(browser, upload_path)
        browser.assert_exact_text("Your import was successful!", 'div[data-cy="snackbar"]')
        browser.assert_exact_text("entitlement_import.xlsx", '[data-cy="imported-file-name"]')
        browser.assert_exact_text("160 PLN (80 USD)", '[data-cy="total-entitled-quantity-usd"]')
        browser.assert_exact_text("PLN 70.00 (USD 35.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-1"))
        browser.assert_exact_text("PLN 90.00 (USD 45.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-2"))

    assert payment_entitlements(payment_list) == [
        (Decimal("70.00"), Decimal("35.00")),
        (Decimal("90.00"), Decimal("45.00")),
    ]


def test_entitlement_import_without_changes_shows_error(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    entitled_locked_payment_list: PaymentList,
) -> None:
    payment_list = entitled_locked_payment_list
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PM_VIEW_PERMISSIONS,
        Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS,
    ):
        browser.login(username="noperm_user")
        browser.open(payment_list_url(payment_list))
        export_path = export_entitlement_xlsx(browser, payment_list)

        upload_entitlement_xlsx(browser, export_path)
        browser.assert_exact_text(
            "Sheet: Payment List  \n"
            "Message: There aren't any updates in imported file, please add changes and try again",
            '[data-cy="dialog-import"] [data-cy="xlsx-errors"]',
        )

    assert payment_entitlements(payment_list) == [
        (Decimal("10.00"), Decimal("5.00")),
        (Decimal("30.00"), Decimal("15.00")),
    ]


def test_custom_exchange_rate(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    entitled_open_payment_list: PaymentList,
) -> None:
    payment_list = entitled_open_payment_list
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PM_VIEW_PERMISSIONS,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
        Permissions.PM_CUSTOM_EXCHANGE_RATE,
    ):
        browser.login(username="noperm_user")
        browser.open(payment_plan_url(payment_list))
        browser.wait_for_element_clickable('[data-cy="radio-custom-exchange-rate"]').click()
        browser.type('div[data-cy="input-custom-exchange-rate"] input', "4")
        browser.wait_for_element_clickable('button[data-cy="button-apply-exchange-rate"]').click()
        browser.assert_exact_text(
            "Exchange rate is being applied, please wait until completed", 'div[data-cy="snackbar"]'
        )

        browser.open(payment_list_url(payment_list))
        assert_labels(browser, {"FX Rate Applied": "4.00000000"})
        browser.assert_exact_text("PLN 100.00 (USD 25.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-1"))
        browser.assert_exact_text("PLN 300.00 (USD 75.00)", entitlement_cell("RCPT-ENTITLEMENT-E2E-2"))

    payment_list.refresh_from_db()
    assert payment_list.custom_exchange_rate is True
    assert payment_list.exchange_rate == Decimal(4)
    assert payment_list.custom_exchange_rate_set_by == user_with_no_permissions
    assert payment_list.total_entitled_quantity_usd == Decimal("100.00")
    assert payment_entitlements(payment_list) == [
        (Decimal("100.00"), Decimal("25.00")),
        (Decimal("300.00"), Decimal("75.00")),
    ]


@pytest.mark.parametrize(
    ("permissions", "expected_controls"),
    [
        pytest.param(
            (),
            (
                'div[data-cy="input-entitlement-formula"] input:disabled',
                'div[data-cy="input-flat-amount"] input:disabled',
                'button[data-cy="button-import"]:disabled',
            ),
            id="view-only",
        ),
        pytest.param(
            (Permissions.PM_APPLY_RULE_ENGINE_FORMULA_WITH_ENTITLEMENTS,),
            (
                'div[data-cy="input-entitlement-formula"] input:enabled',
                'div[data-cy="input-flat-amount"] input:enabled',
                'button[data-cy="button-import"]:disabled',
            ),
            id="apply-formula",
        ),
        pytest.param(
            (Permissions.PM_IMPORT_XLSX_WITH_ENTITLEMENTS,),
            (
                'div[data-cy="input-entitlement-formula"] input:disabled',
                'div[data-cy="input-flat-amount"] input:disabled',
                'button[data-cy="button-import"]:enabled',
            ),
            id="import-xlsx",
        ),
    ],
)
def test_entitlement_actions_follow_permissions(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    entitled_locked_payment_list: PaymentList,
    permissions: tuple[Permissions, ...],
    expected_controls: tuple[str, ...],
) -> None:
    with grant_permission(user_with_no_permissions, business_area, *PM_VIEW_PERMISSIONS, *permissions):
        browser.login(username="noperm_user")
        browser.open(payment_list_url(entitled_locked_payment_list))
        browser.wait_for_element_clickable('button[data-cy="button-export-xlsx"]')
        browser.assert_elements_present(*expected_controls)


@pytest.mark.parametrize(
    ("permissions", "radio_state"),
    [
        pytest.param((), ":disabled", id="view-only"),
        pytest.param((Permissions.PM_CUSTOM_EXCHANGE_RATE,), ":enabled", id="custom-exchange-rate"),
    ],
)
def test_exchange_rate_options_follow_permission(
    browser: HopeTestBrowser,
    user_with_no_permissions: User,
    business_area: BusinessArea,
    entitled_open_payment_list: PaymentList,
    permissions: tuple[Permissions, ...],
    radio_state: str,
) -> None:
    with grant_permission(
        user_with_no_permissions,
        business_area,
        *PM_VIEW_PERMISSIONS,
        Permissions.PM_PAYMENT_PLAN_VIEW_DETAIL,
        *permissions,
    ):
        browser.login(username="noperm_user")
        browser.open(payment_plan_url(entitled_open_payment_list))
        browser.wait_for_element_present(f'[data-cy="radio-unore-exchange-rate"] input{radio_state}')
        browser.wait_for_element_present(f'[data-cy="radio-custom-exchange-rate"] input{radio_state}')

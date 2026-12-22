from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

import pytest

from e2e.new_selenium.programme_population.conftest import assert_labels
from extras.test_utils.selenium import HopeTestBrowser
from hope.apps.payment.xlsx.xlsx_follow_up_instruction_delivery_export_service import (
    XlsxFollowUpInstructionDeliveryExportService,
)
from hope.models import BusinessArea, FollowUpInstruction, PaymentPlan, Program

pytestmark = pytest.mark.django_db()


def _select_autocomplete_option(browser: HopeTestBrowser, label: str) -> None:
    # Append with send_keys; browser.type() clears the field first, which on a
    # MUI multi-autocomplete backspaces away an already-selected chip.
    browser.find_element('input[aria-label="Payment Plans"]').send_keys(label)
    browser.wait_for_element_clickable('li[role="option"]').click()


def _fill_date(browser: HopeTestBrowser, name: str, value: str) -> None:
    browser.fill_date(f'input[name="{name}"]', value)


def _confirm_workflow_button(browser: HopeTestBrowser, button_cy: str, expected_status: str) -> None:
    browser.wait_for_element_clickable(f'[data-cy="{button_cy}"]').click()
    browser.wait_for_element_clickable(f'[data-cy="{button_cy}-confirm"]').click()
    # The new status shows only after the action request and the detail refetch both finish;
    # authorize also re-checks the exchange rate, which on CI can take longer than the default 7s.
    browser.assert_exact_text(expected_status, 'div[data-cy="instruction-status"]', timeout=20)


def _save_xlsx_with_deliveries(
    instruction: FollowUpInstruction,
    path: Path,
    first: Decimal | None,
    second: Decimal | None,
    third: Decimal | None,
) -> str:
    """Save the reconciliation XLSX with the delivered quantity of its three rows; None leaves a cell empty."""
    workbook = XlsxFollowUpInstructionDeliveryExportService(instruction).generate_workbook()
    worksheet = workbook.active
    column = [cell.value for cell in worksheet[1]].index("delivered_quantity") + 1
    worksheet.cell(row=2, column=column).value = first
    worksheet.cell(row=3, column=column).value = second
    worksheet.cell(row=4, column=column).value = third
    workbook.save(path)
    return str(path)


def _upload_reconciliation_xlsx(browser: HopeTestBrowser, file_path: str) -> None:
    """Upload reconciliation XLSX via the dialog and wait for confirmation."""
    browser.click('[data-cy="button-reconciliation-import"]')
    browser.wait_for_element_visible('[data-cy="dialog-reconciliation-import"]')
    browser.choose_file('input[type="file"]', file_path)
    browser.wait_for_element_clickable('[data-cy="button-reconciliation-import-submit"]').click()
    browser.assert_exact_text("Reconciliation import started", 'div[data-cy="snackbar"]')


def test_follow_up_instruction_full_flow(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    fi_program: Program,
    fi_source_plans: tuple[PaymentPlan, PaymentPlan],
    tmp_path: Path,
) -> None:
    group_one, group_two = fi_source_plans
    base_url = f"/{business_area.slug}/programs/{fi_program.code}"

    # --- Create instruction via UI ---
    login.open(f"{base_url}/payment-module/follow-up-instructions")
    login.assert_exact_text("Follow-up Instructions", 'h5[data-cy="page-header-title"]')
    login.wait_for_element_clickable('[data-cy="button-create-follow-up-instruction"]').click()
    login.wait_for_element_visible('input[aria-label="Payment Plans"]')
    _select_autocomplete_option(login, group_one.unicef_id or group_one.name)
    _select_autocomplete_option(login, group_two.unicef_id or group_two.name)
    _fill_date(login, "dispersionStartDate", "2027-01-01")
    _fill_date(login, "dispersionEndDate", "2027-12-31")
    login.click('[data-cy="button-submit-create-follow-up-instruction"]')

    # --- Open state: verify totals, counts, and per-plan statuses ---
    login.assert_exact_text("OPEN", 'div[data-cy="instruction-status"]')
    login.wait_for_element_visible('[data-cy="button-lock"]')
    login.assert_element_absent('[data-cy="button-lock-fsp"]')
    login.assert_element_absent('[data-cy="button-send-for-approval"]')
    # Summary: hh_a(100+40=140) + hh_b(60) + hh_c(80) = 280 USD entitled, none delivered yet
    assert_labels(
        login,
        {
            "Total Entitled": "USD 280.00 (USD 280.00)",
            "Total Delivered": "USD 0.00 (USD 0.00)",
            "Total Undelivered": "USD 280.00 (USD 280.00)",
            "Households": "3",
            "Payment Lists": "2",
        },
    )
    # Both child plans are Open with correct per-plan entitlements
    login.assert_exact_text("OPEN", 'td[data-cy="plan-status-0"]')
    login.assert_exact_text("OPEN", 'td[data-cy="plan-status-1"]')
    login.assert_exact_text("USD 160.00 (USD 160.00)", 'td[data-cy="plan-entitled-0"]')  # hh_a(100) + hh_b(60)
    login.assert_exact_text("USD 0.00 (USD 0.00)", 'td[data-cy="plan-delivered-0"]')
    login.assert_exact_text("USD 120.00 (USD 120.00)", 'td[data-cy="plan-entitled-1"]')  # hh_a(40) + hh_c(80)
    login.assert_exact_text("USD 0.00 (USD 0.00)", 'td[data-cy="plan-delivered-1"]')
    login.assert_element_absent('[data-cy="button-reconciliation-export"]')
    login.assert_element_absent('[data-cy="button-close"]')

    detail_path = urlparse(login.get_current_url()).path
    instruction_id = detail_path.rstrip("/").rsplit("/", 1)[-1]

    # --- Lock ---
    login.click('[data-cy="button-lock"]')
    login.assert_exact_text("LOCKED", 'div[data-cy="instruction-status"]')
    login.wait_for_element_absent('[data-cy="button-lock"]')
    login.wait_for_element_visible('[data-cy="button-unlock"]')
    login.wait_for_element_visible('[data-cy="button-lock-fsp"]')
    login.wait_for_element_visible('[data-cy="button-abort"]')

    # --- Lock FSP ---
    login.click('[data-cy="button-lock-fsp"]')
    login.assert_exact_text("LOCKED FSP", 'div[data-cy="instruction-status"]')
    login.wait_for_element_absent('[data-cy="button-lock-fsp"]')
    login.wait_for_element_absent('[data-cy="button-unlock"]')
    login.wait_for_element_visible('[data-cy="button-unlock-fsp"]')
    login.wait_for_element_visible('[data-cy="button-send-for-approval"]')
    login.wait_for_element_visible('[data-cy="button-abort"]')

    # --- Send for approval ---
    login.click('[data-cy="button-send-for-approval"]')
    login.assert_exact_text("IN APPROVAL", 'div[data-cy="instruction-status"]')
    login.wait_for_element_absent('[data-cy="button-send-for-approval"]')
    login.wait_for_element_visible('[data-cy="button-approve"]')
    login.wait_for_element_visible('[data-cy="button-reject"]')
    login.wait_for_element_visible('[data-cy="button-abort"]')

    # --- Approve ---
    _confirm_workflow_button(login, "button-approve", "IN AUTHORIZATION")
    login.wait_for_element_absent('[data-cy="button-approve"]')
    login.wait_for_element_visible('[data-cy="button-authorize"]')
    login.wait_for_element_visible('[data-cy="button-reject"]')
    login.wait_for_element_visible('[data-cy="button-abort"]')

    # --- Authorize ---
    _confirm_workflow_button(login, "button-authorize", "IN REVIEW")
    login.wait_for_element_absent('[data-cy="button-authorize"]')
    login.wait_for_element_visible('[data-cy="button-mark-as-released"]')
    login.wait_for_element_visible('[data-cy="button-reject"]')
    login.wait_for_element_visible('[data-cy="button-abort"]')

    # --- Mark as released → Accepted: both child plans mirror instruction status ---
    _confirm_workflow_button(login, "button-mark-as-released", "ACCEPTED")
    login.wait_for_element_visible('[data-cy="button-reconciliation-export"]')
    login.wait_for_element_visible('[data-cy="button-reconciliation-import"]')
    login.wait_for_element_absent('[data-cy="button-mark-as-released"]')
    login.assert_element_absent('[data-cy="button-close"]')
    login.assert_exact_text("ACCEPTED", 'td[data-cy="plan-status-0"]')
    login.assert_exact_text("ACCEPTED", 'td[data-cy="plan-status-1"]')
    assert_labels(login, {"Total Entitled": "USD 280.00 (USD 280.00)", "Total Delivered": "USD 0.00 (USD 0.00)"})

    # --- Export XLSX ---
    login.click('[data-cy="button-reconciliation-export"]')
    login.assert_exact_text("Exporting XLSX started", 'div[data-cy="snackbar"]')
    login.open(detail_path)
    login.wait_for_element_visible('[data-cy="button-download-export"]')

    # --- Partial reconciliation: hh_a=140 (full), hh_b and hh_c left unreconciled ---
    instruction = FollowUpInstruction.objects.get(pk=instruction_id)
    partial_path = _save_xlsx_with_deliveries(instruction, tmp_path / "partial.xlsx", Decimal("140.00"), None, None)
    _upload_reconciliation_xlsx(login, partial_path)

    login.open(detail_path)
    # hh_b and hh_c are left unreconciled, so neither child plan is fully reconciled
    # yet → both stay Accepted. Reconciling a payment to 0 would finalize it and lock
    # the plan against further reconciliation, so hh_c is deferred to the full step below.
    login.assert_exact_text("ACCEPTED", 'div[data-cy="instruction-status"]')
    login.assert_exact_text("ACCEPTED", 'td[data-cy="plan-status-0"]')
    login.assert_exact_text("ACCEPTED", 'td[data-cy="plan-status-1"]')
    # plan_one: delivered = hh_a(100); hh_b unreconciled; undelivered = 160 - 100 = 60
    login.assert_exact_text("USD 100.00 (USD 100.00)", 'td[data-cy="plan-delivered-0"]')
    login.assert_exact_text("USD 60.00 (USD 60.00)", 'td[data-cy="plan-undelivered-0"]')
    # plan_two: delivered = hh_a(40); hh_c unreconciled; undelivered = 120 - 40 = 80
    login.assert_exact_text("USD 40.00 (USD 40.00)", 'td[data-cy="plan-delivered-1"]')
    login.assert_exact_text("USD 80.00 (USD 80.00)", 'td[data-cy="plan-undelivered-1"]')
    # Instruction totals: delivered=140, undelivered=280-140=140
    assert_labels(login, {"Total Delivered": "USD 140.00 (USD 140.00)", "Total Undelivered": "USD 140.00 (USD 140.00)"})
    login.assert_element_absent('[data-cy="button-close"]')

    # --- Re-export after partial reconciliation ---
    login.click('[data-cy="button-reconciliation-export"]')
    login.assert_exact_text("Exporting XLSX started", 'div[data-cy="snackbar"]')
    login.open(detail_path)
    login.wait_for_element_visible('[data-cy="button-download-export"]')

    # --- Full reconciliation: hh_a=140, hh_b=60 and hh_c=80 complete the remaining ---
    instruction.refresh_from_db()
    full_path = _save_xlsx_with_deliveries(
        instruction, tmp_path / "full.xlsx", Decimal("140.00"), Decimal("60.00"), Decimal("80.00")
    )
    _upload_reconciliation_xlsx(login, full_path)

    login.open(detail_path)
    # All payments fully delivered — instruction and both child plans transition to Finished
    login.assert_exact_text("FINISHED", 'div[data-cy="instruction-status"]')
    login.assert_exact_text("FINISHED", 'td[data-cy="plan-status-0"]')
    login.assert_exact_text("FINISHED", 'td[data-cy="plan-status-1"]')
    # plan_one: fully delivered 160/160; plan_two: fully delivered 120/120
    login.assert_exact_text("USD 160.00 (USD 160.00)", 'td[data-cy="plan-delivered-0"]')
    login.assert_exact_text("USD 120.00 (USD 120.00)", 'td[data-cy="plan-delivered-1"]')
    # Instruction summary: all 280 delivered, 0 undelivered
    assert_labels(login, {"Total Delivered": "USD 280.00 (USD 280.00)", "Total Undelivered": "USD 0.00 (USD 0.00)"})
    login.wait_for_element_visible('[data-cy="button-reconciliation-export"]')
    login.wait_for_element_visible('[data-cy="button-reconciliation-import"]')
    login.wait_for_element_visible('[data-cy="button-set-ready-for-closure"]')
    login.assert_element_absent('[data-cy="button-close"]')
    login.assert_element_absent('[data-cy="button-mark-as-released"]')

    # --- Ready for closure, send back, ready again ---
    login.click('[data-cy="button-set-ready-for-closure"]')
    login.assert_exact_text("Follow-up Instruction set ready for closure", 'div[data-cy="snackbar"]')
    login.assert_exact_text("READY FOR CLOSURE", 'td[data-cy="plan-status-0"]')
    login.wait_for_element_visible('[data-cy="button-close"]')
    login.click('[data-cy="button-send-back"]')
    login.assert_exact_text("Follow-up Instruction sent back", 'div[data-cy="snackbar"]')
    login.assert_exact_text("FINISHED", 'td[data-cy="plan-status-0"]')
    login.assert_element_absent('[data-cy="button-close"]')
    login.click('[data-cy="button-set-ready-for-closure"]')
    login.assert_exact_text("READY FOR CLOSURE", 'td[data-cy="plan-status-1"]')

    # --- Close ---
    login.click('[data-cy="button-close"]')
    login.type('textarea[name="comment"]', "Paid out, no verification")
    login.click('[data-cy="button-close-confirm"]')
    login.assert_exact_text("Follow-up Instruction closed", 'div[data-cy="snackbar"]')
    login.assert_exact_text("CLOSED", 'div[data-cy="instruction-status"]')
    login.assert_element_absent('[data-cy="button-close"]')
    login.assert_element_absent('[data-cy="button-reconciliation-export"]')
    login.assert_element_absent('[data-cy="button-reconciliation-import"]')


def test_upload_supporting_document_to_follow_up_instruction(
    login: HopeTestBrowser,
    business_area: BusinessArea,
    fi_program: Program,
    fi_instruction: FollowUpInstruction,
) -> None:
    login.open(
        f"/{business_area.slug}/programs/{fi_program.code}/payment-module/follow-up-instructions/{fi_instruction.id}"
    )
    login.assert_exact_text("No documents uploaded", 'div[data-cy="supporting-documents-empty"]')

    login.wait_for_element_clickable('button[data-cy="upload-file-button"]').click()
    login.choose_file('[data-cy="file-input"]', f"{pytest.SELENIUM_PATH}/helpers/document_example.png")
    login.type('div[data-cy="title-input"] input', "Instruction contract")
    login.click('button[data-cy="button-import-submit"]')
    login.assert_exact_text("File uploaded successfully", 'div[data-cy="snackbar"]')
    login.wait_for_element_clickable('button[data-cy="expand-button"]').click()

    login.assert_exact_text("Instruction contract", 'div[data-cy="document-item"] [data-cy="document-title"]')
    assert list(fi_instruction.documents.values_list("title", flat=True)) == ["Instruction contract"]

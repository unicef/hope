# Plan: bring `tests/e2e/new_selenium` in line with the test rules

## Context
The `new_selenium` suite was written over many PRs, alongside the migration in `SELENIUM_MIGRATION_PLAN.md`, and parts of it
no longer follow the rules in `SELENIUM_E2E_PATTERNS.md` and `docs/guide-dev/testing.md`. This plan fixes it module by
module, one PR each, in the order below.

## Scope
- **In scope:** the rules in `SELENIUM_E2E_PATTERNS.md` ("Test Style Rules"), plus the e2e parts of the
  `testing.md` conventions: exact asserts, no selector constants, no XPath, no CSS-class selectors, one lookup per
  element, no `if/for/while` in tests, factories only in fixtures.
- **Out of scope:** switching tests from the superuser to `user_with_no_permissions`. The only exception is a test whose
  scenario is about permissions: it must use `user_with_no_permissions` + `grant_permission`.
- **Not changed:** working `data-cy` selectors on inputs stay. Don't switch them to `name`.
- `grievance` goes last, after module 20 of `SELENIUM_MIGRATION_PLAN.md` is done.

## Finding violations
```bash
.venv/bin/python tests/e2e/tools/audit_new_selenium.py                                     # whole suite
.venv/bin/python tests/e2e/tools/audit_new_selenium.py tests/e2e/new_selenium/<module>     # one module
```
The script finds: `sleep`, XPath, `.Mui*` class selectors, module-level selector constants, `x = login` aliases,
`old_factories`, `transactional_db`, test classes, non-infrastructure autouse fixtures, and, inside test bodies,
`if/for/while`, factory calls, ORM setup (`objects.create`, `.save`, `bulk_create`) and `assert_text`.

It does **not** find these. Check them by hand:
- `assert_text` inside helpers;
- `assert_exact_text` on a container that also holds the label;
- `wait_for_text` used as the final check;
- the same element looked up twice;
- helper loops that branch on test data;
- selector constants kept in a dict or list (`FILTERS = {...}`, `LIST_COLUMNS = {...}`);
- `:contains(...)` in a selector.

The script flags every `assert_text`. One that checks long prose stays and is named in the PR description. Every other
finding must be fixed, or the PR description says why it stays.

## Checklist for every PR
1. **Exact asserts:** for a displayed value, use `assert_exact_text` on a selector that holds only the value (see
   "Assert values with an exact match" in `SELENIUM_E2E_PATTERNS.md`). Use `wait_for_text` only to wait for the page to
   update. If it is the last check, follow it with an exact assert.
2. **Inline selector constants** into the tests. A selector built from data (e.g. a row for a given `unicef_id`)
   can stay as a small helper function.
3. **No XPath:** use `data-cy` CSS selectors. If the frontend has no `data-cy` for the element, add one in the same PR.
4. **No CSS-class selectors** (`.MuiTablePagination-select`, `.MuiSelect-select`, `.Mui-disabled`): use `data-cy`,
   `role`, `aria-*` or `name`.
5. **One lookup per element:** `wait_for_element_visible(x).click()`, or `el = find_element(x)` and use `el`.
6. **No `if/for/while` in tests:** use `parametrize`, or move a repeated DOM action into a helper. A loop in a helper
   may only repeat a DOM action or an assertion over a fixed list.
7. **Factories only in fixtures:** move factory calls and ORM setup (`.save()`, `objects.create`) into fixtures.
   ORM reads that check the result (`refresh_from_db`, `objects.get`) are fine.
8. **Fixtures:** put them in the module `conftest.py` or the test file, reuse existing ones, no autouse, and use
   `login` directly (no alias).
9. Don't change what a test checks: the same scenario, with stricter assertions, never weaker.
10. Update the progress table below in the same PR.

## Verification
```bash
tox -e tests -- pytest tests/e2e/new_selenium/<module> --headless --no-migrations --create-db
tox -e tests -- pytest tests/e2e/new_selenium/<module> --headless -n auto --dist=loadgroup --no-migrations --create-db
tox -e lint
tox -e mypy
.venv/bin/python tests/e2e/tools/audit_new_selenium.py tests/e2e/new_selenium/<module>
```

## Progress
Findings = output of `audit_new_selenium.py` on the module's files. "Before" is the baseline from 2026-12-10;
"Left" is what remains after the PR, each one justified below.

| PR | Modules | Before | Left | Status |
|---|---|---:|---:|---|
| 0+1 | docs, `tools/audit_new_selenium.py`; `auth`, `error_page`, `country_search`, `dashboard`, `activity_log`, `user_profile`, `navigation`, `managerial_console`, `accountability`, `filters` | 172 | 5 | 🟡 in review |
| 2 | `people`, `programme_population` | 122 | 0 | 🟡 in review |
| 3 | `program_details` | 149 | 0 | 🟡 in review |
| 4 | `generic_import`, `registration_data_import` | 20 | 0 | 🟡 in review |
| 5 | `payment_verification` | 55 | 0 | 🟡 in review |
| 6 | `payment_module` part A (all files except B) | 96 | 0 | 🟡 in review |
| 7 | `payment_module` part B: `test_payment_plan_group.py`, `test_payment_plan_lifecycle.py`, `test_top_up_payment_plan.py`, `conftest.py` | 26 | | ⬜ |
| 8 | `targeting` | 66 | | ⬜ |
| 9 | `grievance` (after migration module 20) | 122 | | ⬜ |
| 10 | shared helpers (`assert_labels`, `label`, `open_from_menu`) → `extras/test_utils` | | | ⬜ |

## Notes per module

### PR 0+1: docs and small modules (done)
- The pagination bar is asserted as one exact text, e.g.
  `assert_exact_text("Rows per page:\n10\n1–1 of 1", 'div[data-cy="table-pagination"]')`, replacing
  `.MuiTablePagination-select`. Use the same pattern in the remaining modules.
- Table header order is asserted as `assert_exact_text("Col A\nCol B", "thead tr")`. Cells without a `data-cy` are
  addressed with `td:nth-child(n)`.
- Activity log timestamps are compared exactly with the stored `LogEntry.timestamp` (the business area's timezone is
  UTC) instead of today's date.
- The 5 findings left, kept on purpose:
  - `user_profile` (4): the effective timezone is shown next to the current clock time in `current-local-time`, so it
    can't be matched exactly. The timezone source line has its own `data-cy="timezone-source"` and is exact.
  - `filters` (1): the searched value sits in a different column on each of the six lists, and targeting / payment
    plans render an extra `tbody` row, so the value is matched within the table.

### PR 2: `people` + `programme_population` (done)
- Detail pages are checked with `assert_labels(browser, {"Label": "value"})` from `programme_population/conftest.py`:
  the dict holds label names (data), and the helper builds `div[data-cy="label-<name>"]` and asserts each value exactly.
  Use it instead of `{selector: text}` dicts in the remaining modules.
- Table headers: some lists render `thead tr` text joined with spaces, others with newlines (households). Run the test
  once and copy the exact text from the failure message.
- Added `data-cy` hooks: `payments-household-table` (replaces the Payments XPath), `kab-title`,
  `sent-back-comment-text`, `time-series-value-<field label>-<round>`.
- `PDUOnlineEditFactory` calls moved into fixtures (`new_online_edit`, `online_edit_without_authorized_users`).
- Helper loops checked and kept: `open_from_menu` (nav sections), `assert_labels`, `check_rows`, `wait_for_rows` repeat a
  DOM action or assert over a fixed list; `online_edit_factory.make` branches on its argument inside a fixture.
  The permission tests call `online_edit_factory(status=...)` per parametrized status; that is a fixture-provided
  builder, not a factory class.

### PR 3: `program_details` (done)
- Added `data-cy` hooks: `helper-text-<field name>` on the Formik text, date and select fields' error text,
  `snackbar` on the global snackbar, and `activate-programme-to-create-cycle`. Use them for messages in the remaining modules instead of `wait_for_text`
  without a selector.
- API errors in the snackbar read `"<Field>: <message>"`, so the exact assert includes the field prefix.
- Loops moved out of tests: `type_slowly` (the description textarea drops characters when the text is sent at once)
  and `select_chip_options`, now methods of `HopeTestBrowser` in `extras/test_utils/selenium.py`.
- `program_with_purpose` passes `payment_plan_purposes=[ba_purpose]` to `ProgramFactory`: without it the factory adds a
  random purpose, which the old substring assert hid.
- Helpers checked and kept: `fill_programme_create_required_fields` branches on its `fill_dates` argument, not on
  test data; `add_time_series_field` loops over the given round names; `_programme` loops over cycles inside fixtures.

### PR 4: `generic_import` + `registration_data_import` (done)
- The generic import page is a Django template, not React. Added `data-cy` hooks in `generic_import/upload.html`
  (`generic-import-title`, `file-upload-label`, `file-upload-main-text`, `file-upload-sub-text`, `button-submit`) in
  place of the CSS-class selectors. The script doesn't flag non-`.Mui` classes, so these were found by hand.
- The upload alert is compared exactly with `upload_alert(rdi)` (`generic_import/conftest.py`). It shows the status
  at upload time, which is always "Import Scheduled", not the status the import ends in.
- The 403 page is checked on `#content h1`, `#content pre` and the exact page title, not on `body`.
- `"Missing required columns" in rdi.error_message` stays a substring check: it is long backend prose.
- `registration_data_import`: all asserts are exact. "RDI refused" uses PR 3's `data-cy="snackbar"`.

### PR 5: `payment_verification` (done)
- Added `data-cy` hooks `payment-status` and `payment-verification-status` on the two STATUS fields of the
  verification payment details page (`VerificationPaymentDetails.tsx`). Both had `label-STATUS`, so the test used to
  read both and check `endswith`.
- Snackbar messages ("Payment has been verified.", "Verification plan has been deleted.", …) and dialog titles
  (`div[role="dialog"] h2`) are exact, using PR 3's `data-cy="snackbar"`.
- `:contains(...)` on the payment link → exact assert on the row's first cell, then a click on its link (the plan has
  one payment).
- Detail pages use `assert_labels`. Reconciliation "SUCCESSFUL" is `100%`: the old `assert_text("0%")` matched it as a
  substring.
- `wait_for_text` + `assert_exact_text` pairs collapsed into one `assert_exact_text`, which already waits.

### PR 6: `payment_module` part A (done)
- Added `data-cy` hooks: `payment-row-<unicefId>`, `payment-id-cell` and `ineligibility-causes-cell` on the payee list
  rows, `eligible-payments-filters` / `not-eligible-payments-filters` on its two filter bars, `payment-plan-row-<unicefId>`
  on the payment plans list, `finance-closure-closed-by`, `document-title` / `document-file` on supporting documents,
  `extra-fields-title` / `fsp-extra-fields-title` on the payment details page, `instruction-status` on the follow-up
  instruction header (the child plans table renders more `status-container`s), `xlsx-errors` on the XLSX import error
  text (its container also holds the "Errors:" heading), and `helper-text-currency` on the currency autocomplete
  (same pattern as PR 3's Formik fields).
- The entitlement XPath (`contains(., amount)`) → exact text of `entitlement-quantity-cell` in the payment's row:
  `PLN 10.00 (USD 5.00)`. Both rows are checked now; the flat amount test used to check one.
- `.MuiSelect-select(.Mui-disabled)` → `div[data-cy="input-entitlement-formula"] input:disabled` / `:enabled` (the
  Select's native input carries the `disabled` attribute).
- `assert "X" not in thead.text` in `test_payment_plan_not_eligible.py` → one exact header assert. The raw
  `ActionChains` hover, `execute_script` scroll and `find_elements(...)[0]` → `hover_on_element`, `click` and a
  selector scoped to `eligible-payments-filters`.
- XLSX edits moved out of the test bodies into helpers with explicit cells instead of loops
  (`save_with_entitlements`, `_save_xlsx_with_deliveries`). They can't be fixtures: the file is downloaded mid-test.
  `_save_xlsx_with_deliveries` writes to `tmp_path` instead of leaking `NamedTemporaryFile(delete=False)` files.
- Exact asserts exposed texts the substring checks hid: Target Population and Currency are required on the new payment
  plan form (`…\u2009*`), the AFN total is `60 AFN (0.69 USD)` (rate from the committed `exchange_rates.json`), the
  FX rate shows `4.00000000`, the export snackbar is `Exporting XLSX started. Please check your email.`, the not
  eligible header renders `Status Ineligibility Cause` with a space.
- The three copies of `_open_payment_plan` → `payment_plan_url` from `conftest.py`.

### PR 7: `payment_module` part B
- `.save()` setup in test bodies: `test_payment_plan_group.py:793,1130`.
- Check the helper loops `_set_delivered_quantities` and `_create_source_plan`.
- Inline the constants in `conftest.py`.

### PR 8: `targeting`
- Double lookups: `test_exclude_individual_ids_social_worker.py:137`, `test_target_population.py:180`.
- Check the loop in the `select_many` helper (`conftest.py:94`).

### PR 9: `grievance`
- 11 XPath selectors in `test_feedback.py` (`row_with` and the household / individual row clicks).
- `browser = login`: `test_household_data_update_admin_area.py:22`.
- `assert_true(is_text_visible(...))` → exact asserts.
- `ticket.save` at `test_needs_adjudication_management.py:231`: move it into a fixture. If the change made while the
  operator is deciding *is* the scenario, keep it and explain why in the PR description.
- Check the helper loops in `test_my_tasks.py`, `test_feedback.py` and `test_ticket_details.py`.

### PR 10: shared helpers
- Raised in review of PR #6655. `assert_labels`, `label` and `open_from_menu` live in
  `programme_population/conftest.py` and are imported by `people`, `program_details`, `payment_module` and
  `payment_verification`. `docs/guide-dev/testing.md` says utils belong in `extras/test_utils`: move them to
  `HopeTestBrowser` / `extras/test_utils/selenium.py`.
- Drop the duplicate `assert_labels` in `grievance/test_ticket_details.py` (after PR 9).

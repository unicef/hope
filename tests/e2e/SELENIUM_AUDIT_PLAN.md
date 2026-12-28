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
- the same element looked up twice, or the same value read twice (e.g. two `option_labels(...)` calls);
- `wait_for_text` right before `assert_exact_text` on the same element;
- `wait_for_text("message")` with no selector (snackbars, form errors);
- helper loops that branch on test data;
- selector constants kept in a dict or list (`FILTERS = {...}`, `LIST_COLUMNS = {...}`);
- selector constants whose value starts on the next line (`NAME = (\n    'div[...]'\n)`);
- `:contains(...)` in a selector;
- CSS-class selectors that are not `.Mui*` (`.file-upload-label`, `button.submit-button`);
- a list's order asserted when the backend doesn't sort it.

The script flags every `assert_text`. One that checks long prose stays and is named in the PR description. Every other
finding must be fixed, or the PR description says why it stays.

## Checklist for every PR
1. **Exact asserts:** for a displayed value, use `assert_exact_text` on a selector that holds only the value (see
   "Assert values with an exact match" in `SELENIUM_E2E_PATTERNS.md`). `assert_exact_text` already waits, so don't put
   a `wait_for_text` or `wait_for_element_visible` on the same element before it (pass `timeout=` to the assert if it
   needs a longer wait). Use `wait_for_text` only to wait for a different element than the one you assert.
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
10. **Order:** assert the order of a list only if the backend sorts it (`Meta.ordering`, `order_by` in the view or
    serializer). Otherwise compare `sorted(...)` values, or address each row by a `data-cy` built from its id.
11. **Add a `data-cy` before keeping a loose assert:** if a value shares its element with other text, add a hook
    that holds only the value. Reviewers asked for this every time a finding was kept "on purpose". After adding one,
    check that it reaches the DOM: wrappers may drop unknown props (`BlackLink` did until PR 7), and a `data-cy` on a
    table header cell is not on the body cells.
12. **Helpers:** a helper that any module could use (typing, chip selects) goes on `HopeTestBrowser` in
    `tests/extras/test_utils/selenium.py`, not in a module `conftest.py`. Write temporary files to `tmp_path`.
13. Update the progress table below in the same PR.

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
| 7 | `payment_module` part B: `test_payment_plan.py`, `test_payment_plan_lifecycle.py`, `test_top_up_payment_list.py`, `conftest.py`, plus the refactor's new `test_create_payment_list.py`, `test_payment_list_details.py`, `test_payment_list_lifecycle.py` | 26 + 30 | 0 | 🟡 in review |
| 8 | `targeting` | 66 | 0 | 🟡 in review |
| 9a | `grievance`: `test_feedback.py`, `test_my_tasks.py`, `test_grievance_dashboard.py` | 68 | 0 | 🟡 in review |
| 9b | `grievance`: `conftest.py` and the ticket files | 63 | 1 | 🟡 in review |
| 10 | shared helpers (`assert_labels`, `label`, `open_from_menu`) → `extras/test_utils` | | | 🟡 in review |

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
- Detail pages are checked with `browser.assert_labels({"Label": "value"})` (on `HopeTestBrowser` since PR 10):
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
  instruction header (the child plans table renders more `status-container`s), and `xlsx-errors` on the XLSX import
  error text (its container also holds the "Errors:" heading). A `helper-text-currency` hook on the currency
  autocomplete was added and later removed: the "Currency is required" message no longer exists, so no test checks it.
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

### PR 7: `payment_module` part B (done)
- Rebased onto the Payment Plan refactor (#6448): Payment Plan Groups are now Payment Plans and the old Payment Plans
  are Payment Lists, so the files are `test_payment_plan.py` (was `test_payment_plan_group.py`),
  `test_payment_plan_lifecycle.py` and `test_top_up_payment_list.py`. Tests the refactor dropped (batches, the
  reactivate rebuild flow, payment plan delete, split disabled without permission) went with it.
- Added `data-cy` hooks: `payment-plan-row-<unicefId>` on the payment plans list rows, `delete-group-message` in the
  delete payment plan dialog, `payment-plan-header-name` on the payment plan page title (it also holds the id and
  status), and `top-up-fixed-label` / `top-up-custom-label` on the top-up amount labels. `BlackLink`
  now passes `data-cy` through on router links; it used to drop it.
- `.save()` in test bodies: the busy payment plan test is parametrized over the two XLSX background statuses
  (`busy_group` takes an indirect param) instead of saving the second one mid-test.
- `_set_delivered_quantities` searched the XLSX for payment ids and branched on them. The
  `mixed_reconciliation_file` fixture now returns the delivered quantity cell of every payment
  (`ReconciliationFile`), and `_save_delivered_quantities` writes the given cells.
- `_create_source_plan` looked the delivery mechanism up with `objects.filter(...).first() or Factory(...)`. It is a
  `topup_delivery_mechanism` fixture now. The amount files go to `tmp_path` instead of `NamedTemporaryFile(delete=False)`.
  The `CurrencyFactory` call in the edit test is a `pln_currency` fixture.
- Snackbars, dialog texts and form errors are exact (`snackbar`, `delete-group-message`,
  `helper-text-dispersionStartDate`, `helper-text-fixedAmount`). Selector constants in `test_payment_plan_lifecycle.py`
  are inlined; the by-collector split assert compares one list instead of looping.
- The linked payment lists modal has `table-cell-linked-payment-list-id` on the header cell only, so the linked id is
  read from `tbody td:nth-child(1)`.
- Inlined `ENTITLEMENT_RULE_NAME`, `ENTITLEMENT_RULE_DEFINITION` (a script false positive: `result.value = ...` looks
  like a selector) and `LIFECYCLE_PAYMENT_LIST_NAME` in `conftest.py`. `PAYMENT_PLANS_PROGRAM_NAME` and
  `TARGET_POPULATION_NAME` stay: they are data shared with `test_create_payment_list.py` and
  `test_payment_list_details.py`.
- The files the refactor added replace part A's `test_create_payment_plan.py` / `test_payment_plan_list.py` and
  `test_payment_plan_lifecycle.py`'s delete test (30 findings, not in the 2026-12-10 baseline). They got part A's
  treatment: selector constants and the `table_labels` loop inlined into exact `thead tr` asserts, `assert_labels` for
  detail and form values, exact snackbars, and the required error on `helper-text-paymentListId`. The payment plans
  list row is read through `payment-plan-row-<unicefId>`, the payment list id through `pp-unicef-id`. Exact asserts
  exposed `Target Population\u2009*`, the authorize snackbar's final period, and `-` for the payment plan values
  before a target population is picked.

### PR 8: `targeting` (done)
- Added `data-cy` hooks `permission-denied-title` and `permission-denied-permission` on the shared Permission Denied
  page (`PermissionDenied.tsx`). Use them instead of `wait_for_text("Permission Denied")` with no selector (grievance
  has one).
- Detail pages use `assert_labels`; the list and household table headers are one exact `thead tr` text; status, households
  count, criteria, page titles and snackbars ("Payment List has been rebuilt.", "Target Population Deleted") are exact.
- Table rows have no per-row `data-cy` with the ID, so IDs are read from `td:nth-child(1)`. The households / people
  tables are not sorted by ID: compare `sorted(...)` IDs. The list sorting test checks the first row after a header click,
  which the backend sorts.
- The page title of a target population that isn't built yet also shows the build status (`Test TP\n-`), so those two
  tests only wait for the name there and assert the details exactly.
- Exact asserts exposed texts the substring checks hid: `targeting_program` / `social_targeting_program` got a random
  extra purpose from `ProgramFactory` ("Purpose 13"), now fixed by passing `payment_plan_purposes=[tp_purpose]`; a cycle
  also offers its "Default Payment Plan" in the payment plan dropdown; after editing, the criteria show the factory rule
  (`What is the Household size?: 1 - 10`) next to the new one.
- Double lookups removed (`wait_for_element_visible` before `type` / `click` on the same element,
  `wait_for_element_clickable(x)` + `click(x)`).
- Kept: `select_many` loops over the given values (a DOM action over a fixed list); `HOUSEHOLD_BLOCK` /
  `INDIVIDUAL_BLOCK` are form field names that selectors are built from, not selectors.

### PR 9: `grievance`
Migration module 20 added files after the 2026-12-10 baseline (122), so the module had 131 findings on 2026-12-21. It
is split in two: 9a (feedback, My Tasks, dashboard: 68) and 9b (`conftest.py` and the ticket files: 63).

#### 9a (done)
- Added `data-cy` hooks: `feedback-row-<unicefId>` on the feedback list rows, and `household-id-<unicefId>` /
  `individual-id-<unicefId>` on the ID cell of the household / individual look-up tables. The rows keep their generic
  `household-table-row` / `individual-table-row`, which other tests use, and are picked with
  `tr[data-cy="household-table-row"]:has(td[data-cy="household-id-<id>"])` instead of the XPath `contains(.)`. 9b
  uses the same hooks for `household_row` / `member_row` in `conftest.py`.
- Feedback details and form values use `assert_labels`; the list header is one exact `thead tr` text, each filter is
  exact on its own `data-cy`, and the row values are read from `feedback-row-<id> td:nth-child(n)`. Form errors are
  exact on `helper-text-issueType` / `helper-text-description` instead of `wait_for_text` on `main-content`.
- "No results" rows are checked with their hint line (`No results\nTry adjusting your search…`), as in targeting.
- My Tasks: `_wait_for_rows` first waits for `table-fetching-progress` to go away (the table keeps the previous rows
  on screen while it refetches, and the count can be the same before and after), then checks the pagination exactly
  (`Rows per page:\n10\n1–N of N`) and compares the sorted
  IDs from `td:nth-child(2)` (the first cell holds the checkbox) instead of looking for each ID in `tbody`. The filter
  selects have no label, so their value is exact on the filter's `data-cy`.
- The denied My Tasks page is checked on PR 8's `permission-denied-title` / `permission-denied-permission`. The page
  joins every tab's permission list, so names repeat: the test compares the set of names.
- Dashboard: the nine selector constants became `assert_counts(browser, section, total, system, user)`, which builds
  the card's selectors from the section name.
- Kept: `answer_questionnaire` loops over the given fields (a DOM action and an assert over a fixed list); `_ticket`
  in `test_my_tasks.py` branches on its own `age` argument inside fixtures.

#### 9b (done)
- Added `data-cy` hooks: `note-author`, `note-date` and `note-description` in a ticket note (`note-name` holds the author
  and the date together); `na-similarity-score` and `na-reassign-new-individual` on the NA Tickets Management screen;
  `look-up-payment-record` / `look-up-linked-ticket` through a new `dataCy` prop on `LookUpButton` (default
  `look-up-button`).
- `:contains(...)` in `conftest.py`: `household_row` / `member_row` use 9a's id-cell hooks, and `look_up_button` is
  gone, replaced by the two new look-up hooks.
- Selector constants inlined, including the ones `conftest.py` exported (`PAGE_TITLE`, `NEXT`, `DIALOG_SUBMIT`,
  `CONSENT`, `DESCRIPTION`, `LOOK_UP_HOUSEHOLD`) and `LIST_COLUMNS` in `test_ticket_list.py`. `GRIEVANCE_PROGRAM_NAME`
  and `DOCUMENT_EXAMPLE` are data and stay.
- `test_ticket_details.py` imports the shared `assert_labels` instead of its own copy.
- NA comparison values are read per person from `na-comparison-row-<label> td:nth-child(2|3)`. The bulk action test
  checks the changed column of every row exactly (Status, Priority or Urgency) instead of looking for the text anywhere
  in the row.
- Messages: "Changes Approved" and the NA "skipped" message are exact on `snackbar`; the Latin name error on
  `helper-text-individualData.fullNameLatin`. The admin area test reads `td[data-cy="new-value"]` instead of the page body;
  `table-cell-new-value` is the column header.
- Exact asserts exposed texts the substring checks hid: the NA skipped message starts with `0 ticket(s) finalized.`; the
  admin panel title is `<unicef_id> - grievance_ticket_1`; the activity log row reads `status\nAssigned\nIn Progress`;
  the household members table shows the Latin name under the entered name (`Дмитро Коваль\nDmytro Koval`).
- The note date is compared exactly with the stored `TicketNote.created_at` (UTC), not today's date.
- Kept (1 finding): `ticket.save` in `test_na_finalize_skips_a_ticket_closed_while_the_operator_was_deciding`. Closing
  the ticket while the operator is deciding is the scenario, so it can't move into a fixture.
- `browser = login` alias removed.

### PR 10: shared helpers (done)
- Raised in review of PR #6655. `assert_labels`, `label` and `open_from_menu` lived in
  `programme_population/conftest.py` and were imported by `people`, `program_details`, `payment_module`,
  `payment_verification`, `targeting` and `grievance`. `docs/guide-dev/testing.md` says utils belong in
  `extras/test_utils`, so they moved to `extras/test_utils/selenium.py`: `browser.assert_labels({...})` and
  `browser.open_from_menu(program, *path)` are `HopeTestBrowser` methods, and `label(name)` is a module-level selector
  builder next to `ui_date`.
- `grievance/test_ticket_details.py` had its own copy of `assert_labels`; it is gone.
- A pure move: no test checks anything different.
- Kept in `programme_population/conftest.py`: the PDU helpers (`open_pdu_tab`, `upload_xlsx`, `prepare_xlsx_file`,
  `update_cell`, `rounds_data`, `create_pdu_attribute`) that `people` also imports. They drive the periodic data update
  screens, which both modules have, and aren't generic browser helpers.

# Selenium E2E Test Patterns — HOPE Project

Reference guide for writing SeleniumBase E2E tests in the HOPE project.

**Key files:**

- `tests/e2e/helpers/selenium_base.py` — `HopeTestBrowser` (extends `seleniumbase.BaseCase`)
- `tests/e2e/new_selenium/conftest.py` — shared `browser`, `login`,
  fixtures
- `tests/e2e/conftest.py` — autouse DB fixtures (`create_super_user`, `create_unicef_partner`, etc.)

---

## Test Style Rules (MANDATORY)

**These rules are non-negotiable. Violations will cause test failures or flaky runs.**

1. **No `autouse=True`** on test data fixtures. Only infrastructure fixtures
   (e.g. `test_failed_check`, `clear_default_cache`) may be autouse.
   Test data fixtures must be explicitly requested by the test function.
2. **No `browser.sleep()`** — use `wait_for_element_clickable`, `wait_for_element_visible`,
   or `wait_for_element_absent` instead. Only as a last resort for CSS animations.
3. Tests MUST be plain functions (`def test_*()`), never classes.
4. One test = one scenario. Use `pytest.mark.parametrize` instead of loops.
5. No `if / for / while` inside test bodies or test helper functions.
   Loops in helpers are acceptable only for repetitive DOM actions (e.g. filling N round-name inputs).
6. Test data created exclusively in fixtures using factories from
   `extras.test_utils.factories` (not `old_factories`).
7. Use `db` fixture, NOT `transaction=True` / `transactional_db`.
8. Prefer CSS selectors with `data-cy` attributes over XPath.
9. Use `login` fixture directly — do not alias (`browser = login`).
10. Mock only external dependencies (network, S3, Celery). Never mock code under test.
11. Assert displayed values with `assert_exact_text`, on a selector that holds only the value.
    `assert_text` is a substring match (`"1"` passes for `"10"` or `"SYSTEM-GENERATED 1"`), so use it only for
    long prose where an exact match is impractical. Use `wait_for_text` only to wait for the page to update.
    `assert_exact_text` already waits for the text, so don't put a `wait_for_text` on the same element before it.
12. No module-level selector constants: write selectors directly in the test. A selector built from data
    (e.g. a table row for a given `unicef_id`) may be a small helper function.
13. No XPath and no CSS-class selectors (`.MuiSelect-select`, `.Mui-disabled`, ...). Use `data-cy`, then
    `role` / `aria-*` / `name`. If the element has none of these, add a `data-cy` in the frontend.
14. Look up an element once: chain the action onto the wait, or keep the `WebElement` (see below). The same goes
    for values: read them once into a variable (`labels = option_labels(...)`) instead of calling the reader twice.
15. Assert the order of a list only when the backend sorts it (`Meta.ordering`, `order_by` in the view or
    serializer). Otherwise compare `sorted(...)` values, or find each row by a `data-cy` built from its id.
16. Helpers any module could use go on `HopeTestBrowser` (`tests/extras/test_utils/selenium.py`), not in a module
    `conftest.py`. Write temporary files to `tmp_path`, not `NamedTemporaryFile(delete=False)`.

Check a module with `python tests/e2e/tools/audit_new_selenium.py tests/e2e/new_selenium/<module>`.

---

## Architecture

```
HopeTestBrowser (extends seleniumbase.BaseCase)
    └── browser fixture  (tests/e2e/new_selenium/conftest.py)
        └── login fixture
            └── test functions using login.click(), login.type(), login.assert_text()
```

`HopeTestBrowser` provides HOPE-specific helpers on top of SeleniumBase:

- `login(username)` — clears browser storage and logs in with a server-side session cookie (no login form)
- `select_listbox_element(name)` — selects from MUI `ul[role="listbox"]` dropdowns
- `select_option_by_name(name)` — selects from `data-cy="select-option-*"` dropdowns
- `scroll_main_content(scroll_by)` — scrolls the MUI main content area

Existing raw Selenium tests (`Common → BaseComponents → PageObject`) are unaffected.

---

## Fixture Setup

The `browser` and `login` fixtures are defined in `tests/e2e/new_selenium/conftest.py`.
Do NOT redefine them. Create local `conftest.py` only for domain-specific data fixtures.

### Autouse fixtures (from parent conftest.py)

These fixtures already exist and run automatically. Do **not** add new autouse fixtures — this is prohibited by the new-style test rules (see rule 1 above).

| Fixture                            | Creates                                               |
| ---------------------------------- | ----------------------------------------------------- |
| `create_super_user`                | User (`superuser`/`testtest2`), partners, roles, DCTs |
| `create_unicef_partner`            | UNICEF + UNICEF HQ partners                           |
| `create_role_with_all_permissions` | Role with all permissions                             |
| `clear_default_cache`              | Clears Django cache                                   |
| `cache_per_xdist_worker`           | Gives each xdist worker its own Redis database        |
| `never_answer_304`                 | Stops the API answering `304 Not Modified`            |
| `reuse_browser_session`            | One Chrome per xdist worker (new_selenium)            |

The browser is shared by all tests on a worker. The `browser` fixture resets it after each test
(cookies, storage, extra tabs, alerts), so a test must not rely on state left by another one.

### On-demand fixtures

| Fixture                   | Creates                              |
| ------------------------- | ------------------------------------ |
| `business_area`           | Afghanistan BA with flags, settings  |
| `live_server_with_static` | Django live server with static files |

---

## SeleniumBase API Quick Reference

Full docs: [seleniumbase.io/help_docs/method_summary](https://seleniumbase.io/help_docs/method_summary/)

### Wait instead of sleep

```python
# BAD
browser.click(INPUT_NAME)  # dismiss picker
browser.sleep(0.3)  # flaky
browser.click(INPUT_END_DATE)

# GOOD
browser.click(INPUT_NAME)  # dismiss picker
browser.wait_for_element_clickable(INPUT_END_DATE)
browser.click(INPUT_END_DATE)
```

### Fetch element once for click + type

```python
# BAD — two DOM lookups
browser.click(INPUT_START_DATE)
browser.send_keys(INPUT_START_DATE, "2024-01-01")

# GOOD — one lookup
el = browser.find_element(INPUT_START_DATE)
el.click()
el.send_keys("2024-01-01")
```

### Chain click onto wait_for_element_visible

`wait_for_element_visible` returns the located `WebElement`. Chain `.click()` directly
instead of making a second lookup with `browser.click(same_selector)`.

```python
# BAD — wait finds the element, then click finds it again
browser.wait_for_element_visible('button[data-cy="button-save"]')
browser.click('button[data-cy="button-save"]')

# GOOD — one lookup
browser.wait_for_element_visible('button[data-cy="button-save"]').click()
```

### Assert values with an exact match (rule 11)

`LabelizedField` renders the label and the value inside `labelized-field-container-*`, so the container's text is
`"SYSTEM-GENERATED\n2"`. Point at the value element instead.

```python
# BAD — substring match on a container that also holds the label
browser.assert_text("2", 'div[data-cy="labelized-field-container-total-number-of-tickets-system-generated"]')

# GOOD — exact match on the value only
browser.assert_exact_text(
    "2",
    'div[data-cy="labelized-field-container-total-number-of-tickets-system-generated"] '
    'div[data-cy="label-SYSTEM-GENERATED"]',
)
```

For detail pages with several labelled fields, use the shared helpers in `extras/test_utils/selenium.py`:
`browser.assert_labels({"Status": "OPEN", "Programme": program.name})` asserts each `div[data-cy="label-<name>"]`
exactly, and `label("<name>")` returns that selector for a single field. `browser.open_from_menu(program, "Main Menu",
"Items")` opens a programme and follows the side menu.

Messages have value-only hooks too:
- Formik field errors: `[data-cy="helper-text-<field name>"]` (text, date and select fields), e.g.
  `assert_exact_text("Sector is required", '[data-cy="helper-text-sector"]')`.
- Snackbar messages: `div[data-cy="snackbar"]`. API errors are shown as `"<Field>: <message>"`, e.g.
  `"End Date: End date must be the same as or after the latest cycle."`.

---

## Selector Conventions

All interactive elements use `data-cy` attributes. Common patterns:

```python
# Buttons
'a[data-cy="button-new-program"]'

'button[data-cy="button-next"]'
'button[data-cy="button-save"]'

# Inputs
'input[data-cy="input-name"]'
'textarea[data-cy="input-description"]'
'input[name="startDate"]'  # date inputs use name attr

# Dropdowns (click to open, then use helper)
'div[data-cy="select-sector"]'  # → browser.select_option_by_name("Child Protection")
'div[data-cy="input-beneficiary-group"]'  # → browser.select_listbox_element("Main Menu")

# Labels / display values
'div[data-cy="label-Sector"]'
'h5[data-cy="page-header-title"]'
'div[data-cy="status-container"]'

# Navigation
'a[data-cy="nav-Programmes"]'
'a[data-cy="nav-Programme Details"]'
```

Discover selectors in the frontend source or browser DevTools — search for `data-cy`.

---

## Writing a New Test

### 1. File structure

See `tests/e2e/new_selenium/program_details/test_create_program.py` as the first example of a new-style Selenium test.

### 2. Template

```python
import pytest
from extras.test_utils.selenium import HopeTestBrowser

pytestmark = pytest.mark.django_db()


def test_feature_scenario(login: HopeTestBrowser) -> None:
    # Navigate
    login.click('a[data-cy="nav-Programmes"]')
    login.wait_for_text("Expected Title", 'h5[data-cy="page-header-title"]')

    # Interact
    login.click('button[data-cy="button-action"]')
    login.type('input[data-cy="input-field"]', "value")

    # Assert
    login.assert_exact_text("Expected Value", 'div[data-cy="label-Field"]')
```

## Running Tests

Setup and run commands are in `README.md` (section 5). To watch a test, drop `--headless`; add
SeleniumBase's `--demo` to slow it down and highlight each action:

```bash
tox -e tests -- pytest tests/e2e/new_selenium/program_details/test_create_program.py --demo --no-migrations --create-db

# Lint after changes
tox -e lint
```

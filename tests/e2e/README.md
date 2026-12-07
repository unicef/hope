# Running the Selenium (e2e) tests locally

The e2e suite drives a real Chrome against Django's live test server. It has two kinds of tests:

- **New tests** in `tests/e2e/new_selenium/` use SeleniumBase. See `SELENIUM_E2E_PATTERNS.md` for how
  to write them.
- **Old tests**, everything else under `tests/e2e/` (e.g. `payment_module/`, `grievance/`,
  `targeting/`, `filters/`), use plain Selenium with the page objects in `tests/e2e/page_object/` and
  the `driver`/`browser` fixtures from `tests/e2e/conftest.py`. They are being moved to
  `new_selenium` (progress in `SELENIUM_MIGRATION_PLAN.md`) but still run in CI until then.

Both kinds need the same setup and run with the same commands below.

## 1. Prerequisites

- Python dependencies installed with `uv sync`
- [bun](https://bun.sh) for building the frontend
- Google Chrome (SeleniumBase downloads a matching chromedriver itself)
- Docker, for Postgres, Redis and Elasticsearch
- macOS on Apple Silicon: the PDF libraries WeasyPrint loads when Django starts. Homebrew puts them
  in `/opt/homebrew/lib`, which the dynamic loader doesn't search by default, so export the path
  too (e.g. in `.envrc`; tox passes it through):

  ```bash
  brew install pango
  export DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib:$DYLD_FALLBACK_LIBRARY_PATH
  ```

## 2. Environment

Copy `.envrc.example` to `.envrc`, fill it in, and load it (`direnv allow` or `source .envrc`).
Running through tox (below) sets the remaining test-only variables (`SECRET_KEY`, `TESTS_ROOT`,
`CELERY_TASK_ALWAYS_EAGER`, ...) for you.

## 3. Start the services

```bash
docker compose -f development_tools/compose.yml up -d
```

## 4. Build the frontend

The tests run against the built React bundle in `src/hope/apps/web/static/web/`. That folder is
gitignored and **nothing rebuilds it for you**, so build it once, and again whenever you pull
frontend or API changes:

```bash
tox -e frontend
```

This installs JS dependencies, regenerates the REST API types (`src/frontend/src/restgenerated/`
is gitignored except `core/`, so a fresh clone has none) and builds the bundle. Type generation runs
`manage.py generate_openapi`, so the environment from step 2 must be set.

Outside tox the equivalent is `bun install --frozen-lockfile && bun run generate-rest-api-types &&
bun run build-for-backend` in `src/frontend`. On Apple Silicon macOS, `generate-rest-api-types`
fails to load pango because bun runs scripts through `/bin/sh`, which drops
`DYLD_FALLBACK_LIBRARY_PATH` — use `tox -e frontend` there.

## 5. Run the tests

```bash
# whole suite, the way CI runs it
tox -e tests -- pytest tests/e2e -m selenium --headless -n auto --dist=loadgroup --no-migrations --create-db

# one directory, file or test
tox -e tests -- pytest tests/e2e/new_selenium/payment_verification --headless --no-migrations --create-db
tox -e tests -- pytest tests/e2e/targeting/test_targeting.py --no-migrations --create-db
tox -e tests -- pytest "tests/e2e/new_selenium/payment_verification/test_activate_verification_plan.py::test_activate_verification_plan_flow" --headless --no-migrations --create-db
```

Notes:

- Pass `--headless`. Without it every xdist worker opens its own visible Chrome window
  (`-n auto` on a 10-core machine means 10 windows). Drop it only when you want to watch a test.
- `--create-db` is needed after model changes; `--reuse-db` is faster otherwise.
- Old tests always run Chrome headless (set in the `driver` fixture), so `--headless` only affects
  `new_selenium` tests.
- SeleniumBase saves failure screenshots and page sources for `new_selenium` tests in `latest_logs/`,
  under the directory you ran pytest from. Old tests save screenshots to `tests/build/screenshot/`.
- If a run is interrupted, leftover drivers can block the next one: `pkill -f chromedriver`.

# Running the Selenium (e2e) tests locally

The e2e suite drives a real Chrome against Django's live test server. The tests live in
`tests/e2e/new_selenium/` and use SeleniumBase. See `SELENIUM_E2E_PATTERNS.md` for how to write them.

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
tox -e tests -- pytest tests/e2e/new_selenium/targeting/test_tp_list.py --headless --no-migrations --create-db
tox -e tests -- pytest "tests/e2e/new_selenium/payment_verification/test_activate_verification_plan.py::test_activate_verification_plan_flow" --headless --no-migrations --create-db
```

Notes:

- Pass `--headless`. Without it every xdist worker opens its own visible Chrome window
  (`-n auto` on a 10-core machine means 10 windows). Drop it only when you want to watch a test.
- `--create-db` is needed after model changes; `--reuse-db` is faster otherwise.
- SeleniumBase saves failure screenshots and page sources in `latest_logs/`, under the directory you
  ran pytest from. CI uploads it, together with the HTML report from `tests/build/report/`, as the
  `report-<group>` artifact.
- If a run is interrupted, leftover drivers can block the next one: `pkill -f chromedriver`.

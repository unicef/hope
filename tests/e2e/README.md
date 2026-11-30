# Running the Selenium (e2e) tests locally

The e2e suite drives a real Chrome against Django's live test server. New tests live in
`tests/e2e/new_selenium` and use SeleniumBase; see `SELENIUM_E2E_PATTERNS.md` for how to write them.

## 1. Prerequisites

- Python dependencies installed with `uv sync`
- [bun](https://bun.sh) for building the frontend
- Google Chrome (SeleniumBase downloads a matching chromedriver itself)
- Docker, for Postgres, Redis and Elasticsearch
- macOS only: the PDF libraries WeasyPrint loads at import time:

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
frontend changes:

```bash
cd src/frontend && bun install && bun run build-for-backend
```

With a stale bundle, tests fail on markup the old build lacks, for example
`Element {a[data-cy="nav-Grievance"]} has no attribute {aria-expanded}!`.

## 5. Run the tests

```bash
# whole suite, the way CI runs it
tox -e tests -- pytest tests/e2e -m selenium --headless -n auto --dist=loadgroup --no-migrations --create-db

# one directory, file or test
tox -e tests -- pytest tests/e2e/new_selenium/payment_verification --headless --no-migrations --create-db
tox -e tests -- pytest "tests/e2e/new_selenium/payment_verification/test_activate_verification_plan.py::test_activate_verification_plan_flow" --headless --no-migrations --create-db
```

Notes:

- Pass `--headless`. Without it every xdist worker opens its own visible Chrome window
  (`-n auto` on a 10-core machine means 10 windows). Drop it only when you want to watch a test.
- `--create-db` is needed after model changes; `--reuse-db` is faster otherwise.
- SeleniumBase saves failure screenshots and page sources for `new_selenium` tests in `latest_logs/`,
  under the directory you ran pytest from.
- If a run is interrupted, leftover drivers can block the next one: `pkill -f chromedriver`.

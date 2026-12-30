# Local playbook: test the System Flagging close script

You will fill your local database with 105,000 fake tickets, close them, reopen them and clean up. It takes about
10 minutes. Run everything from the root of the HOPE repo.

| File | What it is |
|---|---|
| `src/hope/one_time_scripts/close_system_flagging_tickets.py` | the script: `dry_run`, `close_tickets`, `rollback_tickets` |
| `development_tools/seed_system_flagging_tickets.py` | creates and removes the fake tickets, refuses any database that isn't local |
| `tests/unit/apps/one_time_scripts/test_close_system_flagging_tickets.py` | unit tests |

## 0. Before you start

- [ ] Your checkout matches your local database. The branch `onetimescript/bulk-add-individual-from-xlsx-file` is much older
      than `develop`, so on a database migrated from `develop` the script fails with `column ... does not exist`. Switch to
      `develop` first; the three files come along as long as they're not committed.
- [ ] Postgres and Redis are running. **Don't run `make services` or `make uts` from the old branch while HELL is up:** its
      `compose.yml` replaces Redis 8 with Redis 4, and the HELL workers stop.
- [ ] The programme `t3st` in `afghanistan` exists and has people (`make initdemo` creates it).

## 1. Unit tests

```bash
make uts-single-worker ARGS=tests/unit/apps/one_time_scripts/test_close_system_flagging_tickets.py
```

**Expected:** `10 passed`.

## 2. Create the fake tickets (about 30 seconds)

If you're not sure whether there are seeded tickets already, do step 7 first. Seeding twice doubles the numbers below.

```bash
uv run python manage.py shell < development_tools/seed_system_flagging_tickets.py
```

**Expected:** `Test Program: 105000 System Flagging tickets, of which 102900 open.`

For a quicker test put `TICKETS=5000` in front of the command. For another programme add `BA=<slug> PROGRAM=<code>`. The
numbers below will then be different.

## 3. Dry run (changes nothing)

```bash
uv run python manage.py shell -c "from hope.one_time_scripts.close_system_flagging_tickets import dry_run; dry_run('afghanistan', 't3st')"
```

**Expected:**

| Line | Value |
|---|---|
| `Already closed` | 2100 |
| `Open` | 102900 |
| `Skipped (approved)` | 350 |
| `WOULD BE CLOSED` | 102550 |

## 4. Check that a wrong number is refused

```bash
uv run python manage.py shell -c "from hope.one_time_scripts.close_system_flagging_tickets import close_tickets; close_tickets('afghanistan', 't3st', 'root@root.com', expected_count=1)"
```

**Expected:** an error that ends with `Expected 1 tickets but found 102550. Nothing changed, run dry_run again.`

## 5. Close (1-2 minutes)

```bash
uv run python manage.py shell -c "from hope.one_time_scripts.close_system_flagging_tickets import close_tickets; close_tickets('afghanistan', 't3st', 'root@root.com', expected_count=102550)"
```

**Expected at the end:** `Closed 102550. Still left to close: 0`

To test an interrupted run, press Ctrl+C halfway, repeat step 3, then repeat step 5 with the new number.

Check in the UI (`make serve` and `make frontend`, http://localhost:3000, Test Program, Grievance, system-generated tickets):

- tickets are Closed, and the 350 approved ones are still open
- a closed ticket has an Activity Log entry with its old status and Closed

## 6. Rollback (1-2 minutes)

```bash
uv run python manage.py shell -c "from hope.one_time_scripts.close_system_flagging_tickets import rollback_tickets; rollback_tickets('afghanistan', 't3st', 'root@root.com')"
```

**Expected at the end:** `Reopened 102550. Still left to roll back: 0`

Repeat step 3. All numbers must be the same as the first time, including the ones under `By status`.

## 7. Clean up (about 1 minute)

```bash
CLEANUP=1 uv run python manage.py shell < development_tools/seed_system_flagging_tickets.py
```

**Expected:** `Test Program: 0 System Flagging tickets, of which 0 open.`

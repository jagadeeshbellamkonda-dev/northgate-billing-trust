# Northgate Water billing trust pipeline

A teaching project. Northgate Water is a fictional UK utility.

## Problem

Three daily CSV exports about billing queries must be checked before they are loaded into MySQL. Some rows cannot be linked or traced, some disagree with other sources, and some are out of date. People need to know which data they can rely on, what is waiting for a decision and what cannot be answered today.

Python decides each row's route. MySQL constraints are the safety net that refuses bad rows even if Python has a bug.

## Specification

| Document | Contents |
|---|---|
| `docs/rules.md` | Rules NW-001 to NW-006 |
| `docs/decisions.md` | Precedence, review queue, pause scope |
| `docs/test_plan.md` | Expected route for every source row |
| `docs/questions.md` | Business questions and expected answers |

## How to run

Needs Python and MySQL 8.0.16 or later (earlier versions ignore `CHECK` constraints). Run every command from the project root, in PowerShell.

```powershell
# 1. Dependencies
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. MySQL settings (writes .env; the password is not displayed)
.\.venv\Scripts\python.exe setup_env.py

# 3. Create the database. WARNING: drops northgate_billing and its data.
#    You can also open and run the file in MySQL Workbench.
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p -e "source sql/schema.sql"

# 4. Check without a database
.\.venv\Scripts\python.exe load.py --dry-run

# 5. Load
.\.venv\Scripts\python.exe load.py

# 6. Business questions
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p -t -e "source sql/questions.sql"

# Tests
.\.venv\Scripts\python.exe -m pytest
```

`sql/schema.sql` and `sql/questions.sql` name `northgate_billing` directly. If you change `MYSQL_DATABASE`, change them too.

### Options for `load.py`

| Option | Default | Meaning |
|---|---|---|
| `--source` | `data/raw` | Folder holding the three CSV files |
| `--load-time` | `2026-11-27 06:00:00` | Scheduled load time, used for freshness |
| `--dry-run` | off | Validate and report. No database connection, so conflicts with stored rows are not checked |

| Exit code | Meaning |
|---|---|
| 0 | Completed |
| 2 | Completed, but at least one row or file is paused |
| 1 | Failed |

If a run fails, one message is printed and nothing is written. The one exception: if the connection drops during `COMMIT`, the message says to check `load_runs`.

To see the pause behaviour: `.\.venv\Scripts\python.exe load.py --source data/raw_missing_column`

### Tests

Unit tests need no database. Integration tests are skipped when `.env` is missing; otherwise they drop and recreate `northgate_billing_test` (never `northgate_billing`), so the MySQL user needs permission to do that. If `.env` exists but MySQL is unavailable, they fail.

## Data flow

```text
data/raw/*.csv
   |  load.py reads and hashes the files
   v
validate.py  <-- load time, hashes of rows already stored
   |  one route per source row
   v
load.py: one transaction
   |-- TRUSTED, LOAD_WARNING --> accounts, billing_queries, query_reviews
   |-- HUMAN_REVIEW ----------> review_queue
   |-- every row, every run --> route_log   (REJECT and PAUSE_LOAD live only here)
   |-- one per run -----------> load_runs
   v
load report (routes per file, decision, questions that cannot be answered)
```

## Routes

A row leaves on exactly one route. The highest wins, and every failed rule is still logged.

`PAUSE_LOAD` > `REJECT` > `HUMAN_REVIEW` > `LOAD_WARNING` > `TRUSTED`

- **Dependencies:** `accounts` → `billing_queries` → `query_reviews`.
- **Paused file:** it and the files that depend on it are paused. Their rows get no row-level checks.
- **Blocked rows:** a row whose parent is paused, rejected or queued takes the parent's route and primary rule.
- **Staleness** is judged row by row and not inherited. Exactly 24 hours passes.

### Structural checks

These are not Northgate business rules. They cover cases `docs/rules.md` does not.

| ID | Route | When |
|---|---|---|
| SYS-FILE | PAUSE_LOAD | File cannot be read, or repeats a header column |
| SYS-CONFLICT | PAUSE_LOAD | ID already stored with a different `row_hash` |
| SYS-ROW | REJECT | Row has the wrong number of fields |
| SYS-REQUIRED | REJECT | Required value is blank |
| SYS-FORMAT | REJECT | Bad number or timestamp, or value too long |
| SYS-ENUM | REJECT | Value not in the allowed list |
| SYS-DUPLICATE | REJECT | Repeated `account_id` or `review_id` |
| SYS-REF | REJECT | Linked account or query is not in this delivery |

## What the pipeline will never do

- **Repair data.** No date reformatting, trimming or guessing. Whitespace-only values count as blank.
- **Overwrite silently.** Only plain `INSERT` is used. A changed row is paused and the stored row stays.
- **Drop a row without a route.** Every row it can read is written to `route_log`. A file it cannot read is recorded as paused in `load_runs`.

## Rerunning

`row_hash` covers every source column except `extract_generated_at`. Rerunning the same files adds no trusted or queued rows; it adds one `load_runs` row and a new set of `route_log` rows.

## Limitations

- The database backs up NW-001, NW-002 and NW-003 only. It checks that a date is valid, not how it was written in the file. NW-004, NW-005 and NW-006 are enforced only in Python.
- Stored `extract_generated_at` and `is_stale` describe the first load of a row. Later freshness appears only in `route_log`.
- A genuine change at source, such as `review_status` moving from `PENDING` to `APPROVED`, pauses that row and its reviews on every run. Northgate needs to decide how updates should be accepted.
- There is no process for resolving or removing review queue rows.
- Links are checked against the current delivery only.
- Timestamps carry no time zone and are compared as written.

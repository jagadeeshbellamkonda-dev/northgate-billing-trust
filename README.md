# Northgate Water billing trust pipeline

A teaching project. Northgate Water is a fictional UK utility, and all the data in this repository is fictional.

## Problem

Three daily CSV exports about billing queries must be checked before they are loaded into MySQL.\
Some rows cannot be linked or traced, some disagree with other sources, and some are out of date.\
People need to know which data they can rely on, what is waiting for a decision and what cannot be answered today.

## Results at a glance

From [docs/results.md](docs/results.md). Run date: 29 Nov 2026, MySQL 8.0.44 on Windows 11, load time `2026-11-27 06:00:00`.

| Check | Expected | Actual | Result |
|---|---|---|---|
| Every source row matches docs/test_plan.md (2 runs, 58 rows) | all match | 58/58 | ✅ |
| accounts routes | 7 trusted, 1 reject | 7 / 1 | ✅ |
| billing_queries routes | 6 trusted, 5 reject, 1 review, 1 warning | 6 / 5 / 1 / 1 | ✅ |
| query_reviews routes | 7 trusted, 1 held | 7 / 1 | ✅ |
| Rerun same files (idempotency) | 0 new trusted rows | 0 (counts 7/7/7/1, load_runs 2) | ✅ |
| Changed row, same id | PAUSE_LOAD, no overwrite | integration test passed | ✅ |
| Missing column | queries + reviews pause, accounts load | integration test passed | ✅ |
| Failure part-way | nothing written | integration test passed | ✅ |
| DB refuses DISPUTE/REFUND without account | refused by CHECK | integration test passed | ✅ |
| Wrong credentials | one clear message, no traceback, nothing written | seen on a real typo | ✅ |
| Unit tests (no DB) / integration tests | pass | 104 / 8 | ✅ |

## Before and after

### Counting reviewed queries: `COUNT(*)` against `COUNT(DISTINCT)`

The question: how many trusted queries have had at least one review? Query Q12 has two review events, REV-007 (`NEEDS_INFO`) and REV-008 (`APPROVED`), so a join returns Q12 twice.

Before (wrong):

```sql
SELECT COUNT(*) AS reviewed_queries
FROM billing_queries q
JOIN query_reviews r ON r.query_id = q.query_id
WHERE q.received_at BETWEEN @date_from AND @date_to
  AND r.reviewed_at <= @date_to;
-- 7: counts review events
```

After (correct):

```sql
SELECT COUNT(DISTINCT q.query_id) AS reviewed_queries
FROM billing_queries q
JOIN query_reviews r ON r.query_id = q.query_id
WHERE q.received_at BETWEEN @date_from AND @date_to
  AND r.reviewed_at <= @date_to;
-- 6: counts queries
```

The date variables are set in [sql/questions.sql](sql/questions.sql). All five questions are defined in [docs/questions.md](docs/questions.md).

### Rerunning the same files

| Table | After run 1 | After run 2 |
|---|---|---|
| `accounts` | 7 | 7 |
| `billing_queries` | 7 | 7 |
| `query_reviews` | 7 | 7 |
| `review_queue` | 1 | 1 |
| `load_runs` | 1 | 2 |
| `route_log` | 29 | 58 |

The second load report reads:

```text
New rows stored: accounts 0, billing_queries 0, query_reviews 0, review_queue 0
```

## Design decisions

The reasoning for precedence, the review queue and pause scope is in [docs/decisions.md](docs/decisions.md).

- **Python decides, MySQL enforces.** Python decides each row's route. MySQL constraints are the safety net that refuses bad rows even if Python has a bug.
- **One route per row.** A row leaves on exactly one route. The highest wins, and every failed rule is still logged.
- **A separate review queue.** `HUMAN_REVIEW` rows go to `review_queue`, not to the trusted tables, because they have not yet passed every agreed rule.
- **Pause only the affected file and its dependants.** A missing column in `billing_queries.csv` also pauses `query_reviews.csv`, while `accounts.csv` still loads. If Northgate needs an all-or-nothing daily snapshot, this choice has to change.

### Specification

| Document | Contents |
|---|---|
| [docs/rules.md](docs/rules.md) | Rules NW-001 to NW-006 |
| [docs/decisions.md](docs/decisions.md) | Precedence, review queue, pause scope |
| [docs/test_plan.md](docs/test_plan.md) | Expected route for every source row |
| [docs/questions.md](docs/questions.md) | Business questions and expected answers |

### Data flow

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

### Routes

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

### Rerunning

`row_hash` covers every source column except `extract_generated_at`. Rerunning the same files adds no trusted or queued rows; it adds one `load_runs` row and a new set of `route_log` rows.

## What this pipeline will never do

- **Repair data.** No date reformatting, trimming or guessing. Whitespace-only values count as blank.
- **Overwrite silently.** Only plain `INSERT` is used. A changed row is paused and the stored row stays.
- **Drop a row without a route.** Every row it can read is written to `route_log`. A file it cannot read is recorded as paused in `load_runs`.

## How to run

Needs Python and MySQL 8.0.16 or later (earlier versions ignore `CHECK` constraints). Run every command from the project root, in PowerShell.

```powershell
# Dependencies
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 1. MySQL settings (writes .env; the password is not displayed)
.\.venv\Scripts\python.exe setup_env.py

# 2. Create the database. WARNING: drops northgate_billing and its data.
#    You can also open and run the file in MySQL Workbench.
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p -e "source sql/schema.sql"

# 3. Check without a database
.\.venv\Scripts\python.exe load.py --dry-run

# 4. Load
.\.venv\Scripts\python.exe load.py

# 5. Tests
.\.venv\Scripts\python.exe -m pytest

# Business questions
& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p -t -e "source sql/questions.sql"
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

## Tech used

- Python 3.14
- MySQL 8.0
- PyMySQL
- python-dotenv
- pytest
- Built with Claude Code

## Honest limits and open questions for Northgate

### Open questions

From [docs/results.md](docs/results.md): these are gaps in the rules that need a Northgate decision.

- **Structural checks:** the build added eight `SYS-*` checks not covered by NW-001 to NW-006. Does Northgate confirm them?
- **Delivery shape:** `SYS-REF` rejects a query whose account is not in the same delivery. This is correct only if each export is a full snapshot. Is it, or are exports incremental?
- **Trusted is not true:** Q11 passes every rule but is typed `METER_READ` although it asks for a refund.

The `SYS-REF` behaviour and the other `SYS-*` checks are unchanged in this version, because changing them now would mean making the customer's decision for them.

### Limits

- The database backs up NW-001, NW-002 and NW-003 only. It checks that a date is valid, not how it was written in the file. NW-004, NW-005 and NW-006 are enforced only in Python.
- Stored `extract_generated_at` and `is_stale` describe the first load of a row. Later freshness appears only in `route_log`.
- A genuine change at source, such as `review_status` moving from `PENDING` to `APPROVED`, pauses that row and its reviews on every run. Northgate needs to decide how updates should be accepted.
- There is no process for resolving or removing review queue rows.
- Links are checked against the current delivery only.
- Timestamps carry no time zone and are compared as written.

## What I learned

- **Rows, events and unique cases are different numbers.** Joining queries to reviews returns one
  row per review, so Q12 appears twice. I count DISTINCT on the key of the thing I'm reporting.
  The same trap in Meridian's data turned 2,401 reviewed cases into 3,001 rows.
- **Check, don't repair.** A day-first date like 17-09-2026 is rejected with a reason, not guessed.
  Every row leaves on exactly one route, so nothing disappears silently.
- **Two layers of protection.** Python decides each row's route, and MySQL constraints refuse bad
  rows even if the Python has a bug. Integration tests proved the database refuses a dispute with
  no account.
- **Prove claims from the data.** I checked the boundary rows in the CSVs myself, and proved the
  rerun added nothing by counting the tables, not by trusting the load report. A client tool's
  row count (19,913) turned out to be an estimate, not the real 20,000.
- **Review what the AI changes.** Claude Code quietly edited my spec to match a design decision.
  I caught it with git diff, judged it justified, and committed it separately before the code.
- - **Contain risk first.** When I typed my password into a visible prompt by mistake, I cancelled
  before anything was written. On a customer system I would also rotate the credential straight
  away; here it is a local-only database, so I judged the risk low and recorded that decision.

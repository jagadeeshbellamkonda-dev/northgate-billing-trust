# Business questions for the operations manager

SQL: `sql/questions.sql`.

The expected answers assume a fresh database and one load of `data/raw` at `2026-11-27 06:00:00`. They combine the routes in `docs/test_plan.md` with `query_type` and `review_status` values from the CSV files, because the test plan does not list those.

## Applies to every question

- **Trusted** means a row passed the agreed rules, not that it is correct. Q11 is counted as `METER_READ` although its text asks for a refund.
- **Date scope** (BQ1, BQ2, BQ3, BQ5): `received_at` from `2026-11-24 00:00:00` to `2026-11-27 06:00:00`, both included.
- **Stale rows** stay in the answers and are shown, not hidden. `is_stale` records freshness when the row was first stored.
- **Trusted tables build up across runs.** If the load report says a question cannot be answered today, the query still returns older data. Do not present it as today's answer.

## BQ1. How many trusted queries are there of each type?

- **Grain:** unique queries.
- **Qualifies:** rows in `billing_queries`.
- **Gaps and stale rows:** rejected and queued queries are excluded (5 rejected, 1 awaiting review in this delivery). Stale queries are included and counted in `stale_queries`.
- **Date scope:** `received_at` in the window.
- **Cannot be answered when:** any query row, or the query file, is paused.

| query_type | unique_queries | stale_queries |
|---|---|---|
| DISPUTE | 1 | 0 |
| GENERAL | 2 | 1 |
| METER_READ | 2 | 0 |
| PAYMENT_PLAN | 1 | 0 |
| REFUND | 1 | 0 |

Total: 7.

## BQ2. How many trusted queries have had at least one review?

- **Grain:** unique queries, not review events.
- **Qualifies:** trusted queries joined to trusted reviews made up to the end of the window.
- **Gaps and stale rows:** REV-003 is excluded because its query Q06 is rejected. A query counts as stale here if it, or one of its reviews, is stale.
- **Date scope:** `received_at` in the window, and `reviewed_at` no later than its end.
- **Cannot be answered when:** any query or review row, or either file, is paused.

| reviewed_queries | reviewed_queries_with_stale_data |
|---|---|
| 6 | 0 |

The six are Q01, Q05, Q08, Q10, Q11 and Q12. `COUNT(*)` returns 7 because Q12 has two review events (REV-007 and REV-008).

## BQ3. What is waiting in the review queue, and why?

- **Grain:** queued records (queries, and reviews of queued queries).
- **Qualifies:** rows in `review_queue`.
- **Gaps and stale rows:** rejected rows are not in the queue; see BQ4. Stale queued rows are included with `is_stale = 1`. The pipeline never removes queue rows.
- **Date scope:** the query's `received_at` in the window.
- **Cannot be answered when:** any query or review row, or either file, is paused.

| record_type | record_id | primary_rule_id | is_stale |
|---|---|---|---|
| billing_queries | Q07 | NW-004 | 0 |

Q07 reports 4981 and the account shows 4821.

## BQ4. Which source rows did not reach the trusted tables?

- **Grain:** source rows.
- **Qualifies:** `route_log` rows of the latest run with route `REJECT`, `HUMAN_REVIEW` or `PAUSE_LOAD`.
- **Gaps and stale rows:** this question measures the gaps. `LOAD_WARNING` rows are stale but loaded, so they are not listed.
- **Date scope:** the latest run only, whatever the query dates.
- **Can always be answered** after a run has been recorded.

| file | route | primary_rule_id | source_rows |
|---|---|---|---|
| data/raw/accounts.csv | REJECT | NW-003 | 1 |
| data/raw/billing_queries.csv | HUMAN_REVIEW | NW-004 | 1 |
| data/raw/billing_queries.csv | REJECT | NW-001 | 3 |
| data/raw/billing_queries.csv | REJECT | NW-002 | 1 |
| data/raw/billing_queries.csv | REJECT | NW-003 | 1 |
| data/raw/query_reviews.csv | REJECT | NW-003 | 1 |

Total: 8.

## BQ5. Which trusted queries are still PENDING?

- **Grain:** unique queries.
- **Qualifies:** trusted queries with `review_status = 'PENDING'`, as stated in the source row.
- **Gaps and stale rows:** pending queries that were rejected or queued (including Q07) are not listed. A stale row's status may have changed since its extract.
- **Date scope:** `received_at` in the window.
- **Cannot be answered when:** any query row, or the query file, is paused.

| query_id | query_type | received_at | is_stale |
|---|---|---|---|
| Q08 | METER_READ | 2026-11-25 11:10:00 | 0 |
| Q09 | GENERAL | 2026-11-25 14:25:00 | 1 |

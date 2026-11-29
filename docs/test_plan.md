# Test plan: expected route for every source row

- Scheduled load time: `2026-11-27 06:00:00`
- `source_row` counts data rows from 1. The header is not counted.
- `(blank)` means the id field is empty in the source.
- A `rule_id` of `-` means no rule fails.
- `LOAD_WARNING` rows are loaded and flagged.
- There are two separate runs: the normal delivery (`data/raw/`) and the missing-column delivery (`data/raw_missing_column/`).

## Run 1: normal delivery

### accounts.csv

| file | source_row | id | expected_route | rule_id | note |
|---|---|---|---|---|---|
| data/raw/accounts.csv | 1 | ACC-1001 | TRUSTED | - | Clean |
| data/raw/accounts.csv | 2 | ACC-1002 | TRUSTED | - | Clean |
| data/raw/accounts.csv | 3 | ACC-1003 | TRUSTED | - | Clean. Its queries share a duplicated query_id, which does not fail the account |
| data/raw/accounts.csv | 4 | ACC-1004 | REJECT | NW-003 | last_bill_date 17-09-2026 is day-first. Do not repair it |
| data/raw/accounts.csv | 5 | ACC-1005 | TRUSTED | - | Clean. The reading mismatch is routed on the query, not the account |
| data/raw/accounts.csv | 6 | ACC-1006 | TRUSTED | - | Clean |
| data/raw/accounts.csv | 7 | ACC-1007 | TRUSTED | - | Clean |
| data/raw/accounts.csv | 8 | ACC-1008 | TRUSTED | - | CLOSED is a valid status. No query links to it |

### billing_queries.csv

| file | source_row | id | expected_route | rule_id | note |
|---|---|---|---|---|---|
| data/raw/billing_queries.csv | 1 | Q01 | TRUSTED | - | Clean |
| data/raw/billing_queries.csv | 2 | (blank) | REJECT | NW-001 | query_id is blank |
| data/raw/billing_queries.csv | 3 | Q03 | REJECT | NW-001 | First of two rows with Q03 (other is row 13). Both rejected |
| data/raw/billing_queries.csv | 4 | Q04 | REJECT | NW-002 | DISPUTE with no account_id |
| data/raw/billing_queries.csv | 5 | Q05 | TRUSTED | - | GENERAL with no account_id is a legitimate blank. review_status REJECTED is a business outcome, not a validation failure |
| data/raw/billing_queries.csv | 6 | Q06 | REJECT | NW-003 | Linked to ACC-1004, which fails NW-003 |
| data/raw/billing_queries.csv | 7 | Q07 | HUMAN_REVIEW | NW-004 | Reported 4981, account shows 4821 |
| data/raw/billing_queries.csv | 8 | Q08 | TRUSTED | - | Reported 9102 equals the account reading |
| data/raw/billing_queries.csv | 9 | Q09 | LOAD_WARNING | NW-006 | Extract is 25 hours before the scheduled load |
| data/raw/billing_queries.csv | 10 | Q10 | TRUSTED | - | Extract is exactly 24 hours before the scheduled load, which passes |
| data/raw/billing_queries.csv | 11 | Q11 | TRUSTED | - | Passes every rule. See "Trusted is not true" below |
| data/raw/billing_queries.csv | 12 | Q12 | TRUSTED | - | Clean. Has two review events, so a join to reviews must not duplicate or double-count the query |
| data/raw/billing_queries.csv | 13 | Q03 | REJECT | NW-001 | Second of two rows with Q03 (other is row 3). Both rejected |

### query_reviews.csv

| file | source_row | id | expected_route | rule_id | note |
|---|---|---|---|---|---|
| data/raw/query_reviews.csv | 1 | REV-001 | TRUSTED | - | Review of Q01 |
| data/raw/query_reviews.csv | 2 | REV-002 | TRUSTED | - | Review of Q05. decision REJECTED is a business outcome, not a validation failure |
| data/raw/query_reviews.csv | 3 | REV-003 | REJECT | NW-003 | Review of rejected query Q06. Held with its query |
| data/raw/query_reviews.csv | 4 | REV-004 | TRUSTED | - | Review of Q08 |
| data/raw/query_reviews.csv | 5 | REV-005 | TRUSTED | - | Review of Q10 |
| data/raw/query_reviews.csv | 6 | REV-006 | TRUSTED | - | Review of Q11 |
| data/raw/query_reviews.csv | 7 | REV-007 | TRUSTED | - | First of two review events for Q12 |
| data/raw/query_reviews.csv | 8 | REV-008 | TRUSTED | - | Second of two review events for Q12 |

## Run 2: missing-column delivery

`review_status` is absent from `billing_queries.csv`, so NW-005 pauses that file and `query_reviews.csv`, which depends on it. No row-level rule applies to a paused file. `accounts.csv` does not depend on either, so it loads with its normal routes. `accounts.csv` and `query_reviews.csv` in this folder are identical copies of the ones in `data/raw/`.

### accounts.csv

| file | source_row | id | expected_route | rule_id | note |
|---|---|---|---|---|---|
| data/raw_missing_column/accounts.csv | 1 | ACC-1001 | TRUSTED | - | Loads |
| data/raw_missing_column/accounts.csv | 2 | ACC-1002 | TRUSTED | - | Loads |
| data/raw_missing_column/accounts.csv | 3 | ACC-1003 | TRUSTED | - | Loads |
| data/raw_missing_column/accounts.csv | 4 | ACC-1004 | REJECT | NW-003 | last_bill_date 17-09-2026 is day-first |
| data/raw_missing_column/accounts.csv | 5 | ACC-1005 | TRUSTED | - | Loads |
| data/raw_missing_column/accounts.csv | 6 | ACC-1006 | TRUSTED | - | Loads |
| data/raw_missing_column/accounts.csv | 7 | ACC-1007 | TRUSTED | - | Loads |
| data/raw_missing_column/accounts.csv | 8 | ACC-1008 | TRUSTED | - | Loads |

### billing_queries.csv

| file | source_row | id | expected_route | rule_id | note |
|---|---|---|---|---|---|
| data/raw_missing_column/billing_queries.csv | 1 | Q01 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 2 | (blank) | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 3 | Q03 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 4 | Q04 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 5 | Q05 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 6 | Q06 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 7 | Q07 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 8 | Q08 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 9 | Q09 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 10 | Q10 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 11 | Q11 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 12 | Q12 | PAUSE_LOAD | NW-005 | review_status column missing |
| data/raw_missing_column/billing_queries.csv | 13 | Q03 | PAUSE_LOAD | NW-005 | review_status column missing |

### query_reviews.csv

| file | source_row | id | expected_route | rule_id | note |
|---|---|---|---|---|---|
| data/raw_missing_column/query_reviews.csv | 1 | REV-001 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |
| data/raw_missing_column/query_reviews.csv | 2 | REV-002 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |
| data/raw_missing_column/query_reviews.csv | 3 | REV-003 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |
| data/raw_missing_column/query_reviews.csv | 4 | REV-004 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |
| data/raw_missing_column/query_reviews.csv | 5 | REV-005 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |
| data/raw_missing_column/query_reviews.csv | 6 | REV-006 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |
| data/raw_missing_column/query_reviews.csv | 7 | REV-007 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |
| data/raw_missing_column/query_reviews.csv | 8 | REV-008 | PAUSE_LOAD | NW-005 | Depends on paused billing_queries.csv |

## Trusted is not true - questions for Northgate

Passing every rule shows that a row is well formed, not that it is correct.

**Q11** (`data/raw/billing_queries.csv`, row 11) is typed `METER_READ`, but the text is clearly a refund request. It has no meter reading, it passes all six rules, and its review (REV-006) is `APPROVED`.

- Who assigns `query_type`, and can it be wrong at source?
- Should Q11 be a `REFUND`? If so, who is allowed to correct it?
- Should a `METER_READ` query without a reading be accepted?
- What did the reviewer approve in REV-006: the meter read or the refund?

# Northgate Water: billing query validation rules

Northgate Water is a fictional UK utility used for teaching.

- Scheduled load time: `2026-11-27 06:00:00`
- Failure routes: `REJECT`, `HUMAN_REVIEW`, `PAUSE_LOAD`, `LOAD_WARNING`

## 1. NW-001

- **rule_id:** NW-001
- **applies_to_file:** `billing_queries.csv`
- **field:** `query_id`
- **rule_type:** REQUIRED+UNIQUE
- **condition:** `query_id` is not blank and appears exactly once in the file. When a `query_id` is duplicated, every row that carries it fails.
- **failure_route:** REJECT
- **reason:** A query without a unique identifier cannot be traced or linked to its reviews. There is no safe way to choose which duplicate row is correct.

## 2. NW-002

- **rule_id:** NW-002
- **applies_to_file:** `billing_queries.csv`
- **field:** `account_id`
- **rule_type:** CONDITIONAL_REQUIRED
- **condition:** `account_id` is not blank when `query_type` is `DISPUTE` or `REFUND`. It may be blank for other query types.
- **failure_route:** REJECT
- **reason:** A dispute or refund concerns money on a specific account and cannot be actioned without one.

## 3. NW-003

- **rule_id:** NW-003
- **applies_to_file:** `accounts.csv`
- **field:** `last_bill_date`
- **rule_type:** DATE_FORMAT
- **condition:** `last_bill_date` is a date written as `YYYY-MM-DD`. A failed account also blocks every query linked to it and every review of those queries. The date is never repaired.
- **failure_route:** REJECT
- **reason:** Reformatting a date means guessing what the source system meant. The source must correct it, and nothing that depends on the account can be trusted until then.

## 4. NW-004

- **rule_id:** NW-004
- **applies_to_file:** `billing_queries.csv`
- **field:** `reported_meter_reading`
- **rule_type:** CROSS_FILE_MATCH
- **condition:** `reported_meter_reading` equals `accounts.last_meter_reading` for the linked `account_id` when both values are present. The rule is not applied when either value is absent.
- **failure_route:** HUMAN_REVIEW
- **reason:** A difference may be a genuine new reading, a typing error or a billing fault. A person has to decide which.

## 5. NW-005

- **rule_id:** NW-005
- **applies_to_file:** `accounts.csv`, `billing_queries.csv`, `query_reviews.csv`
- **field:** all required columns
- **rule_type:** SCHEMA
- **condition:** Every required file exists and contains every required column listed under "Required files and columns" below.
- **failure_route:** PAUSE_LOAD
- **reason:** A missing file or column means that export is broken, so no row from the affected file, or from any file that depends on it, should be loaded. `billing_queries.csv` depends on `accounts.csv`, and `query_reviews.csv` depends on `billing_queries.csv`.

## 6. NW-006

- **rule_id:** NW-006
- **applies_to_file:** `accounts.csv`, `billing_queries.csv`, `query_reviews.csv`
- **field:** `extract_generated_at`
- **rule_type:** FRESHNESS
- **condition:** The scheduled load time minus `extract_generated_at` is 24 hours or less. Exactly 24 hours passes.
- **failure_route:** LOAD_WARNING
- **reason:** Older data is still usable, but the people relying on it need to know it may be out of date.

## Required files and columns

| file | required columns, in order |
|---|---|
| `accounts.csv` | `account_id`, `customer_segment`, `tariff`, `last_bill_date`, `last_meter_reading`, `account_status`, `extract_generated_at` |
| `billing_queries.csv` | `query_id`, `account_id`, `received_at`, `query_type`, `reported_meter_reading`, `query_text`, `review_status`, `extract_generated_at` |
| `query_reviews.csv` | `review_id`, `query_id`, `triggered_rule_id`, `reviewer_role`, `decision`, `reviewed_at`, `extract_generated_at` |

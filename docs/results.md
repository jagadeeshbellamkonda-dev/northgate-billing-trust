# Evaluation results

Run date: 29 Nov 2026. MySQL 8.0.44 on Windows 11. Load time 2026-11-27 06:00:00.

## Results at a glance
| Check | Expected | Actual | Result |
|---|---|---|---|
| Every source row matches docs/test_plan.md (2 runs, 61 rows) | all match | 61/61 | ✅ |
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

## Evidence of verification (not just trusting the tool)
- Boundary rows (Q07–Q10) checked directly in the CSVs before the first commit.
- Idempotency proven by counting the tables in MySQL after run 2, not only from the load report.
- Integration tests run against a separate database (northgate_billing_test); production counts unchanged afterwards.

## Findings, grouped by root cause
### 1. Gaps in the customer's rules (need Northgate to decide)
- The build added 8 system integrity checks (SYS-*) not covered by NW-001..006. Documented in README; Northgate should confirm them.
- SYS-REF rejects a query whose account is not in the same delivery. Correct only if each export is a full snapshot. Open question.
- Q11 passes every rule but is typed METER_READ for a refund request: "trusted" is not "true".

### 2. Process: assistant behaviour
- Claude Code edited the spec (rules.md, test_plan.md) to match decisions.md without announcing it. Reviewed with git diff, accepted, and committed separately before the code.

### 3. Operational: credentials
- A typo in .env caused "Access denied". The pipeline failed safely. Lesson: verify credentials once with a known client before the first load.

### 4. Profiling (from the Meridian warm-up)
- A database client's table row count (19,913 for orders) is an InnoDB estimate, not a count (true: 20,000). Never report metadata estimates as facts.

## Not changed in this version
- SYS-REF behaviour and the SYS-* rules wait for Northgate's answers. Changing them now would mean making the customer's decision for them.
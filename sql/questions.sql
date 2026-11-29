-- Five questions for the operations manager. Definitions: docs/questions.md.
-- Expected answers assume a fresh database and one load of data/raw.

USE northgate_billing;

SET @date_from = '2026-11-24 00:00:00';
SET @date_to   = '2026-11-27 06:00:00';

-- BQ1. How many trusted queries are there of each type?
-- Grain: unique queries (billing_queries has one row per query).
SELECT query_type,
       COUNT(*)      AS unique_queries,
       SUM(is_stale) AS stale_queries
FROM billing_queries
WHERE received_at BETWEEN @date_from AND @date_to
GROUP BY query_type
ORDER BY query_type;

-- BQ2. How many trusted queries have had at least one review?
-- Grain: unique queries.
--
-- WRONG, do not use:
--   SELECT COUNT(*) AS reviewed_queries
--   FROM billing_queries q
--   JOIN query_reviews r ON r.query_id = q.query_id
--   WHERE q.received_at BETWEEN @date_from AND @date_to
--     AND r.reviewed_at <= @date_to
-- Why it is wrong: the join returns one row per review event, not per query.
-- Q12 has two review events, so it is counted twice and the result is 7, not 6.
SELECT COUNT(DISTINCT q.query_id) AS reviewed_queries,
       COUNT(DISTINCT CASE WHEN q.is_stale = 1 OR r.is_stale = 1
                           THEN q.query_id END) AS reviewed_queries_with_stale_data
FROM billing_queries q
JOIN query_reviews r ON r.query_id = q.query_id
WHERE q.received_at BETWEEN @date_from AND @date_to
  AND r.reviewed_at <= @date_to;

-- BQ3. What is waiting in the review queue, and why?
-- Grain: queued records. A queued review is dated by its query's received_at.
SELECT item.record_type,
       item.record_id,
       item.primary_rule_id,
       item.source_value,
       item.reason,
       item.is_stale
FROM review_queue AS item
JOIN review_queue AS query_item
  ON query_item.record_type = 'billing_queries'
 AND query_item.record_id =
     CASE item.record_type
         WHEN 'billing_queries' THEN item.record_id
         ELSE CONVERT(item.row_payload->>'$.query_id' USING utf8mb4) COLLATE utf8mb4_0900_bin
     END
WHERE CAST(query_item.row_payload->>'$.received_at' AS DATETIME)
      BETWEEN @date_from AND @date_to
ORDER BY item.record_type, item.record_id;

-- BQ4. Which source rows did not reach the trusted tables in the latest run?
-- Grain: source rows. LOAD_WARNING rows do reach the trusted tables.
SELECT file,
       route,
       primary_rule_id,
       COUNT(*) AS source_rows
FROM route_log
WHERE run_id = (SELECT MAX(run_id) FROM load_runs)
  AND route NOT IN ('TRUSTED', 'LOAD_WARNING')
GROUP BY file, route, primary_rule_id
ORDER BY file, route, primary_rule_id;

-- BQ5. Which trusted queries are still PENDING?
-- Grain: unique queries.
SELECT query_id,
       query_type,
       received_at,
       is_stale
FROM billing_queries
WHERE review_status = 'PENDING'
  AND received_at BETWEEN @date_from AND @date_to
ORDER BY received_at, query_id;

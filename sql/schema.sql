-- Northgate Water billing trust pipeline.
-- WARNING: this drops and recreates the database. All loaded data is lost.
-- Constraints are a safety net: they refuse bad rows even if Python has a bug.
-- They back up NW-001, NW-002 and NW-003. NW-004, NW-005 and NW-006 live in validate.py.
-- Foreign keys state ON UPDATE RESTRICT ON DELETE RESTRICT so that CHECK
-- constraints may reference foreign key columns.

DROP DATABASE IF EXISTS northgate_billing;

CREATE DATABASE northgate_billing
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_0900_bin;

USE northgate_billing;

-- One row per load run.
CREATE TABLE load_runs (
    run_id                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    started_at              DATETIME(6)     NOT NULL,
    source_dir              VARCHAR(500)    NOT NULL,
    load_time               DATETIME        NOT NULL,
    accounts_sha256         CHAR(64)        NULL,
    billing_queries_sha256  CHAR(64)        NULL,
    query_reviews_sha256    CHAR(64)        NULL,
    decision                VARCHAR(30)     NOT NULL,
    counts                  JSON            NOT NULL,
    PRIMARY KEY (run_id),
    CONSTRAINT chk_runs_decision CHECK (decision IN
        ('LOADED', 'LOADED_WITH_EXCEPTIONS', 'PARTIALLY_PAUSED', 'PAUSED'))
) ENGINE = InnoDB;

-- Trusted grain: one row per account.
CREATE TABLE accounts (
    account_id            VARCHAR(20)     NOT NULL,
    customer_segment      VARCHAR(10)     NOT NULL,
    tariff                VARCHAR(50)     NOT NULL,
    last_bill_date        DATE            NOT NULL,
    last_meter_reading    INT UNSIGNED    NOT NULL,
    account_status        VARCHAR(10)     NOT NULL,
    extract_generated_at  DATETIME        NOT NULL,
    is_stale              BOOLEAN         NOT NULL,
    row_hash              CHAR(64)        NOT NULL,
    run_id                BIGINT UNSIGNED NOT NULL,
    PRIMARY KEY (account_id),
    CONSTRAINT fk_accounts_run FOREIGN KEY (run_id) REFERENCES load_runs (run_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_accounts_id CHECK (TRIM(account_id) <> ''),
    CONSTRAINT chk_accounts_segment CHECK (customer_segment IN ('DOMESTIC', 'BUSINESS')),
    CONSTRAINT chk_accounts_tariff CHECK (TRIM(tariff) <> ''),
    CONSTRAINT chk_accounts_status CHECK (account_status IN ('ACTIVE', 'CLOSED')),
    CONSTRAINT chk_accounts_stale CHECK (is_stale IN (0, 1))
) ENGINE = InnoDB;

-- Trusted grain: one row per billing query.
CREATE TABLE billing_queries (
    query_id                VARCHAR(20)     NOT NULL,
    account_id              VARCHAR(20)     NULL,
    received_at             DATETIME        NOT NULL,
    query_type              VARCHAR(20)     NOT NULL,
    reported_meter_reading  INT UNSIGNED    NULL,
    query_text              VARCHAR(2000)   NOT NULL,
    review_status           VARCHAR(10)     NOT NULL,
    extract_generated_at    DATETIME        NOT NULL,
    is_stale                BOOLEAN         NOT NULL,
    row_hash                CHAR(64)        NOT NULL,
    run_id                  BIGINT UNSIGNED NOT NULL,
    PRIMARY KEY (query_id),
    CONSTRAINT fk_queries_account FOREIGN KEY (account_id) REFERENCES accounts (account_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_queries_run FOREIGN KEY (run_id) REFERENCES load_runs (run_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_queries_id CHECK (TRIM(query_id) <> ''),
    CONSTRAINT chk_queries_type CHECK (query_type IN
        ('DISPUTE', 'REFUND', 'PAYMENT_PLAN', 'METER_READ', 'GENERAL')),
    CONSTRAINT chk_queries_nw002 CHECK
        (query_type NOT IN ('DISPUTE', 'REFUND') OR account_id IS NOT NULL),
    CONSTRAINT chk_queries_text CHECK (TRIM(query_text) <> ''),
    CONSTRAINT chk_queries_status CHECK (review_status IN ('PENDING', 'APPROVED', 'REJECTED')),
    CONSTRAINT chk_queries_stale CHECK (is_stale IN (0, 1))
) ENGINE = InnoDB;

-- Trusted grain: one row per review event. A query may have several.
CREATE TABLE query_reviews (
    review_id             VARCHAR(20)     NOT NULL,
    query_id              VARCHAR(20)     NOT NULL,
    triggered_rule_id     VARCHAR(10)     NULL,
    reviewer_role         VARCHAR(40)     NOT NULL,
    decision              VARCHAR(12)     NOT NULL,
    reviewed_at           DATETIME        NOT NULL,
    extract_generated_at  DATETIME        NOT NULL,
    is_stale              BOOLEAN         NOT NULL,
    row_hash              CHAR(64)        NOT NULL,
    run_id                BIGINT UNSIGNED NOT NULL,
    PRIMARY KEY (review_id),
    CONSTRAINT fk_reviews_query FOREIGN KEY (query_id) REFERENCES billing_queries (query_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT fk_reviews_run FOREIGN KEY (run_id) REFERENCES load_runs (run_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_reviews_id CHECK (TRIM(review_id) <> ''),
    CONSTRAINT chk_reviews_rule CHECK (triggered_rule_id IS NULL OR triggered_rule_id IN
        ('NW-001', 'NW-002', 'NW-003', 'NW-004', 'NW-005', 'NW-006')),
    CONSTRAINT chk_reviews_role CHECK (TRIM(reviewer_role) <> ''),
    CONSTRAINT chk_reviews_decision CHECK (decision IN
        ('APPROVED', 'REJECTED', 'NEEDS_INFO', 'ESCALATED')),
    CONSTRAINT chk_reviews_stale CHECK (is_stale IN (0, 1))
) ENGINE = InnoDB;

-- HUMAN_REVIEW rows. Not trusted, so no foreign key to the trusted tables.
CREATE TABLE review_queue (
    queue_id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    run_id               BIGINT UNSIGNED NOT NULL,
    file                 VARCHAR(255)    NOT NULL,
    source_row           INT UNSIGNED    NOT NULL,
    record_type          VARCHAR(20)     NOT NULL,
    record_id            VARCHAR(20)     NOT NULL,
    primary_rule_id      VARCHAR(20)     NOT NULL,
    all_failed_rule_ids  VARCHAR(255)    NOT NULL,
    source_value         TEXT            NULL,
    reason               TEXT            NOT NULL,
    row_payload          JSON            NOT NULL,
    row_hash             CHAR(64)        NOT NULL,
    is_stale             BOOLEAN         NOT NULL,
    PRIMARY KEY (queue_id),
    UNIQUE KEY uq_queue_record (record_type, record_id),
    CONSTRAINT fk_queue_run FOREIGN KEY (run_id) REFERENCES load_runs (run_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_queue_type CHECK (record_type IN ('billing_queries', 'query_reviews')),
    CONSTRAINT chk_queue_id CHECK (TRIM(record_id) <> ''),
    CONSTRAINT chk_queue_stale CHECK (is_stale IN (0, 1))
) ENGINE = InnoDB;

-- One row per source row per run, whatever its route.
CREATE TABLE route_log (
    run_id               BIGINT UNSIGNED NOT NULL,
    file                 VARCHAR(255)    NOT NULL,
    source_row           INT UNSIGNED    NOT NULL,
    record_id            TEXT            NULL,
    route                VARCHAR(20)     NOT NULL,
    primary_rule_id      VARCHAR(20)     NULL,
    all_failed_rule_ids  VARCHAR(255)    NOT NULL,
    source_value         TEXT            NULL,
    reason               TEXT            NOT NULL,
    PRIMARY KEY (run_id, file, source_row),
    CONSTRAINT fk_log_run FOREIGN KEY (run_id) REFERENCES load_runs (run_id)
        ON UPDATE RESTRICT ON DELETE RESTRICT,
    CONSTRAINT chk_log_route CHECK (route IN
        ('TRUSTED', 'LOAD_WARNING', 'HUMAN_REVIEW', 'REJECT', 'PAUSE_LOAD')),
    CONSTRAINT chk_log_rule CHECK ((route = 'TRUSTED') = (primary_rule_id IS NULL))
) ENGINE = InnoDB;

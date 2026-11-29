"""Integration tests against MySQL. They use only northgate_billing_test."""

from datetime import datetime

import pymysql
import pytest

import load
from conftest import ROOT, sql_statements
from validate import DEFAULT_LOAD_TIME

pytestmark = pytest.mark.integration

TABLES = ("load_runs", "accounts", "billing_queries", "query_reviews",
          "review_queue", "route_log")
CHECK_VIOLATED = 3819


def run(connection, folder="data/raw"):
    return load.run_load(connection, load.read_source(folder), folder, DEFAULT_LOAD_TIME)


def fetch(connection, statement, parameters=None):
    with connection.cursor() as cursor:
        cursor.execute(statement, parameters)
        rows = cursor.fetchall()
    connection.commit()                   # end the read snapshot
    return rows


def table_counts(connection):
    return {t: fetch(connection, f"SELECT COUNT(*) FROM {t}")[0][0] for t in TABLES}


def test_load_twice_adds_no_trusted_rows(connection):
    first = run(connection)
    assert first.new_rows == {"accounts": 7, "billing_queries": 7,
                              "query_reviews": 7, "review_queue": 1}
    assert first.decision == "LOADED_WITH_EXCEPTIONS"
    after_first = table_counts(connection)

    second = run(connection)
    assert set(second.new_rows.values()) == {0}
    assert table_counts(connection) == {**after_first, "load_runs": 2, "route_log": 58}
    assert fetch(connection, "SELECT query_id FROM billing_queries WHERE is_stale = 1") == (
        ("Q09",),)


def test_changed_row_hash_pauses_and_does_not_overwrite(connection, delivery_copy):
    run(connection, delivery_copy)
    select = "SELECT query_text, row_hash FROM billing_queries WHERE query_id = 'Q01'"
    before = fetch(connection, select)

    path = delivery_copy / "billing_queries.csv"
    text = path.read_text(encoding="utf-8")
    assert "looks higher than usual" in text
    path.write_text(text.replace("looks higher than usual", "looks wrong"), encoding="utf-8")
    outcome = run(connection, delivery_copy)

    assert outcome.decision == "PARTIALLY_PAUSED"
    assert set(outcome.new_rows.values()) == {0}
    assert fetch(connection, select) == before
    assert fetch(
        connection,
        "SELECT record_id, route, primary_rule_id FROM route_log"
        " WHERE run_id = %s AND record_id IN ('Q01', 'REV-001') ORDER BY record_id",
        (outcome.run_id,),
    ) == (("Q01", "PAUSE_LOAD", "SYS-CONFLICT"), ("REV-001", "PAUSE_LOAD", "SYS-CONFLICT"))


def test_missing_column_loads_accounts_only(connection):
    outcome = run(connection, "data/raw_missing_column")
    assert outcome.decision == "PARTIALLY_PAUSED"
    assert outcome.new_rows == {"accounts": 7, "billing_queries": 0,
                                "query_reviews": 0, "review_queue": 0}
    assert table_counts(connection)["route_log"] == 29


def test_failure_part_way_writes_nothing(connection, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("simulated failure after the trusted inserts")

    monkeypatch.setattr(load, "insert_route_log", fail)
    with pytest.raises(RuntimeError):
        run(connection)
    assert set(table_counts(connection).values()) == {0}


def insert_query(connection, query_type):
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO load_runs (started_at, source_dir, load_time, decision, counts)"
            " VALUES (%s, 'test', %s, 'LOADED', '{}')",
            (datetime.now(), DEFAULT_LOAD_TIME))
        cursor.execute(
            "INSERT INTO billing_queries (query_id, account_id, received_at, query_type,"
            " query_text, review_status, extract_generated_at, is_stale, row_hash, run_id)"
            " VALUES ('QX', NULL, %s, %s, 'text', 'PENDING', %s, 0, %s, %s)",
            (DEFAULT_LOAD_TIME, query_type, DEFAULT_LOAD_TIME, "0" * 64, cursor.lastrowid))


@pytest.mark.parametrize("query_type", ["DISPUTE", "REFUND"])
def test_database_refuses_money_query_without_account(connection, query_type):
    with pytest.raises(pymysql.MySQLError) as refused:
        insert_query(connection, query_type)
    connection.rollback()
    assert refused.value.args[0] == CHECK_VIOLATED
    assert "chk_queries_nw002" in refused.value.args[1]


def test_database_accepts_general_query_without_account(connection):
    insert_query(connection, "GENERAL")   # control: only the NW-002 CHECK differs
    connection.rollback()


def test_business_questions_return_the_documented_answers(connection):
    run(connection)
    answers = []
    for statement in sql_statements(ROOT / "sql" / "questions.sql"):
        rows = fetch(connection, statement)
        if statement.upper().startswith("SELECT"):
            answers.append(rows)
    bq1, bq2, bq3, bq4, bq5 = answers

    assert [(t, n, int(s)) for t, n, s in bq1] == [
        ("DISPUTE", 1, 0), ("GENERAL", 2, 1), ("METER_READ", 2, 0),
        ("PAYMENT_PLAN", 1, 0), ("REFUND", 1, 0)]
    assert bq2 == ((6, 0),)
    assert [(r[0], r[1], r[2], r[5]) for r in bq3] == [
        ("billing_queries", "Q07", "NW-004", 0)]
    assert [(f.rsplit("/", 1)[1], route, rule, n) for f, route, rule, n in bq4] == [
        ("accounts.csv", "REJECT", "NW-003", 1),
        ("billing_queries.csv", "HUMAN_REVIEW", "NW-004", 1),
        ("billing_queries.csv", "REJECT", "NW-001", 3),
        ("billing_queries.csv", "REJECT", "NW-002", 1),
        ("billing_queries.csv", "REJECT", "NW-003", 1),
        ("query_reviews.csv", "REJECT", "NW-003", 1)]
    assert [(r[0], r[3]) for r in bq5] == [("Q08", 0), ("Q09", 1)]

"""Unit tests for validate.py. No database."""

from datetime import datetime, timedelta

import pytest

from conftest import ROOT
from load import question_status, read_source
from validate import (
    COLUMNS, DEFAULT_LOAD_TIME, SourceFile, load_decision, row_hash, validate,
)

FRESH = "2026-11-27 05:00:00"
STALE = "2026-11-26 05:00:00"


def plan_rows():
    """The table rows of docs/test_plan.md."""
    rows = []
    for line in (ROOT / "docs" / "test_plan.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 6 and cells[0].startswith("data/"):
            path, number, record_id, route, rule_id, _ = cells
            rows.append((path, int(number),
                         "" if record_id == "(blank)" else record_id,
                         route, None if rule_id == "-" else rule_id))
    return rows


def run_folder(folder, **kwargs):
    return validate(read_source(folder), **kwargs)


def by_id(validation):
    """Results keyed by record id (use only where ids are unique)."""
    return {r.record_id: r for r in validation.results}


# --- builders for small made-up deliveries -----------------------------------

def account(account_id="A1", **changes):
    return {"account_id": account_id, "customer_segment": "DOMESTIC", "tariff": "METERED",
            "last_bill_date": "2026-10-01", "last_meter_reading": "100",
            "account_status": "ACTIVE", "extract_generated_at": FRESH, **changes}


def query(query_id="Q1", **changes):
    return {"query_id": query_id, "account_id": "A1", "received_at": "2026-11-25 09:00:00",
            "query_type": "GENERAL", "reported_meter_reading": "", "query_text": "Hello",
            "review_status": "PENDING", "extract_generated_at": FRESH, **changes}


def review(review_id="R1", **changes):
    return {"review_id": review_id, "query_id": "Q1", "triggered_rule_id": "",
            "reviewer_role": "BILLING_ADVISOR", "decision": "APPROVED",
            "reviewed_at": "2026-11-26 09:00:00", "extract_generated_at": FRESH, **changes}


def delivery(accounts=None, queries=None, reviews=None):
    rows = {
        "accounts": [account()] if accounts is None else accounts,
        "billing_queries": [query()] if queries is None else queries,
        "query_reviews": [review()] if reviews is None else reviews,
    }
    return {
        name: SourceFile(path=f"{name}.csv", header=list(COLUMNS[name]),
                         rows=[[row[c] for c in COLUMNS[name]] for row in items])
        for name, items in rows.items()
    }


# --- docs/test_plan.md -------------------------------------------------------

@pytest.fixture(scope="module")
def planned_results():
    results = {}
    for folder in ("raw", "raw_missing_column"):
        files = read_source(ROOT / "data" / folder)
        for result in validate(files).results:
            shown = f"data/{folder}/{result.file_name}.csv"
            results[(shown, result.source_row)] = result
    return results


@pytest.mark.parametrize(
    "path, number, record_id, route, rule_id", plan_rows(),
    ids=[f"{r[0]}:{r[1]}" for r in plan_rows()])
def test_row_matches_test_plan(planned_results, path, number, record_id, route, rule_id):
    result = planned_results[(path, number)]
    assert (result.record_id, result.route, result.primary_rule_id) == (record_id, route, rule_id)


def test_every_source_row_has_exactly_one_route_and_a_plan_entry(planned_results):
    keys = [(path, number) for path, number, *_ in plan_rows()]
    assert len(keys) == len(set(keys)) == 58
    assert set(keys) == set(planned_results)


def test_file_paths_are_reported_relative_to_the_source_folder():
    paths = {r.file_path for r in run_folder("data/raw").results}
    assert paths == {f"data/raw/{name}.csv" for name in COLUMNS}


def test_source_value_and_reason_are_recorded():
    rejected = by_id(run_folder("data/raw"))["ACC-1004"]
    assert rejected.source_value == "last_bill_date=17-09-2026"
    assert "not repaired" in rejected.reason
    assert rejected.values is None


# --- precedence --------------------------------------------------------------

def test_duplicate_and_stale_is_reject_and_staleness_is_logged():
    files = delivery(queries=[query(extract_generated_at=STALE),
                              query(extract_generated_at=STALE)], reviews=[])
    queries = [r for r in validate(files).results if r.file_name == "billing_queries"]
    for result in queries:
        assert (result.route, result.primary_rule_id) == ("REJECT", "NW-001")
        assert result.all_failed_rule_ids == ("NW-001", "NW-006")


def test_mismatch_and_stale_is_human_review_and_staleness_is_logged():
    files = delivery(queries=[query(reported_meter_reading="101",
                                    extract_generated_at=STALE)], reviews=[])
    result = by_id(validate(files))["Q1"]
    assert (result.route, result.primary_rule_id) == ("HUMAN_REVIEW", "NW-004")
    assert result.all_failed_rule_ids == ("NW-004", "NW-006")
    assert result.is_stale


def test_reject_beats_human_review():
    files = delivery(accounts=[account(last_bill_date="01-10-2026")],
                     queries=[query(reported_meter_reading="101")], reviews=[])
    result = by_id(validate(files))["Q1"]
    assert (result.route, result.primary_rule_id) == ("REJECT", "NW-003")
    assert result.all_failed_rule_ids == ("NW-003", "NW-004")


def test_rejected_account_blocks_its_query_and_that_query_blocks_its_review():
    results = by_id(validate(delivery(accounts=[account(last_bill_date="")])))
    for record_id in ("A1", "Q1", "R1"):
        assert (results[record_id].route, results[record_id].primary_rule_id) == (
            "REJECT", "NW-003")


def test_review_of_a_queued_query_is_queued_with_the_same_rule():
    results = by_id(validate(delivery(queries=[query(reported_meter_reading="101")])))
    assert (results["R1"].route, results["R1"].primary_rule_id) == ("HUMAN_REVIEW", "NW-004")


def test_stale_parent_does_not_make_children_stale():
    results = by_id(validate(delivery(accounts=[account(extract_generated_at=STALE)])))
    assert results["A1"].route == "LOAD_WARNING"
    assert results["Q1"].route == results["R1"].route == "TRUSTED"


# --- NW-004 and NW-002 -------------------------------------------------------

@pytest.mark.parametrize("reported", ["", "100"])
def test_nw004_passes_when_reading_is_absent_or_equal(reported):
    files = delivery(queries=[query(reported_meter_reading=reported)])
    assert by_id(validate(files))["Q1"].route == "TRUSTED"


@pytest.mark.parametrize("query_type", ["DISPUTE", "REFUND"])
def test_nw002_rejects_money_queries_without_an_account(query_type):
    files = delivery(queries=[query(account_id="  ", query_type=query_type)])
    result = by_id(validate(files))["Q1"]
    assert (result.route, result.primary_rule_id) == ("REJECT", "NW-002")


# --- NW-006 ------------------------------------------------------------------

@pytest.mark.parametrize("age, expected", [
    (timedelta(hours=24), "TRUSTED"),
    (timedelta(hours=24, seconds=1), "LOAD_WARNING"),
    (timedelta(hours=25), "LOAD_WARNING"),
    (timedelta(hours=-1), "TRUSTED"),
])
def test_freshness_boundary(age, expected):
    stamp = (DEFAULT_LOAD_TIME - age).strftime("%Y-%m-%d %H:%M:%S")
    files = delivery(queries=[query(extract_generated_at=stamp)])
    assert by_id(validate(files))["Q1"].route == expected


def test_default_load_time():
    assert DEFAULT_LOAD_TIME == datetime(2026, 11, 27, 6, 0, 0)


def test_load_time_is_a_parameter():
    later = DEFAULT_LOAD_TIME + timedelta(days=2)
    assert by_id(validate(delivery(), load_time=later))["Q1"].route == "LOAD_WARNING"


# --- PAUSE_LOAD scope --------------------------------------------------------

def test_missing_column_pauses_queries_and_reviews_but_accounts_load():
    validation = run_folder("data/raw_missing_column")
    assert set(validation.paused_files) == {"billing_queries", "query_reviews"}
    for result in validation.results:
        if result.file_name == "accounts":
            assert result.route in ("TRUSTED", "REJECT")
        else:
            assert result.route == "PAUSE_LOAD"
            assert result.all_failed_rule_ids == ("NW-005",)
    assert load_decision(validation) == "PARTIALLY_PAUSED"


def test_missing_accounts_file_pauses_everything():
    files = delivery()
    files["accounts"] = SourceFile(path="accounts.csv")
    validation = validate(files)
    assert set(validation.paused_files) == set(COLUMNS)
    assert {r.route for r in validation.results} == {"PAUSE_LOAD"}
    assert load_decision(validation) == "PAUSED"


def test_missing_reviews_file_pauses_only_reviews():
    files = delivery()
    del files["query_reviews"]
    validation = validate(files)
    assert set(validation.paused_files) == {"query_reviews"}
    assert {r.route for r in validation.results} == {"TRUSTED"}


def test_duplicate_header_pauses_the_file():
    files = delivery()
    source = files["query_reviews"]
    files["query_reviews"] = SourceFile(
        path=source.path, header=source.header + ["decision"],
        rows=[row + ["APPROVED"] for row in source.rows])
    assert validate(files).paused_files["query_reviews"][0] == "SYS-FILE"


def test_unreadable_file_is_paused(tmp_path):
    (tmp_path / "accounts.csv").write_bytes(b"\xff\xfe\x00bad")
    validation = validate(read_source(tmp_path))
    assert validation.paused_files["accounts"][0] == "SYS-FILE"


def test_extra_columns_and_column_order_are_accepted():
    files = delivery()
    source = files["accounts"]
    files["accounts"] = SourceFile(
        path=source.path, header=["note"] + source.header[::-1],
        rows=[["x"] + row[::-1] for row in source.rows])
    validation = validate(files)
    assert validation.extra_columns == {"accounts": ["note"]}
    assert {r.route for r in validation.results} == {"TRUSTED"}


# --- stored rows (idempotency and conflicts) ---------------------------------

def stored(validation):
    hashes = {name: {} for name in COLUMNS}
    for result in validation.results:
        hashes[result.file_name][result.record_id] = result.row_hash
    return hashes


def test_same_hash_stays_trusted():
    existing = stored(validate(delivery()))
    again = validate(delivery(), existing_hashes=existing)
    assert {r.route for r in again.results} == {"TRUSTED"}


def test_new_extract_time_alone_does_not_change_the_hash():
    first = query()
    second = query(extract_generated_at="2026-11-27 05:59:00")
    assert row_hash("billing_queries", first) == row_hash("billing_queries", second)


def test_changed_row_pauses_and_blocks_its_review():
    existing = stored(validate(delivery()))
    changed = delivery(queries=[query(query_text="Changed")])
    results = by_id(validate(changed, existing_hashes=existing))
    assert results["A1"].route == "TRUSTED"
    for record_id in ("Q1", "R1"):
        assert (results[record_id].route, results[record_id].primary_rule_id) == (
            "PAUSE_LOAD", "SYS-CONFLICT")


def test_changed_account_blocks_its_query():
    existing = stored(validate(delivery()))
    changed = delivery(accounts=[account(tariff="OTHER")])
    results = by_id(validate(changed, existing_hashes=existing))
    assert {r.route for r in results.values()} == {"PAUSE_LOAD"}


def test_conflict_beats_reject_and_both_are_logged():
    existing = stored(validate(delivery()))
    changed = delivery(queries=[query(query_type="DISPUTE", account_id="")])
    result = by_id(validate(changed, existing_hashes=existing))["Q1"]
    assert (result.route, result.primary_rule_id) == ("PAUSE_LOAD", "SYS-CONFLICT")
    assert result.all_failed_rule_ids == ("NW-002", "SYS-CONFLICT")


# --- structural checks -------------------------------------------------------

@pytest.mark.parametrize("files, record_id, rule_id", [
    (delivery(queries=[query(account_id="NOPE")]), "Q1", "SYS-REF"),
    (delivery(reviews=[review(query_id="NOPE")]), "R1", "SYS-REF"),
    (delivery(accounts=[account(), account()]), "A1", "SYS-DUPLICATE"),
    (delivery(reviews=[review(), review()]), "R1", "SYS-DUPLICATE"),
    (delivery(queries=[query(query_type="dispute")]), "Q1", "SYS-ENUM"),
    (delivery(reviews=[review(triggered_rule_id="NW-999")]), "R1", "SYS-ENUM"),
    (delivery(queries=[query(reported_meter_reading="-1")]), "Q1", "SYS-FORMAT"),
    (delivery(queries=[query(received_at="25/11/2026 09:00")]), "Q1", "SYS-FORMAT"),
    (delivery(queries=[query(query_text="x" * 2001)]), "Q1", "SYS-FORMAT"),
    (delivery(queries=[query(query_text="   ")]), "Q1", "SYS-REQUIRED"),
    (delivery(accounts=[account(last_bill_date="2026-02-30")]), "A1", "NW-003"),
    (delivery(accounts=[account(last_bill_date="20261001")]), "A1", "NW-003"),
])
def test_structural_checks_reject(files, record_id, rule_id):
    matches = [r for r in validate(files).results if r.record_id == record_id]
    assert matches
    for result in matches:
        assert (result.route, result.primary_rule_id) == ("REJECT", rule_id)


@pytest.mark.parametrize("cells", [[], ["Q9", "A1"]])
def test_ragged_row_is_routed_not_dropped(cells):
    files = delivery(reviews=[])
    files["billing_queries"].rows.append(cells)
    result = validate(files).results[-1]
    assert (result.source_row, result.route, result.primary_rule_id) == (2, "REJECT", "SYS-ROW")


# --- report ------------------------------------------------------------------

def test_questions_that_cannot_be_answered_when_queries_are_paused():
    unanswerable, _ = question_status(run_folder("data/raw_missing_column"))
    assert [item[0] for item in unanswerable] == ["BQ1", "BQ2", "BQ3", "BQ5"]


def test_all_questions_answerable_on_the_normal_delivery():
    validation = run_folder("data/raw")
    unanswerable, caveats = question_status(validation)
    assert unanswerable == []
    assert [item[0] for item in caveats] == ["BQ1", "BQ2", "BQ3", "BQ5"]
    assert load_decision(validation) == "LOADED_WITH_EXCEPTIONS"

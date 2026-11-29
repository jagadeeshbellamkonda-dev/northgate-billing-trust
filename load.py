"""Validate a delivery and load it into MySQL in one transaction.

    python load.py [--source data/raw] [--load-time "2026-11-27 06:00:00"] [--dry-run]

Exit codes: 0 completed, 2 completed with something paused, 1 failed (nothing written).
"""

import argparse
import csv
import hashlib
import io
import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pymysql

import db
from validate import (
    COLUMNS, DEFAULT_LOAD_TIME, FILE_NAMES, HUMAN_REVIEW, ID_COLUMN, LOADABLE,
    PAUSE_LOAD, REJECT, ROUTES, TRUSTED, SourceFile, load_decision, validate,
)

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

# (id, question, files whose paused rows make it unanswerable). See docs/questions.md.
QUESTIONS = (
    ("BQ1", "How many trusted queries are there of each type?", ("billing_queries",)),
    ("BQ2", "How many trusted queries have had at least one review?",
     ("billing_queries", "query_reviews")),
    ("BQ3", "What is waiting in the review queue, and why?",
     ("billing_queries", "query_reviews")),
    ("BQ4", "Which source rows did not reach the trusted tables?", ()),
    ("BQ5", "Which trusted queries are still PENDING?", ("billing_queries",)),
)


class CommitUnknown(Exception):
    """COMMIT failed, so we cannot say for certain what the server did."""


@dataclass(frozen=True)
class Outcome:
    run_id: int
    validation: object
    decision: str
    new_rows: dict                # table -> rows inserted by this run
    stored_but_failing: list      # results whose id is already trusted but now fail


# --- reading -----------------------------------------------------------------

def read_file(path):
    """Read one CSV without changing any value."""
    shown = path.as_posix()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return SourceFile(path=shown)
    except OSError as problem:
        return SourceFile(path=shown, error=problem.strerror or type(problem).__name__)

    digest = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8-sig")
        lines = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except (UnicodeDecodeError, csv.Error) as problem:
        return SourceFile(path=shown, error=str(problem), sha256=digest)

    header = lines[0] if lines else []
    return SourceFile(path=shown, header=header, rows=lines[1:], sha256=digest)


def read_source(source_dir):
    return {name: read_file(Path(source_dir) / f"{name}.csv") for name in FILE_NAMES}


# --- database ----------------------------------------------------------------

def read_existing(cursor):
    """Return ({table: {id: hash}} for trusted rows, the same for queued rows)."""
    trusted, queued = {}, {name: {} for name in FILE_NAMES}
    for name in FILE_NAMES:
        # Table and column names come from constants, never from input.
        cursor.execute(f"SELECT {ID_COLUMN[name]}, row_hash FROM {name}")
        trusted[name] = dict(cursor.fetchall())
    cursor.execute("SELECT record_type, record_id, row_hash FROM review_queue")
    for record_type, record_id, digest in cursor.fetchall():
        queued[record_type][record_id] = digest
    return trusted, queued


def route_counts(validation):
    counts = {name: {route: 0 for route in ROUTES} for name in FILE_NAMES}
    for result in validation.results:
        counts[result.file_name][result.route] += 1
    return counts


def insert_run(cursor, files, source_dir, load_time, validation, decision, new_rows):
    counts = {
        "routes": route_counts(validation),
        "new_rows": new_rows,
        "paused_files": {
            name: {"rule_id": rule_id, "reason": reason}
            for name, (rule_id, reason) in validation.paused_files.items()
        },
    }
    cursor.execute(
        "INSERT INTO load_runs (started_at, source_dir, load_time, accounts_sha256,"
        " billing_queries_sha256, query_reviews_sha256, decision, counts)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (datetime.now(), Path(source_dir).as_posix(), load_time,
         *(files[name].sha256 for name in FILE_NAMES), decision, json.dumps(counts)),
    )
    return cursor.lastrowid


def insert_trusted(cursor, name, results, run_id):
    """Plain INSERT on purpose: a clash must fail loudly, never overwrite."""
    columns = (*COLUMNS[name], "is_stale", "row_hash", "run_id")
    statement = (
        f"INSERT INTO {name} ({', '.join(columns)})"
        f" VALUES ({', '.join(['%s'] * len(columns))})"
    )
    for result in results:
        cursor.execute(statement, (
            *(result.values[c] for c in COLUMNS[name]),
            result.is_stale, result.row_hash, run_id,
        ))


def insert_queue(cursor, results, run_id):
    for result in results:
        cursor.execute(
            "INSERT INTO review_queue (run_id, file, source_row, record_type, record_id,"
            " primary_rule_id, all_failed_rule_ids, source_value, reason, row_payload,"
            " row_hash, is_stale) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (run_id, result.file_path, result.source_row, result.file_name,
             result.record_id, result.primary_rule_id,
             ",".join(result.all_failed_rule_ids), result.source_value or None,
             result.reason, json.dumps(result.raw), result.row_hash, result.is_stale),
        )


def insert_route_log(cursor, results, run_id, trusted, queued):
    for result in results:
        reason = result.reason
        store = trusted if result.route in LOADABLE else queued
        if result.route in (*LOADABLE, HUMAN_REVIEW) and result.record_id in store[result.file_name]:
            reason += " Already stored, unchanged."
        cursor.execute(
            "INSERT INTO route_log (run_id, file, source_row, record_id, route,"
            " primary_rule_id, all_failed_rule_ids, source_value, reason)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (run_id, result.file_path, result.source_row,
             result.record_id[:500] or None, result.route, result.primary_rule_id,
             ",".join(result.all_failed_rule_ids), result.source_value or None, reason),
        )


def run_load(connection, files, source_dir, load_time):
    """Validate and load in one transaction: everything is written, or nothing is."""
    try:
        connection.begin()
        with connection.cursor() as cursor:
            trusted, queued = read_existing(cursor)
            # A stored hash from either place counts when looking for conflicts.
            existing = {name: {**queued[name], **trusted[name]} for name in FILE_NAMES}
            validation = validate(files, load_time, existing)
            decision = load_decision(validation)

            to_trust = {
                name: [r for r in validation.results
                       if r.file_name == name and r.route in LOADABLE
                       and r.record_id not in trusted[name]]
                for name in FILE_NAMES
            }
            to_queue = [r for r in validation.results
                        if r.route == HUMAN_REVIEW and r.record_id not in queued[r.file_name]]
            new_rows = {name: len(rows) for name, rows in to_trust.items()}
            new_rows["review_queue"] = len(to_queue)

            run_id = insert_run(cursor, files, source_dir, load_time,
                                validation, decision, new_rows)
            for name in FILE_NAMES:       # parents before children
                insert_trusted(cursor, name, to_trust[name], run_id)
            insert_queue(cursor, to_queue, run_id)
            insert_route_log(cursor, validation.results, run_id, trusted, queued)
    except BaseException:
        try:
            connection.rollback()
        except pymysql.MySQLError:
            pass                          # a lost connection is rolled back by the server
        raise

    try:
        connection.commit()
    except pymysql.MySQLError as problem:
        raise CommitUnknown(str(problem)) from problem

    failing = [r for r in validation.results
               if r.route not in LOADABLE and r.record_id in trusted[r.file_name]]
    return Outcome(run_id, validation, decision, new_rows, failing)


# --- report ------------------------------------------------------------------

def question_status(validation):
    """Return (unanswerable, caveats), each a list of (id, question, detail)."""
    unanswerable, caveats = [], []
    for question_id, question, needs in QUESTIONS:
        rows = [r for r in validation.results if r.file_name in needs]
        paused = [n for n in needs
                  if n in validation.paused_files
                  or any(r.route == PAUSE_LOAD for r in rows if r.file_name == n)]
        if paused:
            detail = "paused rows or file: " + ", ".join(f"{n}.csv" for n in paused)
            unanswerable.append((question_id, question, detail))
            continue
        gaps = (
            ("rejected", sum(r.route == REJECT for r in rows)),
            ("awaiting review", sum(r.route == HUMAN_REVIEW for r in rows)),
            ("stale", sum(r.is_stale and r.route != REJECT for r in rows)),
        )
        detail = ", ".join(f"{count} {label}" for label, count in gaps if count)
        if detail:
            caveats.append((question_id, question, detail + " source row(s)"))
    return unanswerable, caveats


def format_report(validation, source_dir, load_time, outcome=None):
    lines = [
        "Northgate billing load report",
        f"Source:    {Path(source_dir).as_posix()}",
        f"Load time: {load_time:{TIME_FORMAT}}",
    ]
    if outcome:
        lines.append(f"Mode:      LOAD (run_id {outcome.run_id}, committed)")
    else:
        lines.append("Mode:      DRY RUN. Nothing written. "
                     "Conflicts with stored rows were NOT checked.")

    width = max(len(route) for route in ROUTES) + 2
    lines += ["", "Routes per file",
              f"{'file':<22}{'rows':>6}" + "".join(f"{r:>{width}}" for r in ROUTES)]
    for name, counts in route_counts(validation).items():
        lines.append(f"{name + '.csv':<22}{sum(counts.values()):>6}"
                     + "".join(f"{counts[r]:>{width}}" for r in ROUTES))

    if outcome:
        lines += ["", "New rows stored: " + ", ".join(
            f"{table} {count}" for table, count in outcome.new_rows.items())]

    if validation.paused_files:
        lines += ["", "Paused files"]
        lines += [f"  {rule_id}: {reason}"
                  for rule_id, reason in validation.paused_files.values()]

    exceptions = [r for r in validation.results if r.route != TRUSTED]
    if exceptions:
        lines += ["", "Rows not plainly trusted"]
        lines += [
            f"  {r.file_path} row {r.source_row} {r.record_id or '(blank)'}: {r.route} "
            f"{r.primary_rule_id} (all: {', '.join(r.all_failed_rule_ids)}) - {r.reason}"
            for r in exceptions
        ]

    if outcome and outcome.stored_but_failing:
        lines += ["", "Already trusted from an earlier run but failing now "
                      "(stored rows left unchanged)"]
        lines += [f"  {r.file_name} {r.record_id}: {r.route} {r.primary_rule_id}"
                  for r in outcome.stored_but_failing]

    for name, columns in validation.extra_columns.items():
        lines += ["", f"Ignored extra column(s) in {name}.csv: {', '.join(columns)}"]

    lines += ["", f"Load decision: {load_decision(validation)}"]

    unanswerable, caveats = question_status(validation)
    lines += ["", "Business questions that cannot be answered today"]
    lines += [f"  {i} {q} [{d}]" for i, q, d in unanswerable] or ["  none"]
    if caveats:
        lines += ["", "Answerable with caveats"]
        lines += [f"  {i} {q} [{d}]" for i, q, d in caveats]
    return "\n".join(lines)


# --- command line ------------------------------------------------------------

class _Parser(argparse.ArgumentParser):
    def error(self, message):             # exit 1, because 2 means "paused"
        self.print_usage(sys.stderr)
        self.exit(1, f"ERROR: {message}\n")


def _load_time(text):
    try:
        return datetime.strptime(text, TIME_FORMAT)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"load time must look like {DEFAULT_LOAD_TIME:{TIME_FORMAT}}") from None


def describe_mysql_error(problem):
    code = problem.args[0] if problem.args else None
    known = {
        1044: "This MySQL user has no access to the database.",
        1045: "MySQL rejected the user name or password. Run: python setup_env.py",
        1049: "The database does not exist. Apply sql/schema.sql first.",
        1146: "A table is missing. Apply sql/schema.sql first.",
        2003: "Cannot reach MySQL. Check that the server is running "
              "and that the host and port in .env are correct.",
    }
    if code in known:
        return known[code]
    detail = " ".join(str(problem.args[-1] if problem.args else problem).split())
    return f"MySQL error {code}: {detail}"


def _fail(message):
    print(f"ERROR: {message}", file=sys.stderr)
    return 1


def main(argv=None):
    parser = _Parser(description="Validate and load a Northgate delivery.")
    parser.add_argument("--source", default="data/raw", help="folder holding the CSV files")
    parser.add_argument("--load-time", type=_load_time, default=DEFAULT_LOAD_TIME,
                        help="scheduled load time, YYYY-MM-DD HH:MM:SS")
    parser.add_argument("--dry-run", action="store_true",
                        help="validate and report without connecting to MySQL")
    args = parser.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    if not Path(args.source).is_dir():
        return _fail(f"source folder not found: {args.source}. Nothing was written.")
    files = read_source(args.source)

    if args.dry_run:
        validation = validate(files, args.load_time)
        print(format_report(validation, args.source, args.load_time))
        return 2 if load_decision(validation) in ("PAUSED", "PARTIALLY_PAUSED") else 0

    try:
        connection = db.get_connection()
    except db.ConfigError as problem:
        return _fail(f"{problem} Nothing was written.")
    except pymysql.MySQLError as problem:
        return _fail(f"{describe_mysql_error(problem)} Nothing was written.")
    except Exception as problem:
        # Only the type: some messages could echo part of the password.
        return _fail(f"Could not connect to MySQL ({type(problem).__name__}). "
                     "Check .env. Nothing was written.")

    try:
        outcome = run_load(connection, files, args.source, args.load_time)
    except CommitUnknown as problem:
        return _fail(f"COMMIT was not confirmed ({problem}). "
                     "Check load_runs before running again.")
    except pymysql.MySQLError as problem:
        return _fail(f"{describe_mysql_error(problem)} "
                     "The run was rolled back; nothing was written.")
    finally:
        try:
            connection.close()
        except pymysql.MySQLError:
            pass

    print(format_report(outcome.validation, args.source, args.load_time, outcome))
    return 2 if outcome.decision in ("PAUSED", "PARTIALLY_PAUSED") else 0


if __name__ == "__main__":
    sys.exit(main())

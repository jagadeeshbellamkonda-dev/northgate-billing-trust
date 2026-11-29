"""Give every source row exactly one route.

Pure functions only: no file access, no database access, no clock. The caller
passes in the parsed files, the load time and the row hashes already stored.
Rules NW-001..NW-006 are in docs/rules.md. SYS-* checks are structural checks
described in README.md. Precedence is in docs/decisions.md.
"""

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Optional

PAUSE_LOAD = "PAUSE_LOAD"
REJECT = "REJECT"
HUMAN_REVIEW = "HUMAN_REVIEW"
LOAD_WARNING = "LOAD_WARNING"
TRUSTED = "TRUSTED"

# Highest precedence first.
ROUTES = (PAUSE_LOAD, REJECT, HUMAN_REVIEW, LOAD_WARNING, TRUSTED)
# Rows on these routes go into the trusted tables.
LOADABLE = (TRUSTED, LOAD_WARNING)
# A parent row on one of these routes blocks the rows that depend on it.
BLOCKING = (PAUSE_LOAD, REJECT, HUMAN_REVIEW)

DEFAULT_LOAD_TIME = datetime(2026, 11, 27, 6, 0, 0)
STALE_AFTER = timedelta(hours=24)
MAX_SOURCE_VALUE = 500

# In dependency order: each file may only depend on one listed before it.
FILE_NAMES = ("accounts", "billing_queries", "query_reviews")
DEPENDS_ON = {"billing_queries": "accounts", "query_reviews": "billing_queries"}

COLUMNS = {
    "accounts": (
        "account_id", "customer_segment", "tariff", "last_bill_date",
        "last_meter_reading", "account_status", "extract_generated_at",
    ),
    "billing_queries": (
        "query_id", "account_id", "received_at", "query_type",
        "reported_meter_reading", "query_text", "review_status", "extract_generated_at",
    ),
    "query_reviews": (
        "review_id", "query_id", "triggered_rule_id", "reviewer_role",
        "decision", "reviewed_at", "extract_generated_at",
    ),
}
ID_COLUMN = {
    "accounts": "account_id",
    "billing_queries": "query_id",
    "query_reviews": "review_id",
}
# extract_generated_at is left out so a re-export of an unchanged row keeps its hash.
HASH_COLUMNS = {
    name: tuple(c for c in columns if c != "extract_generated_at")
    for name, columns in COLUMNS.items()
}


# --- value parsers -----------------------------------------------------------
# Each returns the typed value or raises ValueError. None of them repairs input.

def _text(max_length):
    def parse(value):
        if len(value) > max_length:
            raise ValueError(f"is longer than {max_length} characters")
        return value
    return parse


def _one_of(*allowed):
    def parse(value):
        if value not in allowed:
            raise ValueError(f"is not one of {', '.join(allowed)}")
        return value
    return parse


def _integer(value):
    if not re.fullmatch(r"[0-9]{1,10}", value) or int(value) > 4294967295:
        raise ValueError("is not a whole number from 0 to 4294967295")
    return int(value)


def _timestamp(value):
    message = "is not a YYYY-MM-DD HH:MM:SS timestamp"
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", value):
        raise ValueError(message)
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise ValueError(message) from None
    if parsed.year < 1000:
        raise ValueError(message)
    return parsed


def _bill_date(value):
    message = "is not a YYYY-MM-DD date; it is not repaired"
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(message)
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError(message) from None
    if parsed.year < 1000:
        raise ValueError(message)
    return parsed


@dataclass(frozen=True)
class Field:
    parse: Callable
    blank_rule: Optional[str] = "SYS-REQUIRED"   # None: blank is allowed
    error_rule: str = "SYS-FORMAT"


def _enum(*allowed, blank_rule="SYS-REQUIRED"):
    return Field(_one_of(*allowed), blank_rule=blank_rule, error_rule="SYS-ENUM")


RULE_IDS = tuple(f"NW-00{n}" for n in range(1, 7))

FIELDS = {
    "accounts": {
        "account_id": Field(_text(20)),
        "customer_segment": _enum("DOMESTIC", "BUSINESS"),
        "tariff": Field(_text(50)),
        "last_bill_date": Field(_bill_date, blank_rule="NW-003", error_rule="NW-003"),
        "last_meter_reading": Field(_integer),
        "account_status": _enum("ACTIVE", "CLOSED"),
        "extract_generated_at": Field(_timestamp),
    },
    "billing_queries": {
        "query_id": Field(_text(20), blank_rule="NW-001"),
        "account_id": Field(_text(20), blank_rule=None),   # see NW-002
        "received_at": Field(_timestamp),
        "query_type": _enum("DISPUTE", "REFUND", "PAYMENT_PLAN", "METER_READ", "GENERAL"),
        "reported_meter_reading": Field(_integer, blank_rule=None),
        "query_text": Field(_text(2000)),
        "review_status": _enum("PENDING", "APPROVED", "REJECTED"),
        "extract_generated_at": Field(_timestamp),
    },
    "query_reviews": {
        "review_id": Field(_text(20)),
        "query_id": Field(_text(20)),
        "triggered_rule_id": _enum(*RULE_IDS, blank_rule=None),
        "reviewer_role": Field(_text(40)),
        "decision": _enum("APPROVED", "REJECTED", "NEEDS_INFO", "ESCALATED"),
        "reviewed_at": Field(_timestamp),
        "extract_generated_at": Field(_timestamp),
    },
}


# --- data passed in and out --------------------------------------------------

@dataclass(frozen=True)
class SourceFile:
    """A source file as read by the caller. header is None if missing or unreadable."""
    path: str
    header: Optional[list] = None
    rows: list = field(default_factory=list)
    error: Optional[str] = None       # set when the file exists but cannot be read
    sha256: Optional[str] = None


@dataclass(frozen=True)
class Finding:
    rule_id: str
    route: str
    source_value: str
    reason: str


@dataclass(frozen=True)
class RowResult:
    file_name: str                    # logical name, e.g. "accounts"
    file_path: str
    source_row: int                   # 1 is the first data row
    record_id: str                    # "" when blank or unknown
    route: str
    primary_rule_id: Optional[str]
    all_failed_rule_ids: tuple
    source_value: str
    reason: str
    raw: dict                         # source strings by column
    values: Optional[dict]            # typed values; None if rejected or paused
    row_hash: Optional[str]
    is_stale: bool


@dataclass(frozen=True)
class Validation:
    results: list
    paused_files: dict                # name -> (rule_id, reason)
    extra_columns: dict               # name -> ignored column names


# --- helpers -----------------------------------------------------------------

def row_hash(name, raw):
    """SHA-256 of the unmodified source strings of the hashed columns."""
    payload = json.dumps([raw[c] for c in HASH_COLUMNS[name]], separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _rule_key(rule_id):
    """NW rules sort before SYS checks, then by id."""
    rule_id = rule_id or ""
    return (not rule_id.startswith("NW-"), rule_id)


def _precedence(item):
    rule_id = item.rule_id if isinstance(item, Finding) else item.primary_rule_id
    return (ROUTES.index(item.route), _rule_key(rule_id))


def _file_problem(name, source):
    """Return (rule_id, reason) if the file itself cannot be used."""
    if source.error:
        return "SYS-FILE", f"{name}.csv cannot be read: {source.error}"
    if source.header is None:
        return "NW-005", f"required file {name}.csv is missing"
    repeated = sorted(c for c, n in Counter(source.header).items() if n > 1)
    if repeated:
        return "SYS-FILE", f"{name}.csv repeats header column(s): {', '.join(repeated)}"
    missing = [c for c in COLUMNS[name] if c not in source.header]
    if missing:
        return "NW-005", f"{name}.csv is missing required column(s): {', '.join(missing)}"
    return None


def _record_id(name, header, cells):
    column = ID_COLUMN[name]
    if column not in header:
        return ""
    position = header.index(column)
    value = cells[position] if position < len(cells) else ""
    return value if value.strip() else ""


def _result(name, source, number, record_id, findings, raw, values=None, digest=None):
    primary = min(findings, key=_precedence) if findings else None
    route = primary.route if primary else TRUSTED
    failed = tuple(sorted({f.rule_id for f in findings}, key=_rule_key))
    return RowResult(
        file_name=name,
        file_path=source.path,
        source_row=number,
        record_id=record_id,
        route=route,
        primary_rule_id=primary.rule_id if primary else None,
        all_failed_rule_ids=failed,
        source_value=primary.source_value[:MAX_SOURCE_VALUE] if primary else "",
        reason=primary.reason if primary else "Passed all rules.",
        raw=raw,
        values=values if route not in (PAUSE_LOAD, REJECT) else None,
        row_hash=digest,
        is_stale="NW-006" in failed,
    )


def _check_fields(name, raw):
    findings, values = [], {}
    for column, spec in FIELDS[name].items():
        text = raw[column]
        values[column] = None
        if not text.strip():
            if spec.blank_rule:
                findings.append(Finding(spec.blank_rule, REJECT, f"{column}={text}",
                                        f"{column} is blank"))
            continue
        try:
            values[column] = spec.parse(text)
        except ValueError as problem:
            findings.append(Finding(spec.error_rule, REJECT, f"{column}={text}",
                                    f"{column} {problem}"))
    return findings, values


def _blocked_by(parents, source_value, label):
    """A finding inherited from the worst parent row, or None if it blocks nothing."""
    worst = min(parents, key=_precedence)
    if worst.route not in BLOCKING:
        return None
    return Finding(worst.primary_rule_id, worst.route, source_value,
                   f"Blocked: {label} is {worst.route} ({worst.primary_rule_id})")


def _check_query_links(raw, values, accounts):
    findings = []
    account_id = raw["account_id"]
    if not account_id.strip():
        if raw["query_type"] in ("DISPUTE", "REFUND"):
            findings.append(Finding(
                "NW-002", REJECT,
                f"query_type={raw['query_type']}; account_id={account_id}",
                f"{raw['query_type']} query has no account_id"))
        return findings

    parents = accounts.get(account_id)
    if not parents:
        findings.append(Finding(
            "SYS-REF", REJECT, f"account_id={account_id}",
            "account_id is not in this delivery's accounts.csv"))
        return findings

    blocked = _blocked_by(parents, f"account_id={account_id}", f"account {account_id}")
    if blocked:
        findings.append(blocked)

    # NW-004 needs one unambiguous account row and both readings.
    reported = values["reported_meter_reading"]
    if reported is not None and len(parents) == 1:
        try:
            on_account = _integer(parents[0].raw.get("last_meter_reading", ""))
        except ValueError:
            return findings
        if reported != on_account:
            findings.append(Finding(
                "NW-004", HUMAN_REVIEW,
                f"reported_meter_reading={raw['reported_meter_reading']}; "
                f"accounts.last_meter_reading={parents[0].raw['last_meter_reading']}",
                "Reported meter reading differs from the account reading"))
    return findings


def _check_review_links(raw, queries):
    query_id = raw["query_id"]
    if not query_id.strip():
        return []                     # already reported as SYS-REQUIRED
    parents = queries.get(query_id)
    if not parents:
        return [Finding("SYS-REF", REJECT, f"query_id={query_id}",
                        "query_id is not in this delivery's billing_queries.csv")]
    blocked = _blocked_by(parents, f"query_id={query_id}", f"query {query_id}")
    return [blocked] if blocked else []


# --- main entry points -------------------------------------------------------

def validate(files, load_time=DEFAULT_LOAD_TIME, existing_hashes=None):
    """Route every row of every file.

    files:            {name: SourceFile}; an absent name counts as a missing file.
    load_time:        scheduled load time used by NW-006.
    existing_hashes:  {name: {record_id: row_hash}} for rows already stored.
    """
    existing_hashes = existing_hashes or {}
    results, paused_files, extra_columns = [], {}, {}
    by_id = {name: defaultdict(list) for name in FILE_NAMES}

    for name in FILE_NAMES:
        source = files.get(name) or SourceFile(path=f"{name}.csv")
        problem = _file_problem(name, source)
        upstream = DEPENDS_ON.get(name)
        if not problem and upstream in paused_files:
            rule_id, why = paused_files[upstream]
            problem = rule_id, f"{name}.csv depends on {upstream}.csv, which is paused: {why}"

        header = source.header or []
        if problem:
            paused_files[name] = problem
            for number, cells in enumerate(source.rows, 1):
                record_id = _record_id(name, header, cells)
                finding = Finding(problem[0], PAUSE_LOAD, "", problem[1])
                results.append(_result(name, source, number, record_id, [finding],
                                       dict(zip(header, cells))))
            continue

        extra = [c for c in header if c not in COLUMNS[name]]
        if extra:
            extra_columns[name] = extra

        record_ids = [_record_id(name, header, cells) for cells in source.rows]
        id_counts = Counter(i for i in record_ids if i)

        for number, (cells, record_id) in enumerate(zip(source.rows, record_ids), 1):
            raw = dict(zip(header, cells))
            findings, values, digest = [], None, None
            well_formed = len(cells) == len(header)

            if not well_formed:
                findings.append(Finding(
                    "SYS-ROW", REJECT, ",".join(cells),
                    f"row has {len(cells)} fields but the header has {len(header)}"))
            else:
                findings, values = _check_fields(name, raw)
                digest = row_hash(name, raw)

                extract = values["extract_generated_at"]
                if extract is not None and load_time - extract > STALE_AFTER:
                    findings.append(Finding(
                        "NW-006", LOAD_WARNING,
                        f"extract_generated_at={raw['extract_generated_at']}",
                        f"Extract is more than 24 hours older than the load time {load_time}"))

            if id_counts[record_id] > 1:
                rule_id = "NW-001" if name == "billing_queries" else "SYS-DUPLICATE"
                findings.append(Finding(
                    rule_id, REJECT, f"{ID_COLUMN[name]}={record_id}",
                    f"{ID_COLUMN[name]} appears {id_counts[record_id]} times; "
                    "every row carrying it is rejected"))

            if well_formed:
                if name == "billing_queries":
                    findings += _check_query_links(raw, values, by_id["accounts"])
                elif name == "query_reviews":
                    findings += _check_review_links(raw, by_id["billing_queries"])

                stored = existing_hashes.get(name, {}).get(record_id)
                if record_id and stored is not None and stored != digest:
                    findings.append(Finding(
                        "SYS-CONFLICT", PAUSE_LOAD, f"{ID_COLUMN[name]}={record_id}",
                        "Already stored with a different row_hash; "
                        "the stored row was not overwritten"))

            result = _result(name, source, number, record_id, findings, raw, values, digest)
            results.append(result)
            if record_id:
                by_id[name][record_id].append(result)

    return Validation(results, paused_files, extra_columns)


def load_decision(validation):
    """Summarise a whole run in one word."""
    routes = {r.route for r in validation.results}
    paused = bool(validation.paused_files) or PAUSE_LOAD in routes
    if paused:
        usable = routes & {TRUSTED, LOAD_WARNING, HUMAN_REVIEW}
        return "PARTIALLY_PAUSED" if usable else "PAUSED"
    if routes & {REJECT, HUMAN_REVIEW}:
        return "LOADED_WITH_EXCEPTIONS"
    return "LOADED"

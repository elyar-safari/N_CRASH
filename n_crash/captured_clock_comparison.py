"""Descriptive captured-clock comparisons beyond the sealed prospective reserve."""

from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

from .feed_rounds import LIVE, MATCHING_CRASH_CONTEXT
from .istanbul import ISTANBUL
from .research_control import check_cancelled
from .research_data import microseconds, receipt_instant, utc_text
from .storage import connect
from .time_research import MINUTE, STOP, local_time, statistics


RESERVED = 5000
DAY = 1440 * MINUTE
LIMITS = ("Descriptive capture only. Rates use observed rounds and capture completeness is unknown. "
          "This comparison is separate from development, formula evaluation and prospective inference.")

# SQLite emits only an earliest matching time. Predicate evaluation does not pass sealed outcome values
# or raw event bodies to a Python function.
RECEIPT_TIME = f"""(SELECT min(receipt_instant(m.observed)) {MATCHING_CRASH_CONTEXT}
    AND CASE WHEN json_valid(p.body) THEN
        json_type(p.body,'$.arguments[0].l')='integer'
        AND json_extract(p.body,'$.arguments[0].l') BETWEEN 1 AND 9007199254740991
        AND r.round_id='feed-' || json_extract(p.body,'$.arguments[0].l')
        AND json_type(p.body,'$.arguments[0].f') IN ('integer','real')
        AND json_extract(p.body,'$.arguments[0].f')=r.multiplier
        AND r.multiplier>=1 AND r.multiplier<10000000 END)"""


def window(day, start, end):
    midnight = datetime.combine(day, datetime.min.time(), ISTANBUL)
    return tuple(microseconds((midnight + timedelta(minutes=minute)).isoformat()) for minute in (start, end))


def scan(db, lower, upper, cancel, *, outcomes_after=None, sealed_sessions=()):
    # Score projection is reserved for the bounded descriptive query. The reserve check receives
    # only identity, timestamps and validity predicates, including whether a matching receipt exists.
    score = ", r.multiplier" if outcomes_after is not None else ""
    gate = ""
    params = [LIVE, utc_text(lower - DAY), utc_text(upper + DAY), lower, upper]
    if outcomes_after is not None:
        gate = "AND receipt_instant(s.started)>? AND receipt_instant(r.started)>?"
        params.extend((outcomes_after, outcomes_after))
        if sealed_sessions:
            gate += " AND r.session_id NOT IN (SELECT value FROM json_each(?))"
            params.append(json.dumps(sorted(sealed_sessions)))
    rows = []
    for index, row in enumerate(db.execute(
        f"""SELECT r.session_id, r.round_id, receipt_instant(s.started) AS session_us,
                   receipt_instant(r.started) AS start_us, receipt_instant(r.crashed) AS crash_us,
                   receipt_instant(r.betting_open) AS open_us, receipt_instant(r.betting_closed) AS close_us,
                   receipt_instant(r.settled) AS settled_us, receipt_instant(r.first_seen) AS seen_us,
                   (r.betting_open IS NOT NULL AND receipt_instant(r.betting_open) IS NULL)
                   OR (r.betting_closed IS NOT NULL AND receipt_instant(r.betting_closed) IS NULL)
                   OR (r.settled IS NOT NULL AND receipt_instant(r.settled) IS NULL) AS invalid_clock,
                   (r.evidence=? AND typeof(r.multiplier) IN ('real','integer') AND
                    r.multiplier>=1 AND r.multiplier<10000000) AS completed,
                   {RECEIPT_TIME} AS received_us,
                   NOT EXISTS (SELECT 1 FROM rounds other WHERE other.round_id=r.round_id
                               AND other.session_id<>r.session_id AND other.started IS NOT NULL) AS unique_id
                   {score}
            FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
            WHERE s.source='live' AND r.started>=? AND r.started<?
              AND receipt_instant(r.started)>=? AND receipt_instant(r.started)<? AND r.crashed IS NOT NULL
              {gate}
            ORDER BY start_us, r.session_id, r.round_id""", params)):
        if index % 256 == 0:
            check_cancelled(cancel)
        rows.append(row)
    return rows


def eligible(rows, cancel, *, previous_end=None):
    """Keep a conservative lower bound on qualified identities, without resolving ambiguous overlaps."""
    for index, row in enumerate(rows):
        if index % 256 == 0:
            check_cancelled(cancel)
        start, crash, received = row["start_us"], row["crash_us"], row["received_us"]
        chronology = [row[key] for key in ("open_us", "close_us", "start_us", "crash_us", "settled_us")
                      if row[key] is not None]
        next_start = rows[index + 1]["start_us"] if index + 1 < len(rows) else None
        if (row["completed"] and row["unique_id"] and not row["invalid_clock"]
                and row["seen_us"] is not None and crash is not None and received is not None
                and chronology == sorted(chronology) and start <= crash <= received <= crash + 120_000_000
                and row["seen_us"] <= received
                and (previous_end is None or previous_end < start)
                and (next_start is None or crash < next_start)):
            yield row
        if crash is not None:
            previous_end = max(previous_end, crash) if previous_end is not None else crash


def reserve_boundary(db, before, cancel):
    """Prove a later safe boundary using earlier eligibility, without forming or opening either cohort."""
    # Include pre-cutoff neighbours when checking potential overlapping intervals.
    anchor = STOP - DAY
    prior_end = db.execute(
        """SELECT max(receipt_instant(r.crashed)) FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
           WHERE s.source='live' AND r.started<? AND receipt_instant(r.started)<?""",
        (utc_text(anchor + DAY), anchor)).fetchone()[0]
    timings = scan(db, anchor, before, cancel)
    witnesses = sorted((row for row in eligible(timings, cancel, previous_end=prior_end)
                        if STOP <= row["start_us"] and row["received_us"] < before),
                       key=lambda row: row["received_us"])
    if len(witnesses) < RESERVED:
        raise ValueError("Captured-date comparison is unavailable. The earlier primary reserve cannot be bounded.")
    primary_frontier = witnesses[RESERVED - 1]["received_us"]
    possible_primary = [row for row in timings if STOP <= row["start_us"] <= primary_frontier]
    primary_sessions = {row["session_id"] for row in possible_primary}
    latest_primary_receipt = max(row["received_us"] for row in possible_primary if row["received_us"] is not None)
    repetition = [row for row in witnesses if row["session_id"] not in primary_sessions
                  and row["start_us"] > latest_primary_receipt
                  and row["session_us"] is not None and row["session_us"] > latest_primary_receipt]
    if len(repetition) < RESERVED:
        raise ValueError("Captured-date comparison is unavailable. The earlier replication reserve cannot be bounded.")
    frontier = repetition[RESERVED - 1]["received_us"]
    reserved_sessions = {row["session_id"] for row in timings if row["start_us"] <= frontier}
    return frontier, reserved_sessions


def compare_captured_dates(path, first, second, start, end, cancel=None, *, now=None):
    check_cancelled(cancel)
    if first >= second:
        raise ValueError("Choose two different dates with the reference date first.")
    if not 0 <= start < end <= 1440:
        raise ValueError("Enter an increasing clock window within one Istanbul calendar day.")
    first_window, second_window = window(first, start, end), window(second, start, end)
    now = datetime.now(timezone.utc) if now is None else now
    if first_window[0] < STOP or second_window[1] > microseconds(now.isoformat()):
        raise ValueError("Choose completed Istanbul time windows after the development cutoff.")
    try:
        with closing(connect(path, read_only=True)) as db:
            db.set_progress_handler(lambda: int(cancel is not None and cancel.is_set()), 10000)
            db.execute("BEGIN")
            db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
            frontier, sessions = reserve_boundary(db, first_window[0], cancel)
            results = []
            for lower, upper in (first_window, second_window):
                rows = scan(db, lower, upper, cancel, outcomes_after=frontier, sealed_sessions=sessions)
                values = list(eligible(rows, cancel))
                stats = statistics([row["multiplier"] for row in values], minimum=1, uncertainty=False)
                results.append({"start": local_time(lower, ISTANBUL).isoformat(),
                                "end_exclusive": local_time(upper, ISTANBUL).isoformat(),
                                "occupied_minutes": len({row["start_us"] // MINUTE for row in values}),
                                "selected_minutes": end - start, "excluded_records": len(rows) - len(values),
                                "statistics": stats})
    except sqlite3.OperationalError:
        check_cancelled(cancel)
        raise
    check_cancelled(cancel)
    left, right = (item["statistics"] for item in results)
    differs = {key: info["rate"] - left["rates"][key]["rate"]
               for key, info in right["rates"].items() if key in left["rates"]}
    return {"mode": "captured-descriptive", "windows": results, "rate_differences": differs,
            "reserve_verified_before": utc_text(frontier), "limitations": LIMITS}


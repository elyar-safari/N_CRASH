"""Read-only round matching by recorded Istanbul start time."""

from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from heapq import nsmallest
import json
import math
import re
import sqlite3

from .captured_clock_comparison import DAY, RECEIPT_TIME, reserve_boundary
from .feed_rounds import LIVE
from .istanbul import ISTANBUL
from .research_control import check_cancelled
from .research_data import receipt_instant, utc_text
from .storage import connect
from .time_research import STOP, local_time

SECOND = 1_000_000
VERSION = "istanbul-start-v1"
MIN_DATE = date(2000, 1, 1)
from .round_projection import legacy_crash_receipt

MAX_DATE = date(2100, 1, 1)
MODES = ("score", "reference", "exact", "window", "chronological", "same-clock", "custom")
ORDER = ("match", "date", "newest", "difference", "id", "multiplier", "closest", "highest", "lowest")
LIMITS = ("Captured results are descriptive. Only starts corroborated by an incoming OnStart event "
          "can be placed on a timeline. Protected dates or sessions may have unavailable observations.")
IDENTIFIER = re.compile(r"feed-[1-9][0-9]{0,15}")

# Only linked incoming events for in-scope candidate records are inspected.
EVENTS = """
SELECT p.target, m.observed, json_extract(p.body,'$.arguments[0].ts') AS stamp,
       CASE WHEN json_type(p.body,'$.arguments[0].f') IN ('real','integer')
         THEN json_extract(p.body,'$.arguments[0].f') END AS value
FROM round_events e
JOIN raw_messages m ON m.id=e.message_id AND m.session_id=e.session_id AND m.direction='incoming'
JOIN parsed_events p ON p.message_id=m.id AND p.protocol='signalr-json'
WHERE e.session_id=? AND e.round_id=? AND p.target IN ('OnStart','OnCrash')
  AND CASE WHEN json_valid(p.body) THEN
    json_type(p.body,'$.arguments[0].l')='integer'
    AND json_extract(p.body,'$.arguments[0].l')=?
  END
"""


def clock_us(value):
    return ((value.hour * 60 + value.minute) * 60 + value.second) * SECOND + value.microsecond


def boundary(day, offset=0):
    wall = datetime.combine(day, time(), ISTANBUL) + timedelta(microseconds=offset)
    return receipt_instant(wall.isoformat())


def display(instant):
    return local_time(instant, ISTANBUL).isoformat(timespec="milliseconds") if instant is not None else None


def supplied_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-2][0-9]:[0-5][0-9](?::[0-5][0-9](?:\.[0-9]{1,6})?)?", value):
        raise ValueError("Enter an Istanbul clock time in 24-hour format.")
    return time.fromisoformat(value)


@dataclass(frozen=True)
class Query:
    reference_date: date
    days: tuple[date, ...] = ()
    first: date | None = None
    last: date | None = None
    previous: int | None = None
    all_dates: bool = False
    mode: str = "reference"
    at: time = time(13)
    end: time | None = None
    reference_id: str = ""
    identifier: str = ""
    minimum: float | None = None
    maximum: float | None = None
    tolerance: int = 30
    order: str = "match"
    weekday: int | None = None
    score_order: str = "match"  # Independent of filters retained by advanced modes.

    def validate(self):
        dates = (self.reference_date, *self.days, *(day for day in (self.first, self.last) if day is not None))
        if any(not MIN_DATE <= day < MAX_DATE for day in dates):
            raise ValueError("Select dates between 2000 and 2099.")
        if self.mode not in MODES or self.order not in ORDER or self.score_order not in ORDER:
            raise ValueError("Select a supported comparison mode and sort order.")
        if type(self.tolerance) is not int or not 0 <= self.tolerance <= 86400:
            raise ValueError("Enter a tolerance from 0 through 86,400 whole seconds.")
        if not all(not value or IDENTIFIER.fullmatch(value) for value in (self.reference_id, self.identifier)):
            raise ValueError("Enter the original round ID, such as feed-123.")
        if self.weekday not in (None, *range(9)):
            raise ValueError("Select a valid weekday filter.")
        if self.previous not in (None, 1, 7, 14, 30, 90):
            raise ValueError("Choose a previous 1, 7, 14, 30 or 90 day preset.")
        if (self.first is None) != (self.last is None) or self.first and self.first > self.last:
            raise ValueError("Enter an increasing comparison date range.")
        if self.mode == "window" and self.end is not None and self.end <= self.at:
            raise ValueError("The window end must follow its start on the same date. Leave end blank for midnight.")
        limits = [x for x in (self.minimum, self.maximum) if x is not None]
        if limits != sorted(limits) or any(not math.isfinite(x) or x < 1 for x in limits):
            raise ValueError("Enter increasing, finite multiplier limits of at least 1.")


class Capture:
    def __init__(self, db, as_of, cancel):
        self.db, self.as_of, self.cancel = db, as_of, cancel
        self.frontier, self.sessions = None, ()
        self.checked_until = STOP
        self.excluded = Counter()
        self.protected_days = set()

    @property
    def today(self):
        return local_time(self.as_of, ISTANBUL).date()

    def bounds(self):
        first, last = self.db.execute("""SELECT min(started),max(started) FROM capture_rounds
                                         WHERE started IS NOT NULL""").fetchone()
        instants = [receipt_instant(value) for value in (first, last)]
        if None in instants:
            return None, None
        return tuple(local_time(value, ISTANBUL).date() for value in instants)

    def protect(self, end):
        if end <= STOP or self.frontier is not None or end <= self.checked_until:
            return
        # The usual proof reads seven days of metadata. Expand if capture was sparse.
        horizon = min(end, STOP + 7 * DAY) if self.checked_until == STOP else end
        for before in dict.fromkeys((horizon, end)):
            self.checked_until = before
            try:
                self.frontier, self.sessions = reserve_boundary(self.db, before, self.cancel)
                break
            except ValueError:
                continue
        self.sessions = tuple(sorted(self.sessions))

    def dates(self, query):
        days = set(query.days)
        first, last = query.first, query.last
        if query.all_dates:
            first, last = self.bounds()
        if query.previous:
            days.update(query.reference_date - timedelta(days=offset) for offset in range(1, query.previous + 1))
        if first is not None and last is not None:
            last = min(last, self.today)
            days.update(first + timedelta(days=offset) for offset in range((last - first).days + 1))
        if query.mode in ("score", "reference"):
            days.discard(query.reference_date)
        weekday = query.weekday
        if weekday is not None:
            selected = set(range(5)) if weekday == 7 else {5, 6} if weekday == 8 else {weekday}
            days = {day for day in days if day.weekday() in selected}
        return sorted(days)

    def read(self, day, lower=0, upper=DAY, identifier=""):
        """Return exact starts and rounded-free stop/receipt evidence for one date."""
        check_cancelled(self.cancel)
        lo, hi = boundary(day, lower), min(self.as_of, boundary(day, upper))
        if lo >= hi:
            return [], "Unrecorded date or future time", {}
        counts = Counter()
        later = hi > STOP
        self.protect(hi)
        if later and (self.frontier is None or lo <= self.frontier):
            self.protected_days.add(day.isoformat())
            if lo >= STOP and (self.frontier is None or hi <= self.frontier):
                return [], "Unavailable · protected prospective period", {"protected_window": 1}
        development = lo < STOP
        gate = f"""(
            (? AND receipt_instant(r.started)<? AND receipt_instant(s.started)<?
                AND (r.crashed IS NULL OR receipt_instant(r.crashed)<?) AND {legacy_crash_receipt(RECEIPT_TIME)}<?)
            OR (? AND receipt_instant(r.started)>? AND receipt_instant(s.started)>?
                AND r.session_id NOT IN (SELECT value FROM json_each(?)))
        )"""
        params = (LIVE, utc_text(lo - DAY)[:19], utc_text(hi + DAY), lo, hi, development, STOP, STOP, STOP, STOP,
                  self.frontier is not None, self.frontier, self.frontier, json.dumps(self.sessions))
        find_id = "AND r.round_id=?" if identifier else ""
        rows = self.db.execute(f"""
            SELECT r.*,
                   r.quarantined OR EXISTS (SELECT 1 FROM capture_rounds o
                           WHERE o.round_id=r.round_id AND o.session_id<>r.session_id
                             AND o.evidence=? AND receipt_instant(o.started) IS NOT NULL
                             AND receipt_instant(o.started)>=? AND receipt_instant(o.started)<?
                             AND (receipt_instant(o.started)<>receipt_instant(r.started)
                               OR (receipt_instant(o.crashed) IS NOT NULL AND receipt_instant(r.crashed) IS NOT NULL
                                   AND receipt_instant(o.crashed)<>receipt_instant(r.crashed))
                               OR (o.multiplier IS NOT NULL AND o.multiplier<>r.multiplier))) AS conflict
            FROM capture_rounds r JOIN capture_sessions s ON s.id=r.session_id
            WHERE s.source='live' AND r.evidence=? AND r.started>=? AND r.started<? AND r.multiplier>=1
              AND r.multiplier<10000000 AND receipt_instant(r.started)>=? AND receipt_instant(r.started)<?
              AND {gate} {find_id}
            ORDER BY r.started, r.session_id, r.round_id
        """, (LIVE, boundary(day), boundary(day, DAY), *params, *((identifier,) if identifier else ())))
        unique = {}
        conflicts = set()
        for index, row in enumerate(rows):
            if index % 128 == 0:
                check_cancelled(self.cancel)
            key = (row["round_id"], receipt_instant(row["started"]))
            if row["conflict"]:
                conflicts.add(row["round_id"])
                continue
            round_record, reason = self.record(row)
            if reason == "conflicting_event":
                conflicts.add(row["round_id"])
            elif reason:
                counts[reason] += 1
            else:
                if key in unique:
                    counts["duplicate_capture"] += 1
                if key not in unique or self.priority(round_record) < self.priority(unique[key]):
                    unique[key] = round_record
        counts["conflicting_id_or_event"] = len(conflicts)
        self.excluded.update(counts)
        result = [item for key, item in unique.items() if key[0] not in conflicts]
        return result, "No Match", dict(counts)

    @staticmethod
    def priority(record):
        return record["stop_original"] is None, record["received_us"], record["session_id"]

    def record(self, row):
        identifier = row["round_id"]
        if not IDENTIFIER.fullmatch(identifier):
            return None, "invalid_round_id"
        number = int(identifier.removeprefix("feed-"))
        if number >= 2**53:
            return None, "invalid_round_id"
        start, stop = map(receipt_instant, (row["started"], row["crashed"]))
        latest = min(STOP, self.as_of) if start < STOP else self.as_of
        starts, stops, receipts, scores = set(), set(), [], set()
        if row["canonical"] and self.db.execute("""
            SELECT 1 FROM round_events e JOIN raw_messages m ON m.id=e.message_id
            JOIN parsed_events p ON p.message_id=m.id AND p.protocol='signalr-json'
            WHERE e.session_id=? AND e.round_id=? AND p.target IN ('OnStart','OnCrash')
                AND receipt_instant(m.observed)<?
                AND NOT EXISTS(SELECT 1 FROM round_occurrences o JOIN round_occurrence_evidence proof
                    ON proof.occurrence_id=o.id WHERE o.session_id=e.session_id AND o.provider_id=e.round_id
                     AND proof.message_id=e.message_id AND proof.phase=p.target)
            LIMIT 1
            """, (row["session_id"], identifier, latest)).fetchone():
            return None, "conflicting_event"
        if row["canonical"] and row["start_received"]:
            observed = receipt_instant(row["start_received"])
            if observed is not None and observed < latest:
                starts.add(start)
            received = receipt_instant(row["crash_received"])
            if received is not None and received < latest:
                receipts.append((received, row["crash_received"]))
                if stop is not None:
                    stops.add(stop)
        events = () if row["canonical"] else self.db.execute(EVENTS, (row["session_id"], identifier, number))
        for event in events:
            stamp, score = event["stamp"], event["value"]
            observed = receipt_instant(event["observed"])
            if observed is None or observed >= latest:
                continue
            timestamp = stamp * 1000 if type(stamp) is int and 946684800000 <= stamp < 4102444800000 else None
            if event["target"] == "OnStart":
                if timestamp is not None:
                    starts.add(timestamp)
            elif type(score) in (int, float) and 1 <= score < 10_000_000:
                scores.add(score)
                if timestamp is not None:
                    stops.add(timestamp)
                if score == row["multiplier"]:
                    receipts.append((observed, event["observed"]))
        if starts and starts != {start} or stops and stops != {stop} or scores and scores != {row["multiplier"]}:
            return None, "conflicting_event"
        if not starts:
            return None, "start_unavailable"
        if not receipts:
            return None, "result_receipt_unavailable"
        received, original_receipt = min(receipts)
        if received < start or stop is not None and not start <= stop <= received:
            return None, "invalid_chronology"
        stop = stop if stops else None
        return {
            "round_id": identifier, "session_id": row["session_id"], "multiplier": row["multiplier"],
            "occurrence_id": row["occurrence_id"], "source_connection": row["source_connection"],
            "date": local_time(start, ISTANBUL).date().isoformat(), "start": display(start), "stop": display(stop),
            "start_original": row["started"], "stop_original": row["crashed"] if stop is not None else None,
            "received": local_time(received, ISTANBUL).isoformat(), "received_original": original_receipt,
            "start_us": start, "received_us": received, "clock_us": clock_us(local_time(start, ISTANBUL)),
            "duration_us": stop - start if stop is not None else None,
            "verification": "Event timestamps and score verified" if stop is not None else "Start and score verified · stop unavailable",
            "scope": "development" if start < STOP else "later descriptive capture",
        }, None


@contextmanager
def capture(path, as_of=None, cancel=None):
    current = receipt_instant(datetime.now(timezone.utc).isoformat())
    instant = receipt_instant(as_of) if as_of is not None else current
    if instant is None or instant > current:
        raise ValueError("Choose a valid comparison snapshot timestamp.")
    try:
        with closing(connect(path, read_only=True)) as db:
            db.set_progress_handler(lambda: int(cancel is not None and cancel.is_set()), 10000)
            db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
            db.execute("BEGIN")
            yield Capture(db, instant, cancel)
    except sqlite3.OperationalError:
        check_cancelled(cancel)
        raise


def reference(db, query):
    if query.mode != "reference" and not query.reference_id:
        return None
    records, reason, excluded = db.read(query.reference_date, identifier=query.reference_id)
    if not records:
        if excluded.get("conflicting_id_or_event"):
            reason = "Conflicting captures or linked events were excluded."
        raise ValueError("The reference round is unavailable in the permitted records for that date. " + reason)
    at = clock_us(query.at)
    return min(records, key=lambda row: (abs(row["clock_us"] - at), row["start_us"], row["round_id"]))


def bounds(query, ref):
    target = ref["clock_us"] if ref else clock_us(query.at)
    if query.mode == "chronological":
        return 0, DAY, None
    if query.mode == "window":
        return clock_us(query.at), clock_us(query.end) if query.end else DAY, None
    tolerance = query.tolerance * SECOND
    return max(0, target - tolerance), min(DAY, target + tolerance + 1), target


def sort_value(order, entry):
    item = entry["round"]
    delta = entry["difference_us"] or 0
    return {"match": abs(delta), "closest": abs(delta), "date": item["start_us"],
            "newest": -item["start_us"], "difference": delta, "id": int(item["round_id"][5:]),
            "highest": -item["multiplier"], "lowest": item["multiplier"],
            "multiplier": item["multiplier"]}[order]


def _date_records(db, query, ref, days):
    lower, upper, target = bounds(query, ref)
    if query.mode == "score":
        if ref:
            yield {"date": ref["date"], "round": ref, "difference_us": 0, "status": "Reference round"}
        else:
            # Use the literal clock target on the reference date as well as comparison dates.
            days = (query.reference_date, *days)
    for day in days:
        items, state, excluded = db.read(day, lower, upper, query.identifier)
        rows = []
        for item in items:
            if not lower <= item["clock_us"] < upper:
                continue
            score = item["multiplier"]
            if ((query.minimum is not None and score < query.minimum)
                    or (query.maximum is not None and score > query.maximum)):
                continue
            delta = item["clock_us"] - target if target is not None else None
            rows.append({"date": day.isoformat(), "round": item, "difference_us": delta,
                         "status": "Exact match" if delta == 0 else "Within tolerance" if delta is not None else "Observed"})
        if not rows:
            yield {"date": day.isoformat(), "round": None, "difference_us": None, "status": state, "excluded": excluded}
            continue
        if query.mode == "score" and query.order != "match":
            yield from rows
            continue

        def order(row):
            item = row["round"]
            return sort_value(query.order, row), item["start_us"], item["round_id"]
        yield from sorted(rows, key=order)


def records(db, query, ref, days, *, take=None):
    entries = _date_records(db, query, ref, days)
    # Preserve the original reference-first, date-grouped order for existing clients.
    if query.mode != "score" or query.order == "match":
        yield from entries
        return

    def key(entry):
        item = entry["round"]
        day = date.fromisoformat(entry["date"]).toordinal()
        if query.order in ("date", "newest"):
            return (day if query.order == "date" else -day, abs(entry["difference_us"] or 0),
                    item["start_us"] if item else 0)
        if not item:
            return (True, 0, -day)
        return (False, sort_value(query.order, entry), -day, item["start_us"], item["round_id"])

    # Order before slicing. Bound working memory for paged, multi-date searches.
    yield from (nsmallest(take, entries, key=key) if take is not None else sorted(entries, key=key))


def selections(db, query):
    query.validate()
    if query.reference_date > db.today:
        raise ValueError("Choose a reference date on or before today in Istanbul.")
    days = db.dates(query)
    if not days:
        detail = " different from the reference date" if query.mode in ("score", "reference") else ""
        raise ValueError(f"Select at least one comparison date{detail} matching the date filters.")
    db.protect(boundary(min(db.today, max(query.reference_date, *days)) + timedelta(days=1)))
    ref = reference(db, query)
    lower, upper, target = bounds(query, ref)
    metadata = {"method": VERSION, "timezone": "Europe/Istanbul", "development_cutoff_exclusive": utc_text(STOP),
                "as_of": utc_text(db.as_of), "reserve_frontier": utc_text(db.frontier) if db.frontier else None,
                "mode": query.mode, "order": query.order,
                "tolerance_seconds": query.tolerance,
                "reference_date": query.reference_date.isoformat(), "comparison_dates": [day.isoformat() for day in days],
                "clock_start_us": lower, "clock_end_exclusive_us": upper, "target_clock_us": target,
                "round_id_filter": query.identifier, "minimum": query.minimum, "maximum": query.maximum,
                "weekday": query.weekday}
    return ref, days, metadata


def ordered_dates(query, days):
    return reversed(days) if query.mode == "score" or query.order == "newest" else days


def matching_query(query):
    if query.mode == "score":
        # The selected ID identifies the reference only. Compare every qualifying start on each date.
        return replace(query, identifier="", minimum=None, maximum=None, weekday=None, order=query.score_order)
    return query


def compare(path, query, offset=0, limit=50, *, as_of=None, cancel=None):
    from itertools import islice
    query = matching_query(query)
    with capture(path, as_of, cancel) as db:
        ref, days, metadata = selections(db, query)
        stop = offset + limit + 1
        entries = records(db, query, ref, ordered_dates(query, days), take=stop)
        page = list(islice(entries, offset, stop))
        metadata["excluded"] = dict(db.excluded)
        metadata["protected_dates"] = sorted(db.protected_days)
        metadata["protected_sessions"] = len(db.sessions)
        for entry in page:
            delta = entry["difference_us"]
            entry["absolute_difference_us"] = abs(delta) if delta is not None else None
    return {"reference": ref, "selection": metadata, "rows": page[:limit],
            "next": offset + limit if len(page) > limit else None, "limitations": LIMITS}


def browse(path, day, *, at=None, identifier="", offset=0, limit=50, as_of=None, cancel=None):
    if not MIN_DATE <= day < MAX_DATE or identifier and not IDENTIFIER.fullmatch(identifier):
        raise ValueError("Choose a valid Istanbul date and round ID.")
    with capture(path, as_of, cancel) as db:
        result, status, excluded = db.read(day, identifier=identifier)
        target = clock_us(at) if at else None
        result.sort(key=lambda row: (abs(row["clock_us"] - target) if target is not None else 0,
                                     row["start_us"], row["round_id"]))
        return {"items": result[offset:offset + limit], "total": len(result), "next": offset + limit if
                offset + limit < len(result) else None, "as_of": utc_text(db.as_of), "status": status,
                "excluded": excluded}


def seconds(value):
    return None if value is None else str(Decimal(value) / SECOND)


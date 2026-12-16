"""Exact lookup of original round rows, including separate capture sessions."""

from collections import Counter
from datetime import timedelta
import json
import re

from .captured_clock_comparison import RECEIPT_TIME
from .feed_rounds import HISTORY, LIVE, round_id
from .istanbul import ISTANBUL
from .research_control import check_cancelled
from .research_data import receipt_instant, utc_text
from .round_projection import annotate, legacy_crash_receipt
from .round_comparison import MAX_DATE, MIN_DATE, STOP, boundary, capture, clock_us, local_time

SORTS = (("Round ID", "id"), ("Date · newest", "newest"), ("Date · oldest", "date"),
         ("Start time of day", "time"), ("Final score · highest", "score"))
NOTE = ("Each row is an original SQLite record. Multiple captures of an ID are separate records. "
        "Untimed records have no calendar date. Protected research cohorts are excluded.")
GAME_ID = re.compile(r"(?:feed-)?[1-9][0-9]{0,15}")

HISTORY_RECEIPT = """
(SELECT min(receipt_instant(m.observed))
 FROM round_events e
 JOIN raw_messages m ON m.id=e.message_id AND m.session_id=e.session_id AND m.direction='incoming'
 JOIN parsed_events p ON p.message_id=m.id AND p.protocol='signalr-json' AND p.target='OnRegistration'
 JOIN json_each(CASE WHEN json_valid(p.body) THEN p.body ELSE '{}' END,'$.arguments[0].fs') item
 WHERE e.session_id=r.session_id AND e.round_id=r.round_id
   AND CASE WHEN item.type='object' THEN
       json_type(item.value,'$.l')='integer'
       AND r.round_id='feed-' || json_extract(item.value,'$.l')
       AND json_type(item.value,'$.f') IN ('integer','real')
       AND json_extract(item.value,'$.f')=r.multiplier END)
"""

# Keep outcomes inside SQLite until a permitted session and a matching outcome receipt are proven.
# An untimed copy seen later is safe only when it repeats an outcome already inside that same scope.
LOOKUP = f"""
WITH candidates AS MATERIALIZED (
    SELECT r.*,
           receipt_instant(r.started) AS start_us, receipt_instant(r.crashed) AS stop_us,
           receipt_instant(r.first_seen) AS first_us, receipt_instant(s.started) AS session_us,
           CASE WHEN r.evidence=:history THEN {HISTORY_RECEIPT} ELSE {legacy_crash_receipt(RECEIPT_TIME)} END AS result_us
    FROM capture_rounds r JOIN capture_sessions s ON s.id=r.session_id
    WHERE r.round_id IN (SELECT value FROM json_each(:ids))
      AND s.source='live' AND r.evidence IN (:live,:history)
      AND (r.multiplier IS NULL OR (typeof(r.multiplier) IN ('integer','real') AND r.multiplier>=1 AND r.multiplier<10000000))
      AND receipt_instant(r.first_seen)<:as_of
      AND (receipt_instant(s.started)<:cutoff OR
           (receipt_instant(s.started)>:frontier AND r.session_id NOT IN (SELECT value FROM json_each(:sealed))))
), permitted AS MATERIALIZED (
    SELECT * FROM candidates
    WHERE (multiplier IS NULL OR (result_us IS NOT NULL AND result_us<:as_of))
      AND ((session_us<:cutoff AND first_us<:cutoff
            AND (start_us IS NULL OR start_us<:cutoff) AND (stop_us IS NULL OR stop_us<:cutoff)
            AND (multiplier IS NULL OR result_us<:cutoff))
        OR (session_us>:frontier AND first_us>:frontier
            AND coalesce(start_us,stop_us)>:frontier AND (stop_us IS NULL OR stop_us>:frontier)
            AND (multiplier IS NULL OR result_us>coalesce(start_us,stop_us))))
)
SELECT * FROM permitted
UNION ALL
SELECT copy.* FROM candidates copy
WHERE copy.session_us>:frontier AND copy.first_us>:frontier AND copy.evidence=:history
  AND copy.start_us IS NULL AND copy.stop_us IS NULL AND copy.result_us>:frontier AND copy.result_us<:as_of
  AND EXISTS (SELECT 1 FROM permitted known WHERE known.round_id=copy.round_id AND known.multiplier=copy.multiplier)
"""


def identifiers(value):
    keys = tuple(dict.fromkeys(re.split(r"[\s,;]+", value.strip()))) if value.strip() else ()
    if not keys or len(keys) > 100:
        raise ValueError("Enter between 1 and 100 exact Round IDs.")
    if any(not GAME_ID.fullmatch(key) or round_id(int(key.removeprefix("feed-"))) is None for key in keys):
        raise ValueError("Enter original numeric IDs or stored IDs such as feed-81000001.")
    return tuple(dict.fromkeys(key if key.startswith("feed-") else "feed-" + key for key in keys))


def display(source):
    instant = receipt_instant(source)
    if instant is None:
        return None
    local = local_time(instant, ISTANBUL)
    precision = "microseconds" if local.microsecond % 1000 else "milliseconds" if "." in source else "seconds"
    return local.isoformat(timespec=precision)


def lookup(path, value, first=None, last=None, order="id", offset=0, limit=50, *, as_of=None, cancel=None):
    keys = identifiers(value)
    if order not in {key for _, key in SORTS}:
        raise ValueError("Choose a supported sort order.")
    if (first is None) != (last is None) or first is not None and not MIN_DATE <= first <= last < MAX_DATE:
        raise ValueError("Choose an increasing Istanbul date range, or search all dates.")
    if offset < 0 or not 1 <= limit <= 100:
        raise ValueError("Choose a valid result page.")
    with capture(path, as_of, cancel) as db:
        if last is None or boundary(last + timedelta(days=1)) > STOP:
            db.protect(db.as_of)
        params = {"ids": json.dumps(keys), "sealed": json.dumps(db.sessions), "as_of": db.as_of,
                  "cutoff": STOP, "frontier": db.frontier, "history": HISTORY, "live": LIVE}
        records = []
        for index, row in enumerate(db.db.execute(LOOKUP, params)):
            if index % 128 == 0:
                check_cancelled(cancel)
            start, stop = display(row["started"]), display(row["crashed"])
            day = (start or stop or "")[:10] or None
            if first is not None and (day is None or not first.isoformat() <= day <= last.isoformat()):
                continue
            records.append({
                "round_id": row["round_id"], "session_id": row["session_id"], "date": day,
                "occurrence_id": row["occurrence_id"], "source_connection": row["source_connection"],
                "observation_status": annotate(row), "start_receipt": row["start_received"],
                "date_basis": "Start event" if start else "Stop event" if stop else "Unavailable",
                "start": start, "stop": stop, "multiplier": row["multiplier"],
                "start_original": row["started"], "stop_original": row["crashed"],
                "first_seen_original": row["first_seen"],
                "result_receipt": utc_text(row["result_us"]) if row["result_us"] is not None else None,
                "evidence": row["evidence"],
            })
        snapshot = utc_text(db.as_of)

    counts = Counter(row["round_id"] for row in records)
    dates = {}
    signatures = Counter((row["round_id"], row["start"], row["stop"], row["multiplier"]) for row in records
                         if row["start"] is not None and row["stop"] is not None and row["multiplier"] is not None)
    for row in records:
        key = row["round_id"]
        if row["date"] is not None:
            dates.setdefault(key, set()).add(row["date"])
        row["repeated_capture"] = (row["observation_status"] == "duplicate_capture"
                                   or signatures[(key, row["start"], row["stop"], row["multiplier"])] > 1)
        if counts[key] > 1 and row["observation_status"] == "incomplete":
            row["observation_status"] = "ambiguous_incomplete"

    def ordering(row):
        instant = receipt_instant(row["start"] or row["stop"])
        number = int(row["round_id"].removeprefix("feed-"))
        value = row["multiplier"]
        primary = {
            "id": (False, number),
            "newest": (instant is None, -(instant or 0)),
            "date": (instant is None, instant or 0),
            "time": (row["start"] is None, clock_us(local_time(instant, ISTANBUL)) if row["start"] else 0),
            "score": (value is None, -(value or 0)),
        }[order]
        return primary, number, instant is None, instant or 0, row["session_id"], row["occurrence_id"]

    records.sort(key=ordering)
    check_cancelled(cancel)
    return {"rows": records[offset:offset + limit], "total": len(records),
            "next": offset + limit if offset + limit < len(records) else None, "as_of": snapshot,
            "ids": [{"round_id": key, "records": counts[key], "dates": sorted(dates.get(key, ()))} for key in keys],
            "limitations": NOTE}


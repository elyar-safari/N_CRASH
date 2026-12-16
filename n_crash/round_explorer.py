"""Paged read-only history based only on corroborated game-event starts."""

from datetime import datetime, timedelta
import json
from math import isfinite
import re

from .captured_clock_comparison import DAY, RECEIPT_TIME
from .feed_rounds import HISTORY, LIVE, MATCHING_CRASH_CONTEXT
from .istanbul import ISTANBUL
from .research_control import check_cancelled
from .research_data import microseconds, receipt_instant, utc_text
from .round_comparison import STOP, capture, clock_us, local_time
from .round_id_history import display, identifiers
from .round_projection import annotate, legacy_crash_receipt

PAGE = 50
SORTS = ("id", "date", "start", "stop", "duration", "score")
QUICK = {"15m": "Last 15 minutes", "1h": "Last hour", "3h": "Last 3 hours", "today": "Today",
         "yesterday": "Yesterday", "24h": "Last 24 hours", "7d": "Last 7 days"}
DURATIONS = {"15m": timedelta(minutes=15), "1h": timedelta(hours=1), "3h": timedelta(hours=3),
             "24h": timedelta(days=1), "7d": timedelta(days=7)}
NOTE = "Istanbul start time · inclusive start, exclusive end · protected cohorts excluded."
LOCAL_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?")
START_RECEIPT = """
(SELECT min(receipt_instant(m.observed))
 FROM round_events e
 CROSS JOIN raw_messages m ON m.id=e.message_id
 CROSS JOIN parsed_events p ON p.message_id=m.id
 WHERE e.session_id=r.session_id AND e.round_id=r.round_id AND m.session_id=r.session_id
 AND m.direction='incoming' AND p.protocol='signalr-json' AND p.target='OnStart'
 AND CASE WHEN json_valid(p.body) THEN json_type(p.body,'$.arguments[0].l')='integer'
      AND r.round_id='feed-'||json_extract(p.body,'$.arguments[0].l')
      AND json_type(p.body,'$.arguments[0].ts')='integer'
      AND json_extract(p.body,'$.arguments[0].ts')*1000=receipt_instant(r.started) END)
"""
STOP_LINK = f"""EXISTS (SELECT 1 {MATCHING_CRASH_CONTEXT}
    AND CASE WHEN json_valid(p.body) THEN json_type(p.body,'$.arguments[0].l')='integer'
      AND r.round_id='feed-'||json_extract(p.body,'$.arguments[0].l')
      AND json_type(p.body,'$.arguments[0].ts')='integer'
      AND json_extract(p.body,'$.arguments[0].ts')*1000=receipt_instant(r.crashed)
      AND json_type(p.body,'$.arguments[0].f') IN ('integer','real')
      AND json_extract(p.body,'$.arguments[0].f')=r.multiplier
      AND receipt_instant(m.observed)>=receipt_instant(r.crashed)
      AND receipt_instant(m.observed)<:as_of END)"""
SORT_SQL = {"id": "numeric_id", "date": "report_date", "start": "started_us", "stop": "stop_us",
            "duration": "stop_us-started_us", "score": "multiplier"}


def parse_local(value):
    if not LOCAL_STAMP.fullmatch(value or ""):
        raise ValueError("Enter both Istanbul dates and clock times.")
    try:
        return datetime.fromisoformat(value).replace(tzinfo=ISTANBUL)
    except ValueError:
        raise ValueError("Choose valid Istanbul dates and clock times.") from None


def window(start, end, quick, as_of):
    now = local_time(as_of, ISTANBUL)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if quick in DURATIONS:
        return now - DURATIONS[quick], now
    if quick == "today":
        return midnight, midnight + timedelta(days=1)
    if quick == "yesterday":
        return midnight - timedelta(days=1), midnight
    if quick:
        raise ValueError("Choose a supported time-window shortcut.")
    first, last = parse_local(start), parse_local(end)
    if first >= last:
        raise ValueError("The end must follow the start. Use the next date for a window crossing midnight.")
    return first, last


def local_day(instant):
    return local_time(instant, ISTANBUL).date().isoformat() if instant is not None else None


def history(path, *, start="", end="", quick="", identifier="", partial=False, minimum=None, maximum=None,
            id_state="all", order="start", descending=True, page=0, limit=PAGE, as_of=None, cancel=None):
    identifier = identifier.strip()
    if identifier:
        if partial:
            if not re.fullmatch(r"[a-zA-Z0-9-]{1,21}", identifier):
                raise ValueError("Use only letters, numbers and hyphens for a partial ID.")
            identifier = identifier.lower()
        else:
            keys = identifiers(identifier)
            if len(keys) != 1:
                raise ValueError("Enter one original Round ID in this filter.")
            identifier = keys[0]
    if any(not isfinite(value) or value < 1 for value in (minimum,maximum) if value is not None) or (
            minimum is not None and maximum is not None and minimum > maximum):
        raise ValueError("Enter an increasing finite multiplier range of at least 1.")
    if order not in SORTS or id_state not in ("all", "missing", "duplicate") or page < 0 or not 1 <= limit <= 100:
        raise ValueError("Choose supported sorting and paging options.")
    with capture(path, as_of, cancel) as snap:
        first, last = window(start, end, quick, snap.as_of)
        lo, hi = (microseconds(value.isoformat()) for value in (first, last))
        if hi > STOP:
            snap.protect(min(snap.as_of, hi))
        snap.db.create_function("istanbul_date", 1, local_day, deterministic=True)
        params = {"lo": lo, "hi": hi, "lower_bound": utc_text(lo-DAY)[:19], "upper_bound": utc_text(hi+DAY),
                  "as_of": snap.as_of, "stop": STOP, "frontier": snap.frontier, "sealed": json.dumps(snap.sessions),
                  "history": HISTORY, "live": LIVE, "id": identifier, "min": minimum, "max": maximum,
                  "page": page * limit, "limit": limit+1}
        filter_id = ("AND instr(r.round_id,:id)>0" if partial else "AND r.round_id=:id") if identifier else ""
        duplicate = """
            EXISTS (SELECT 1 FROM capture_rounds other JOIN capture_sessions c ON c.id=other.session_id
                WHERE other.round_id=r.round_id AND other.occurrence_id<>r.occurrence_id AND c.source='live'
                  AND receipt_instant(other.first_seen)<:as_of
                  AND ((receipt_instant(c.started)<:stop AND receipt_instant(other.first_seen)<:stop)
                       OR (receipt_instant(c.started)>:frontier
                           AND other.session_id NOT IN (SELECT value FROM json_each(:sealed)))))
        """
        filter_state = {"all": "", "missing": "AND (r.round_id IS NULL OR trim(r.round_id)='')",
                        "duplicate": "AND " + duplicate}[id_state]
        direction = "DESC" if descending else "ASC"
        # Indexed lexical window bounds are conservative. The stored game clock decides exact inclusion.
        query = f"""
            WITH candidates AS MATERIALIZED (
                SELECT r.*,
                       receipt_instant(r.started) AS started_us, receipt_instant(r.crashed) AS crashed_us,
                       receipt_instant(s.started) AS session_us,
                       CASE WHEN r.canonical=1 THEN receipt_instant(r.start_received) ELSE {START_RECEIPT} END AS start_receipt,
                       {legacy_crash_receipt(RECEIPT_TIME)} AS result_receipt,
                       CASE WHEN r.canonical=1 THEN r.crash_received IS NOT NULL ELSE {STOP_LINK} END AS has_stop
                FROM capture_rounds r JOIN capture_sessions s ON s.id=r.session_id
                WHERE s.source='live' AND r.evidence IN (:live,:history)
                  AND r.started>=:lower_bound AND r.started<:upper_bound
                  AND receipt_instant(r.started)>=:lo AND receipt_instant(r.started)<:hi
                  AND receipt_instant(r.started)<:as_of
                  AND (receipt_instant(s.started)<:stop AND receipt_instant(r.started)<:stop
                       OR (receipt_instant(s.started)>:frontier AND receipt_instant(r.started)>:frontier
                         AND r.session_id NOT IN (SELECT value FROM json_each(:sealed))))
                  AND (:min IS NULL OR r.multiplier>=:min) AND (:max IS NULL OR r.multiplier<=:max)
                  {filter_id} {filter_state}
            ), permitted AS (
                SELECT *, CASE WHEN has_stop AND crashed_us>=started_us AND crashed_us<:as_of THEN crashed_us END AS stop_us,
                       CAST(substr(round_id,6) AS INTEGER) AS numeric_id, istanbul_date(started_us) AS report_date
                FROM candidates
                WHERE start_receipt IS NOT NULL AND start_receipt<:as_of
                  AND (multiplier IS NULL OR (started_us<=result_receipt AND result_receipt<:as_of))
                  AND (session_us>=:stop OR (start_receipt<:stop
                       AND (crashed_us IS NULL OR crashed_us<:stop) AND (multiplier IS NULL OR result_receipt<:stop)))
            )
        """
        rows = snap.db.execute(query + f"""
            SELECT r.*, {duplicate} AS repeated_id FROM permitted r
            ORDER BY {SORT_SQL[order]} {direction} NULLS LAST,
                     started_us {direction}, round_id, session_id, occurrence_id LIMIT :limit OFFSET :page
            """, params).fetchall()
        snapshot = utc_text(snap.as_of)
        protected = min(hi, snap.as_of) > STOP and (snap.frontier is None or lo <= snap.frontier)
        reason = ""
        if not rows:
            if lo >= snap.as_of:
                reason = "Unavailable · the window starts after the capture snapshot."
            elif protected and lo >= STOP and (snap.frontier is None or hi <= snap.frontier):
                reason = "Unavailable · protected research window."
            elif page:
                reason = "No further records on this page."
            elif snap.db.execute(query + "SELECT EXISTS(SELECT 1 FROM candidates)", params).fetchone()[0]:
                reason = "Excluded · no eligible rounds with verified event evidence."
            else:
                reason = "No Match · no recorded starts satisfy these filters."
    check_cancelled(cancel)
    results = [{"round_id": row["round_id"], "date": row["report_date"], "start": display(row["started"]),
                "stop": display(row["crashed"]) if row["stop_us"] is not None else None,
                "duration_us": row["stop_us"] - row["started_us"] if row["stop_us"] is not None else None,
                "repeated_id": bool(row["repeated_id"]), "occurrence_id": row["occurrence_id"],
                "observation_status": annotate(row), "source_connection": row["source_connection"],
                "multiplier": row["multiplier"], "session_id": row["session_id"], "evidence": row["evidence"],
                "start_original": row["started"], "stop_original": row["crashed"] if row["stop_us"] is not None else None,
                "start_receipt": utc_text(row["start_receipt"]),
                "result_receipt": utc_text(row["result_receipt"]) if row["result_receipt"] is not None else None,
                "first_seen_original": row["first_seen"]} for row in rows[:limit]]
    return {"rows": results, "as_of": snapshot, "first": first.replace(tzinfo=None).isoformat(),
            "last": last.replace(tzinfo=None).isoformat(), "page": page,
            "next": page+1 if len(rows) > limit else None, "limitations": NOTE,
            "empty_reason": reason, "protected_window": protected, "protected_sessions": len(snap.sessions),
            "repeated_ids_on_page": sum(row["repeated_id"] for row in results)}


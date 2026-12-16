from datetime import datetime, timezone
import json

from . import occurrences

HISTORY = "Game feed registration history"
LIVE = "Game feed crash result"
STAGE_WINDOW_US = 20_000_000
STAGE_RECEIPT = """
    EXISTS (SELECT 1 FROM raw_messages m JOIN parsed_events p ON p.message_id=m.id
        WHERE m.id=s.message_id AND m.session_id=s.session_id AND m.direction='incoming'
          AND m.observed=s.observed AND p.protocol='signalr-json' AND p.target='OnStage'
          AND CASE WHEN json_valid(p.body) THEN
              json_type(p.body,'$.arguments[0].l')='integer'
              AND json_extract(p.body,'$.arguments[0].l') BETWEEN 1 AND 9007199254740991
              AND s.round_id='feed-' || json_extract(p.body,'$.arguments[0].l') END)
"""
MATCHING_CRASH_CONTEXT = """
     FROM round_events e
     CROSS JOIN raw_messages m ON m.id=e.message_id
     CROSS JOIN parsed_events p ON p.message_id=m.id
     WHERE e.session_id=r.session_id AND e.round_id=r.round_id
       AND m.session_id=r.session_id AND m.direction='incoming'
       AND p.protocol='signalr-json' AND p.target='OnCrash'
"""
MATCHING_CRASH_RECEIPTS = MATCHING_CRASH_CONTEXT + " AND matches_crash(p.body,r.round_id,r.multiplier)"
CRASH_RECEIPT = f"(SELECT min(m.observed) {MATCHING_CRASH_RECEIPTS})"


def round_id(value):
    return value if type(value) is int and 0 < value < 2**53 else None


def multiplier(value):
    return value if type(value) in (int, float) and 1 <= value < 10_000_000 else None


def matches_crash(body, identifier, score):
    """Use the capture parser's numeric conversion for exact score identity."""
    if score is None:
        return False
    try:
        arguments = json.loads(body)["arguments"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return False
    if not isinstance(arguments, list) or not arguments:
        return False
    record = arguments[0]
    if not isinstance(record, dict):
        return False
    number = round_id(record.get("l"))
    return number is not None and f"feed-{number}" == identifier and multiplier(record.get("f")) == score


def server_time(value):
    if type(value) is not int or not 946684800000 <= value < 4102444800000:
        return None
    return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec="microseconds")


def round_fields(record):
    name = record["target"]
    if name == "OnRegistration":
        rows = record.get("fs")
        if isinstance(rows, list):
            history = [
                {"l": row["l"], "f": row["f"]}
                for row in rows[:32] if isinstance(row, dict)
                and round_id(row.get("l")) is not None and multiplier(row.get("f")) is not None
            ]
            return {"fs": history}
    if name in ("OnStage", "OnStart", "OnCrash"):
        result = {}
        if round_id(record.get("l")) is not None:
            result["l"] = record["l"]
        if server_time(record.get("ts")) is not None:
            result["ts"] = record["ts"]
        if name == "OnCrash" and multiplier(record.get("f")) is not None:
            result["f"] = record["f"]
        return result
    return {}


PROJECT_ORIGINAL = object()


def store_round_event(db, session, message, observed, name, fields, *, project=PROJECT_ORIGINAL,
                      deferred_scores=None):
    key, status = None, "accepted"
    lifecycle = name in ("OnStage", "OnStart", "OnCrash") and "l" in fields
    if lifecycle:
        key, status = occurrences.record(db, session, message, observed, name, fields,
                                         deferred_scores=deferred_scores)
        if status in ("duplicate", "quarantined", "ignored"):
            # Historical readers verify all linked original evidence, including contradictions.
            provider_id = f"feed-{fields['l']}"
            if status == "quarantined" and db.execute(
                "SELECT 1 FROM rounds WHERE session_id=? AND round_id=?", (session, provider_id)
            ).fetchone():
                link(db, session, provider_id, message)
            return key, status
        # The old (session, provider ID) projection cannot store a reused ID in that session.
        prior = db.execute("""SELECT 1 FROM round_occurrences current JOIN round_occurrences first
            ON first.session_id=current.session_id AND first.provider_id=current.provider_id
            AND first.anchor_message<current.anchor_message
            WHERE current.id=? AND (first.start_ms IS NOT NULL OR first.score IS NOT NULL)
            LIMIT 1""", (key,)).fetchone()
        if prior:
            return key, status
    if project is PROJECT_ORIGINAL:
        project = fields
    if project is not None:
        project_round_event(db, session, message, observed, name, project)
    return key, status


def project_round_event(db, session, message, observed, name, fields):
    if name == "OnStage" and "l" in fields:
        db.execute("""INSERT INTO round_stages VALUES (?,?,?,?,?)
            ON CONFLICT(session_id,round_id) DO NOTHING""",
                   (session, f"feed-{fields['l']}", message, observed, server_time(fields.get("ts"))))
        return
    if name == "OnRegistration":
        for row in sorted(fields.get("fs", ()), key=lambda row: row["l"]):
            key = f"feed-{row['l']}"
            db.execute(
                """INSERT INTO rounds(session_id,round_id,first_seen,multiplier,evidence)
                   VALUES (?,?,?,?,?) ON CONFLICT(session_id,round_id) DO UPDATE SET
                   multiplier=excluded.multiplier,evidence=excluded.evidence
                   WHERE rounds.multiplier IS NULL""",
                (session, key, observed, row["f"], HISTORY),
            )
            link(db, session, key, message)
        return
    if name not in ("OnStart", "OnCrash") or "l" not in fields:
        return
    key = f"feed-{fields['l']}"
    event_time = server_time(fields.get("ts"))
    if name == "OnStart" and event_time:
        db.execute(
            """INSERT INTO rounds(session_id,round_id,first_seen,started,evidence)
               VALUES (?,?,?,?,?)
               ON CONFLICT(session_id,round_id) DO UPDATE SET started=excluded.started
               WHERE rounds.started IS NULL
                 AND (rounds.crashed IS NULL OR excluded.started<=rounds.crashed)""",
            (session, key, observed, event_time, LIVE),
        )
    elif name == "OnCrash" and "f" in fields:
        db.execute(
            """INSERT INTO rounds(session_id,round_id,first_seen,crashed,multiplier,evidence)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(session_id,round_id) DO UPDATE SET
                 crashed=COALESCE(rounds.crashed,excluded.crashed),
                 multiplier=excluded.multiplier, evidence=excluded.evidence,
                 started=CASE WHEN rounds.started>excluded.crashed THEN NULL ELSE rounds.started END
               WHERE rounds.multiplier IS NULL OR rounds.evidence=? OR rounds.multiplier=excluded.multiplier""",
            (session, key, observed, event_time, fields["f"], LIVE, HISTORY),
        )
    else:
        return
    link(db, session, key, message)


def link(db, session, key, message):
    db.execute("INSERT OR IGNORE INTO round_events VALUES (?,?,?)", (session, key, message))


def store_cdp_rounds(db, session, message, observed):
    """Project accepted incoming SignalR records into the shared round store."""
    changed = False
    for row in db.execute(
        """SELECT target,body FROM parsed_events WHERE message_id=? AND protocol='signalr-json'
           AND target IN ('OnRegistration','OnStage','OnStart','OnCrash') ORDER BY ordinal""",
        (message,),
    ).fetchall():
        arguments = json.loads(row["body"]).get("arguments")
        if isinstance(arguments, list) and arguments and isinstance(arguments[0], dict):
            target = row["target"]
            fields = round_fields({**arguments[0], "target": target})
            store_round_event(db, session, message, observed, target, fields)
            changed |= target in ("OnStage", "OnStart", "OnCrash") and "l" in fields
    return changed


def recent_lifecycle(db, limit=30):
    return [dict(row) for row in db.execute("""
        WITH round_keys AS (
            SELECT session_id,round_id FROM rounds WHERE round_id GLOB 'feed-[0-9]*'
            ORDER BY first_seen DESC LIMIT ?
        ), stage_keys AS (
            SELECT session_id,round_id FROM round_stages ORDER BY observed DESC LIMIT ?
        ), keys AS (
            SELECT * FROM round_keys UNION SELECT * FROM stage_keys
        )
        SELECT k.session_id,k.round_id,s.observed AS stage_received,s.server_time AS stage_server_time,
            r.started,r.crashed,r.multiplier,r.betting_open,r.betting_closed,r.settled,
            CASE WHEN r.settled IS NOT NULL THEN 'settled'
                 WHEN r.crashed IS NOT NULL THEN 'crash observed'
                 WHEN r.evidence=? AND r.multiplier IS NOT NULL THEN 'result recovered'
                 WHEN r.started IS NOT NULL THEN 'started'
                 WHEN r.multiplier IS NOT NULL THEN 'result without timing'
                 WHEN s.observed IS NOT NULL THEN 'stage observed'
                 ELSE 'unclassified' END AS state
        FROM keys k LEFT JOIN rounds r USING(session_id,round_id)
                    LEFT JOIN round_stages s USING(session_id,round_id)
        ORDER BY coalesce(max(s.observed,r.first_seen),s.observed,r.first_seen) DESC LIMIT ?""",
        (limit, limit, HISTORY, limit),
    )]

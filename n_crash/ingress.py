"""Additive capture receipts for normalization and quarantine decisions."""

from datetime import datetime, timezone
import json
import sqlite3


VERSION = "ingress-normalization-1"
TABLE = "ingress_normalization"
SOURCES = ("storage", "chrome_relay", "browser_cdp")
EVENT_REASONS = frozenset(("parsed_json", "redacted_json", "malformed_withheld", "malformed_retained",
                          "binary_withheld", "binary_retained", "scope_withheld", "oversize_withheld",
                          "opaque_withheld", "empty_projection_withheld", "invalid_binary_encoding"))
PROJECTION_REASONS = frozenset(("projection_missing", "projection_not_list", "projection_invalid_record",
                                "projection_invalid_target", "projection_limit", "projected_fields", "metadata_only"))
WITHHELD = {
    "withheld by scope": "scope_withheld",
    "oversize withheld": "oversize_withheld",
    "opaque withheld": "opaque_withheld",
}
INSERT = """INSERT INTO ingress_normalization(
    version,source,session_id,sequence,message_id,observed_utc,timestamp_status,collector_clock,
    arrival_ns,disposition,reason,event_decisions,projection_decisions) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"""
SCOPED = """FROM ingress_normalization i WHERE i.observed_utc<?"""
SELECT = """SELECT i.*,CASE WHEN i.message_id IS NULL THEN NULL ELSE EXISTS (
    SELECT 1 FROM round_events r WHERE r.message_id=i.message_id) END AS message_has_round_link """ + SCOPED


def normalize_timestamp(value):
    if not isinstance(value, str) or len(value) > 64:
        return None, "invalid"
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            return None, "invalid"
        normalized = stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        return None, "invalid"
    return normalized, "canonical" if value == normalized else "normalized"


def append_receipt(db, *, source, session, sequence, message, observed_utc, timestamp_status, clock,
                   arrival_ns, disposition, reason, event_decisions=(), projection_decisions=()):
    projection = [{"source_ordinal": ordinal, "parsed_ordinal": parsed, "reason": decision, "count": count}
                  for ordinal, parsed, decision, count in projection_decisions if decision in PROJECTION_REASONS
                  and all(value is None or type(value) is int for value in (ordinal, parsed, count))]
    values = (VERSION, source if source in SOURCES else "storage", session if type(session) is int and 0 < session < 2**63 else None,
              sequence if type(sequence) is int and 0 < sequence < 2**53 else None, message,
              observed_utc, timestamp_status, clock, arrival_ns, disposition, reason,
              json.dumps(event_decisions, separators=(",", ":")), json.dumps(projection, separators=(",", ":")))
    try:
        db.execute(INSERT, values)
    except sqlite3.OperationalError as error:
        if str(error) != f"no such table: {TABLE}":
            raise
        # Keep schema 13 readable by rollback builds. Create the extension on the first write.
        db.execute("""CREATE TABLE IF NOT EXISTS ingress_normalization(
            id INTEGER PRIMARY KEY, version TEXT NOT NULL, source TEXT NOT NULL,
            session_id INTEGER, sequence INTEGER, message_id INTEGER REFERENCES raw_messages(id),
            observed_utc TEXT NOT NULL, timestamp_status TEXT NOT NULL, collector_clock TEXT NOT NULL,
            arrival_ns INTEGER NOT NULL, disposition TEXT NOT NULL, reason TEXT NOT NULL,
            event_decisions TEXT NOT NULL, projection_decisions TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS ingress_normalization_time ON ingress_normalization(observed_utc,id)")
        db.execute("CREATE INDEX IF NOT EXISTS ingress_round_events_message ON round_events(message_id)")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS ingress_normalization_accepted_message
            ON ingress_normalization(message_id) WHERE disposition='accepted'""")
        db.execute(INSERT, values)


def receipts_available(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone() is not None


def accepted_decision(db, message, ordinal):
    row = db.execute("""SELECT id,version,source,event_decisions FROM ingress_normalization
                        WHERE disposition='accepted' AND message_id=?""", (message,)).fetchone()
    if row is None:
        return None
    reasons = json.loads(row["event_decisions"])
    if not isinstance(reasons, list) or ordinal >= len(reasons):
        raise ValueError("The ingress receipt does not cover the original parsed event.")
    link = {"receipt_id": row["id"], "version": row["version"], "source": row["source"], "decision": reasons[ordinal]}
    if not valid_accepted_decision(link):
        raise ValueError("The original parsed event has an invalid normalization decision.")
    return link


def valid_accepted_decision(link):
    return (isinstance(link, dict) and set(link) == {"receipt_id", "version", "source", "decision"}
            and type(link["receipt_id"]) is int and link["receipt_id"] > 0
            and link["version"] == VERSION and link["source"] in SOURCES
            and isinstance(link["decision"], str) and link["decision"] in EVENT_REASONS)


def decoded_receipts(rows):
    for row in rows:
        values = dict(row)
        values["event_decisions"] = [{"parsed_ordinal": ordinal, "reason": reason}
                                     for ordinal, reason in enumerate(json.loads(values["event_decisions"]))]
        values["projection_decisions"] = json.loads(values["projection_decisions"])
        yield values


def receipt_report(db, cutoff, *, preview=100):
    if not receipts_available(db):
        return {"status": "legacy_receipts_unavailable", "attempts": 0, "preview": []}
    groups = [dict(row) for row in db.execute(
        "SELECT i.version,i.source,i.disposition,i.reason,count(*) AS attempts " + SCOPED +
        " GROUP BY i.version,i.source,i.disposition,i.reason ORDER BY i.version,i.source,i.disposition,i.reason", (cutoff,))]
    without_rounds = db.execute("""SELECT count(*) """ + SCOPED + """ AND i.disposition='accepted'
        AND json_array_length(i.event_decisions)>0
        AND NOT EXISTS(SELECT 1 FROM round_events r WHERE r.message_id=i.message_id)""", (cutoff,)).fetchone()[0]
    return {"status": "recorded", "attempts": sum(row["attempts"] for row in groups), "counts": groups,
            "parsed_messages_without_round_links": without_rounds,
            "legacy_policy": "Historical messages without a recorded attempt have unknown normalization provenance.",
            "preview": list(decoded_receipts(db.execute(SELECT + " ORDER BY i.id DESC LIMIT ?", (cutoff, preview))))}


def iter_receipts(db, cutoff):
    if receipts_available(db):
        yield from decoded_receipts(db.execute(SELECT + " ORDER BY i.id", (cutoff,)))

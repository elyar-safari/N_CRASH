"""Shared captured-round projection. Original observations and research joins stay intact."""

def event_time(column):
    # Take the UTC second and its fraction separately so SQLite never rounds a provider millisecond.
    return (f"(strftime('%Y-%m-%dT%H:%M:%S', {column}/1000, 'unixepoch') "
            f"|| printf('.%03d000+00:00', {column}%1000))")


LEGACY = """
SELECT r.rowid AS rowid, r.session_id,r.round_id,r.first_seen,r.betting_open,r.betting_closed,
       r.started,r.crashed,r.settled,r.multiplier,r.evidence,
       'legacy:' || json_array(r.session_id,r.round_id) AS occurrence_id,
       0 AS canonical, 0 AS quarantined, NULL AS duplicate_of,
       NULL AS source_connection,NULL AS start_received,NULL AS crash_received
FROM main.rounds r
"""

EXACT_MIRROR = f"""
SELECT 1 FROM main.round_occurrences o
WHERE o.session_id=r.session_id AND o.provider_id=r.round_id
  AND r.evidence='Game feed crash result'
  AND ((r.started IS NOT NULL AND r.started IS {event_time('o.start_ms')}
        AND EXISTS(SELECT 1 FROM main.round_events e
             WHERE e.session_id=r.session_id AND e.round_id=r.round_id AND e.message_id=o.start_message))
       OR (r.started IS {event_time('o.start_ms')} AND r.crashed IS {event_time('o.crash_ms')}
           AND r.multiplier IS o.score
           AND (r.started IS NOT NULL OR r.crashed IS NOT NULL OR r.multiplier IS NOT NULL)))
"""

CANONICAL = f"""
SELECT -o.rowid,o.session_id,o.provider_id,m.observed,NULL,NULL,
       {event_time('o.start_ms')},{event_time('o.crash_ms')},NULL,o.score,'Game feed crash result',
       o.id,1,o.quarantined,o.duplicate_of,o.connection,b.observed,o.crash_received
FROM main.round_occurrences o
JOIN main.raw_messages m ON m.id=o.anchor_message
LEFT JOIN main.raw_messages b ON b.id=o.start_message
"""

PROJECTION = f"{LEGACY} WHERE NOT EXISTS ({EXACT_MIRROR}) UNION ALL {CANONICAL}"

SCHEMA = (
    "CREATE VIEW capture_rounds AS " + PROJECTION,
    """CREATE INDEX occurrence_evidence_by_round ON round_occurrence_evidence(occurrence_id,phase,disposition)""",
)


def install_legacy_view(db):
    # Read historical copies without migrating them. New writable databases install the permanent view.
    if db.execute("SELECT 1 FROM main.sqlite_master WHERE name='capture_rounds'").fetchone():
        return
    if not db.execute("SELECT 1 FROM main.sqlite_master WHERE name='rounds'").fetchone():
        return
    ledger = db.execute("SELECT 1 FROM main.sqlite_master WHERE name='round_occurrences'").fetchone()
    db.execute("CREATE TEMP VIEW capture_rounds AS " + (PROJECTION if ledger else LEGACY))


def annotate(row):
    if row["quarantined"]:
        return "quarantined"
    if row["duplicate_of"]:
        return "duplicate_capture"
    if row["evidence"] == "Game feed registration history":
        return "registration_snapshot"
    if row["started"] is None or row["crashed"] is None:
        return "incomplete"
    return "occurrence" if row["canonical"] else "legacy_record"


def is_completed_sql(alias="r"):
    """Accepted ingestion, independent of provider IDs shared with another occurrence."""
    return f"{alias}.multiplier IS NOT NULL AND {alias}.quarantined=0 AND {alias}.duplicate_of IS NULL"


def legacy_crash_receipt(sql, alias="r"):
    return f"CASE WHEN {alias}.canonical=1 THEN receipt_instant({alias}.crash_received) ELSE {sql} END"


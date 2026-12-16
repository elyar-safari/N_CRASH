"""Capture-scoped round evidence and immutable prediction receipts."""

from hashlib import sha256
import json


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


SCHEMA = (
    """CREATE TABLE round_occurrences(
        id TEXT PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES capture_sessions(id),
        connection TEXT NOT NULL, provider_id TEXT NOT NULL, provider_round_id INTEGER NOT NULL,
        anchor_message INTEGER NOT NULL REFERENCES raw_messages(id),
        stage_message INTEGER REFERENCES raw_messages(id),
        stage_received TEXT, start_message INTEGER REFERENCES raw_messages(id),
        start_ms INTEGER, crash_ms INTEGER, score REAL,
        crash_received TEXT, quarantined INTEGER NOT NULL DEFAULT 0,
        duplicate_of TEXT REFERENCES round_occurrences(id),
        FOREIGN KEY(session_id,connection) REFERENCES connections(session_id,id)
    )""",
    """CREATE INDEX occurrences_by_feed ON round_occurrences(session_id,connection,provider_id,anchor_message DESC)""",
    """CREATE INDEX occurrences_quarantined ON round_occurrences(provider_id) WHERE quarantined=1""",
    """CREATE INDEX occurrences_by_provider_session ON round_occurrences(session_id,provider_id)""",
    """CREATE INDEX occurrences_by_provider_start ON round_occurrences(provider_id,start_ms)
        WHERE start_ms IS NOT NULL""",
    """CREATE INDEX occurrence_session_stages ON round_occurrences(session_id,stage_message DESC)
        WHERE stage_message IS NOT NULL""",
    """CREATE INDEX occurrences_by_stage ON round_occurrences(stage_received DESC) WHERE stage_received IS NOT NULL""",
    """CREATE TABLE round_occurrence_evidence(
        id INTEGER PRIMARY KEY, occurrence_id TEXT NOT NULL REFERENCES round_occurrences(id),
        message_id INTEGER NOT NULL REFERENCES raw_messages(id), phase TEXT NOT NULL,
        original_ms INTEGER, multiplier REAL, disposition TEXT NOT NULL, reason TEXT
    )""",
    """CREATE TABLE predictions(
        id TEXT PRIMARY KEY, occurrence_id TEXT REFERENCES round_occurrences(id),
        created TEXT NOT NULL, input_cutoff TEXT NOT NULL CHECK(input_cutoff <= created),
        family TEXT NOT NULL, model TEXT NOT NULL, model_version TEXT NOT NULL,
        method TEXT NOT NULL, input_sha256 TEXT NOT NULL, value TEXT NOT NULL CHECK(json_valid(value)),
        eligibility TEXT NOT NULL, scoring_status TEXT NOT NULL,
        UNIQUE(occurrence_id,family)
    )""",
    """CREATE TABLE prediction_scores(
        prediction_id TEXT PRIMARY KEY REFERENCES predictions(id),
        evidence_id INTEGER NOT NULL REFERENCES round_occurrence_evidence(id),
        scored TEXT NOT NULL, actual REAL NOT NULL
    )""",
    """CREATE TRIGGER predictions_no_replace BEFORE INSERT ON predictions
        WHEN EXISTS (SELECT 1 FROM predictions WHERE id=NEW.id OR
            (occurrence_id=NEW.occurrence_id AND family=NEW.family))
        BEGIN SELECT RAISE(ABORT,'immutable prediction'); END""",
    """CREATE TRIGGER prediction_scores_match_evidence BEFORE INSERT ON prediction_scores
        WHEN NOT EXISTS(SELECT 1 FROM predictions p JOIN round_occurrences o ON o.id=p.occurrence_id
            JOIN round_occurrence_evidence e ON e.occurrence_id=o.id
            WHERE p.id=NEW.prediction_id AND e.id=NEW.evidence_id AND o.quarantined=0
            AND o.duplicate_of IS NULL AND e.phase='OnCrash' AND e.disposition='accepted'
            AND o.crash_ms=e.original_ms AND e.multiplier=NEW.actual AND o.score=NEW.actual
            AND p.eligibility='requires verified pre-start timing')
        BEGIN SELECT RAISE(ABORT,'score evidence belongs to a different or unverified occurrence'); END""",
    """CREATE TRIGGER prediction_scores_no_replace BEFORE INSERT ON prediction_scores
        WHEN EXISTS (SELECT 1 FROM prediction_scores WHERE prediction_id=NEW.prediction_id)
        BEGIN SELECT RAISE(ABORT,'immutable prediction score'); END""",
    *(f"""CREATE TRIGGER {table}_no_{op.lower()} BEFORE {op} ON {table}
        BEGIN SELECT RAISE(ABORT,'append-only audit evidence'); END"""
      for table in ("predictions", "prediction_scores", "round_occurrence_evidence") for op in ("UPDATE", "DELETE")),
)


def occurrence(db, session, connection, provider):
    return db.execute("""SELECT * FROM round_occurrences
        WHERE session_id=? AND connection=? AND provider_id=? ORDER BY anchor_message DESC LIMIT 1""",
                      (session, connection, provider)).fetchone()


def record(db, session, message, received, phase, fields, *, deferred_scores=None):
    """Keep the original provider fields and separate uncertain evidence from complete lifecycles."""
    from .feed_rounds import server_time

    provider = f"feed-{fields['l']}"
    ts = fields.get("ts") if server_time(fields.get("ts")) else None
    score = fields.get("f") if phase == "OnCrash" else None
    if phase == "OnCrash" and score is None:
        return None, "ignored"
    connection = db.execute("SELECT connection FROM raw_messages WHERE id=? AND session_id=?",
                            (message, session)).fetchone()[0]
    row = occurrence(db, session, connection, provider)
    # After a completed occurrence, a strictly later provider start can establish a new occurrence.
    older = None
    if row and phase in ("OnStart", "OnCrash") and ts is not None:
        column = "start_ms" if phase == "OnStart" else "crash_ms"
        older = db.execute(f"""SELECT * FROM round_occurrences WHERE session_id=? AND connection=?
            AND provider_id=? AND {column}=? ORDER BY anchor_message DESC LIMIT 1""",
                           (session, connection, provider, ts)).fetchone()
    if older is not None:
        row = older
    elif (row and phase in ("OnStart", "OnStage") and row["crash_ms"] is not None
          and ts is not None and ts > row["crash_ms"]):
        row = None
    if row is None:
        key = digest(["provider-round-occurrence-1", session, connection, provider, message])
        db.execute("""INSERT INTO round_occurrences(id,session_id,connection,provider_id,provider_round_id,anchor_message)
            VALUES(?,?,?,?,?,?)""", (key, session, connection, provider, fields["l"], message))
        row = db.execute("SELECT * FROM round_occurrences WHERE id=?", (key,)).fetchone()
    key = row["id"]
    replay = (phase == "OnStage" and row["stage_message"] is not None or
              phase == "OnStart" and ts is not None and ts == row["start_ms"] or
              phase == "OnCrash" and score == row["score"] and (ts is None or ts == row["crash_ms"]))
    conflict = (
        phase == "OnStart" and ts is not None and
        (row["start_ms"] is not None and ts != row["start_ms"] or
         row["crash_ms"] is not None and ts > row["crash_ms"])
        or phase == "OnCrash" and
        (row["score"] is not None and score != row["score"] or
         row["crash_ms"] is not None and ts is not None and ts != row["crash_ms"] or
         row["start_ms"] is not None and ts is not None and ts < row["start_ms"])
    )
    disposition = ("quarantined" if conflict or row["quarantined"] else
                   "duplicate" if replay else "unverified" if ts is None and phase != "OnStage" else "accepted")
    reason = ("incompatible provider timing or score" if conflict else
              "occurrence already quarantined" if row["quarantined"] else
              "provider timestamp unavailable" if disposition == "unverified" else None)
    db.execute("""INSERT INTO round_occurrence_evidence(
        occurrence_id,message_id,phase,original_ms,multiplier,disposition,reason)
        VALUES(?,?,?,?,?,?,?)""", (key, message, phase, ts, score, disposition, reason))
    if conflict:
        db.execute("UPDATE round_occurrences SET quarantined=1 WHERE id=?", (key,))
    elif disposition in ("accepted", "unverified"):
        if phase == "OnStage":
            db.execute("UPDATE round_occurrences SET stage_message=?,stage_received=? WHERE id=?",
                       (message, received, key))
        elif phase == "OnStart":
            db.execute("UPDATE round_occurrences SET start_message=?,start_ms=coalesce(start_ms,?) WHERE id=?",
                       (message, ts, key))
        elif phase == "OnCrash":
            db.execute("UPDATE round_occurrences SET crash_ms=?,score=?,crash_received=? WHERE id=?",
                       (ts, score, received, key))
        classify_overlap(db, key)
        if deferred_scores is None:
            score_pending(db, key, received)
        else:
            deferred_scores.add(key)
    return key, disposition


def classify_overlap(db, key):
    """Require matching original provider anchors before classifying cross-stream replays."""
    row = db.execute("SELECT * FROM round_occurrences WHERE id=?", (key,)).fetchone()
    if row["start_ms"] is None or row["crash_ms"] is None or row["quarantined"]:
        return
    peers = db.execute("""SELECT id,anchor_message,crash_ms,score FROM round_occurrences
        WHERE provider_id=? AND start_ms=? AND crash_ms IS NOT NULL AND id<>?""",
                       (row["provider_id"], row["start_ms"], key)).fetchall()
    if any((peer["crash_ms"], peer["score"]) != (row["crash_ms"], row["score"]) for peer in peers):
        for entry in (*peers, row):
            db.execute("UPDATE round_occurrences SET quarantined=1 WHERE id=?", (entry["id"],))
            db.execute("""INSERT INTO round_occurrence_evidence(
                occurrence_id,message_id,phase,disposition,reason) VALUES(?,?,'reconciliation','quarantined',?)""",
                       (entry["id"], row["anchor_message"], "conflicting completed observations with same provider start"))
    elif peers:
        # Once a score exists, prefer that provenance even if an earlier anchor completed later.
        canonical = db.execute("""SELECT o.id FROM round_occurrences o
            WHERE o.provider_id=? AND o.start_ms=? AND o.crash_ms=? AND o.quarantined=0
            ORDER BY EXISTS(SELECT 1 FROM predictions p JOIN prediction_scores s ON s.prediction_id=p.id
                WHERE p.occurrence_id=o.id) DESC, o.anchor_message LIMIT 1""",
                               (row["provider_id"], row["start_ms"], row["crash_ms"])).fetchone()
        if canonical is None:
            return
        for entry in (*peers, row):
            if entry["id"] != canonical["id"]:
                db.execute("UPDATE round_occurrences SET duplicate_of=? WHERE id=?", (canonical["id"], entry["id"]))
                db.execute("""INSERT INTO round_occurrence_evidence(
                    occurrence_id,message_id,phase,disposition,reason) VALUES(?,?,'reconciliation','duplicate',?)""",
                           (entry["id"], row["anchor_message"], "matching original start, crash and score"))


def save_prediction(db, identifier, occurrence_id, created, cutoff, family, model, version, method,
                    input_sha256, value, *, eligible=True):
    db.execute("INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (identifier, occurrence_id, created, cutoff, family, model, version, method, input_sha256,
                json.dumps(value, sort_keys=True, allow_nan=False),
                "requires verified pre-start timing" if eligible else "diagnostic only", "pending"))


def score_pending(db, occurrence_id, observed):
    from .feed_rounds import server_time
    from .research_data import receipt_instant

    row = db.execute("SELECT * FROM round_occurrences WHERE id=?", (occurrence_id,)).fetchone()
    if row["quarantined"] or row["duplicate_of"] or any(row[key] is None for key in ("start_ms", "crash_ms", "score", "stage_received")):
        return
    if db.execute("""SELECT 1 FROM relay_streams WHERE session_id=? AND seen_through<>received_count""",
                  (row["session_id"],)).fetchone() or db.execute("""SELECT 1 FROM relay_delivery_anomalies
                      WHERE session_id=? AND reason!='duplicate delivery' AND observed>=? AND observed<=?
                      LIMIT 1""", (row["session_id"], row["stage_received"], observed)).fetchone():
        return
    start, crash = row["start_ms"] * 1000, row["crash_ms"] * 1000
    if not receipt_instant(row["stage_received"]) < start <= crash <= receipt_instant(row["crash_received"]):
        return
    evidence = db.execute("""SELECT id FROM round_occurrence_evidence
        WHERE occurrence_id=? AND phase='OnCrash' AND disposition='accepted' AND original_ms=? ORDER BY id LIMIT 1""",
                          (occurrence_id, row["crash_ms"])).fetchone()
    db.execute("""INSERT INTO prediction_scores
        SELECT p.id,?,?,? FROM predictions p WHERE p.occurrence_id=?
        AND p.eligibility='requires verified pre-start timing' AND p.created<? AND p.created>=?
        AND NOT EXISTS(SELECT 1 FROM prediction_scores s WHERE s.prediction_id=p.id)""",
               (evidence[0], observed, row["score"], occurrence_id, server_time(row["start_ms"]), row["stage_received"]))


def verdict(db, identifier, now):
    from .research_data import microseconds

    row = db.execute("""SELECT p.created,p.input_cutoff,o.*,s.actual,s.scored,c.ended
        FROM predictions p JOIN round_occurrences o ON o.id=p.occurrence_id
        JOIN capture_sessions c ON c.id=o.session_id
        LEFT JOIN prediction_scores s ON s.prediction_id=p.id WHERE p.id=?""", (identifier,)).fetchone()
    out = {"status": "Timing or result unverified", "actual": None}
    if row is None:
        out["status"] = "Archived · occurrence unverified"
        return out
    if row["quarantined"]:
        out["status"] = "Quarantined · conflicting round evidence"
        return out
    if row["duplicate_of"]:
        out["status"] = "Duplicate occurrence · excluded"
        return out
    created = microseconds(row["created"])
    if row["start_ms"] is None:
        if (row["ended"] is None and row["start_message"] is None and row["score"] is None
                and now >= microseconds(row["input_cutoff"]) and now - created <= 20_000_000):
            out["status"] = "Awaiting verified start"
        return out
    start = row["start_ms"] * 1000
    out["verified_start_us"] = start
    out["lead_seconds"] = (start - created) / 1_000_000
    if created >= start:
        out["status"] = "Late · excluded"
        if (row["crash_ms"] is not None and row["crash_received"] and
                start <= row["crash_ms"] * 1000 <= microseconds(row["crash_received"]) <= now):
            out["actual"] = row["score"]
    elif start <= now and row["actual"] is not None and microseconds(row["scored"]) <= now:
        out.update(status="Scored · pre-start", actual=row["actual"])
    elif row["ended"] is None and row["crash_ms"] is None and 0 <= now - start <= 120_000_000:
        out["status"] = "Awaiting result · pre-start"
    return out


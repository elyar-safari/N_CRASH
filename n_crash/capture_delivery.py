"""Durable reconciliation for the authenticated Chrome relay."""

from .occurrences import digest

MAX_SEQUENCE = 2**53 - 1
MAX_BATCH = 100
SCHEMA = (
    """CREATE TABLE relay_streams(
        stream TEXT PRIMARY KEY, client TEXT NOT NULL, session_id INTEGER NOT NULL UNIQUE
        REFERENCES capture_sessions(id), seen_through INTEGER NOT NULL DEFAULT 0,
        confirmed_ack INTEGER NOT NULL DEFAULT 0, interrupted INTEGER NOT NULL DEFAULT 0,
        received_count INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE relay_deliveries(
        stream TEXT NOT NULL REFERENCES relay_streams(stream), seq INTEGER NOT NULL,
        event_sha256 TEXT NOT NULL, session_id INTEGER NOT NULL REFERENCES capture_sessions(id),
        received TEXT NOT NULL, disposition TEXT NOT NULL, ack_confirmed INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(stream,seq)
    )""",
    """CREATE INDEX relay_unresolved ON relay_deliveries(stream) WHERE disposition='unresolved'""",
    """CREATE TABLE relay_delivery_anomalies(
        id INTEGER PRIMARY KEY, stream TEXT REFERENCES relay_streams(stream),
        session_id INTEGER NOT NULL REFERENCES capture_sessions(id),
        seq INTEGER, observed TEXT NOT NULL, reason TEXT NOT NULL
    )""",
    """CREATE INDEX relay_anomalies_by_session ON relay_delivery_anomalies(session_id,reason)""",
)


def sequence(value, minimum=1):
    return type(value) is int and minimum <= value <= MAX_SEQUENCE


def envelope(value):
    if not isinstance(value, dict) or value.get("version") != 2:
        return False
    events, ack, through = value.get("events"), value.get("ack"), value.get("through")
    return (isinstance(events, list) and len(events) <= MAX_BATCH and sequence(ack, 0) and
            sequence(through, 0) and ack <= through and all(
                isinstance(item, dict) and isinstance(item.get("event"), dict) and
                sequence(item.get("seq")) and ack < item["seq"] <= through for item in events))


def anomaly(db, stream, session, observed, reason, seq=None):
    db.execute("""INSERT INTO relay_delivery_anomalies(stream,session_id,seq,observed,reason)
        VALUES(?,?,?,?,?)""", (stream, session, seq, observed, reason))


def interrupted(db, session, observed, reason):
    db.execute("UPDATE relay_streams SET interrupted=1 WHERE session_id=?", (session,))
    anomaly(db, None, session, observed, reason)


def reconcile(db, stream, session, incoming, observed, process):
    current = db.execute("SELECT * FROM relay_streams WHERE stream=? AND session_id=?",
                         (stream, session)).fetchone()
    if current is None or incoming["ack"] > current["seen_through"]:
        return False
    db.execute("""UPDATE relay_streams SET seen_through=max(seen_through,?),
        confirmed_ack=max(confirmed_ack,?) WHERE stream=?""",
               (incoming["through"], incoming["ack"], stream))
    if incoming["ack"] > current["confirmed_ack"]:
        db.execute("""UPDATE relay_deliveries SET ack_confirmed=1
            WHERE stream=? AND seq>? AND seq<=? AND disposition='accepted'""",
                   (stream, current["confirmed_ack"], incoming["ack"]))
    for item in sorted(incoming["events"], key=lambda entry: entry["seq"]):
        seq, event = item["seq"], item["event"]
        fingerprint = digest(event)
        previous = db.execute("SELECT * FROM relay_deliveries WHERE stream=? AND seq=?", (stream, seq)).fetchone()
        if previous is not None:
            if previous["event_sha256"] != fingerprint:
                anomaly(db, stream, session, observed, "conflicting delivery", seq)
                continue
            anomaly(db, stream, session, observed, "duplicate delivery", seq)
            if previous["disposition"] != "unresolved":
                continue
        disposition = process(event)
        if previous is None:
            db.execute("UPDATE relay_streams SET received_count=received_count+1 WHERE stream=?", (stream,))
        db.execute("""INSERT INTO relay_deliveries(stream,seq,event_sha256,session_id,received,disposition) VALUES(?,?,?,?,?,?)
            ON CONFLICT(stream,seq) DO UPDATE SET disposition=excluded.disposition
            WHERE relay_deliveries.disposition='unresolved'""",
                   (stream, seq, fingerprint, session, observed, disposition))
    return True


def summary(db, stream):
    row = db.execute("""SELECT s.seen_through,s.confirmed_ack,s.interrupted,
        count(d.seq) received, count(CASE WHEN d.disposition='accepted' THEN 1 END) accepted,
        count(CASE WHEN d.disposition='unresolved' THEN 1 END) unresolved,
        coalesce(sum(d.ack_confirmed),0) acknowledged
        FROM relay_streams s LEFT JOIN relay_deliveries d ON d.stream=s.stream WHERE s.stream=? GROUP BY s.stream""",
                     (stream,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["missing"] = result["seen_through"] - result["received"]
    return result


def gap_active(db, session, stream):
    # Keep the checks bounded on heartbeats. Exact counts are available from summary().
    if db.execute("""SELECT 1 FROM relay_delivery_anomalies
        WHERE session_id=? AND reason!='duplicate delivery' LIMIT 1""", (session,)).fetchone():
        return True
    if stream is not None and db.execute("""SELECT 1 FROM relay_deliveries
        WHERE stream=? AND disposition='unresolved' LIMIT 1""", (stream,)).fetchone():
        return True
    return db.execute("""SELECT 1 FROM relay_streams s WHERE s.stream=? AND (
        s.interrupted=1 OR s.seen_through<>s.received_count)
        LIMIT 1""", (stream,)).fetchone() is not None


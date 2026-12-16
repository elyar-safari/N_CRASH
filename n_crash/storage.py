import base64
import hashlib
import json
import os
import re
import sqlite3
import sys
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic_ns
from urllib.parse import urlsplit
from uuid import uuid4

from .feed_rounds import matches_crash
from .ingress import WITHHELD, append_receipt, normalize_timestamp

def project_root():
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parents[1]
    executable = Path(sys.executable).resolve()
    bundle = Path(sys._MEIPASS)
    binding = bundle / f"{executable.stem}.project-root.txt"
    if not binding.is_file():
        binding = bundle / "project-root.txt"
    if not binding.is_file():
        return executable.parents[2]
    location = binding.read_text(encoding="utf-8").strip()
    root = executable.parent if location == "." else Path(location)
    if not root.is_absolute() or not (root / "data" / "databases" / "capture.sqlite3").is_file():
        raise RuntimeError("The N_CRASH project folder has moved. Restore the original installation path before starting this release.")
    return root.resolve()


ROOT = project_root()
TARGET = "https://ca.1xbet.com/tr/games/crash"
DATA = Path(os.environ["N_CRASH_DATA_DIR"]).resolve() if os.environ.get("N_CRASH_DATA_DIR") else ROOT / "data"
COLLECTOR_CLOCK = uuid4().hex
SCHEMA_VERSION = 15
CONNECTION_CACHE_KIB = ContextVar("connection_cache_kib", default=None)
SENSITIVE = re.compile(
    r"token|cookie|secret|password|passphrase|(?:^|[-_])pwd$|authorization|credential|session[-_]?id|"
    r"(?:api|private|access)[-_]?key|email|phone|account|user[-_]?name|user[-_]?id|player[-_]?id|nickname|^u$|^q$",
    re.IGNORECASE,
)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def safe_url(url):
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return "(local)"
    if parsed.scheme == "about":
        return "about:blank" if parsed.path == "blank" else "(local)"
    if parsed.scheme not in {"http", "https", "ws", "wss"}:
        return "(local)"
    if not host:
        return "(local)"
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    path = parsed.path if host == "ca.1xbet.com" and parsed.path in (
        "/tr/games/crash", "/en/games/crash", "/fr/games/crash") else ""
    return f"{parsed.scheme}://{authority}{path}"


def redact(value):
    if isinstance(value, dict):
        return {
            key: "[redacted]" if SENSITIVE.search(key) else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def parse(payload, retain_opaque=False, *, decisions=None):
    if isinstance(payload, bytes):
        raw = base64.b64encode(payload).decode("ascii") if retain_opaque else None
        if decisions is not None:
            decisions.append("binary_retained" if retain_opaque else "binary_withheld")
        return raw, [("binary", None, raw)]
    records = payload.split("\x1e")
    if len(records) > 1 and records[-1] == "":
        records.pop()
    safe_records = []
    events = []
    for record in records:
        try:
            decoded = json.loads(record)
            value = redact(decoded)
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            was_redacted = value != decoded
            safe_records.append(encoded if was_redacted else record)
            target = value.get("target") if isinstance(value, dict) else None
            protocol = "signalr-json" if isinstance(value, dict) and (
                type(value.get("type")) is int and isinstance(target, str)
                or "\x1e" in payload and (not value or "type" in value)
            ) else "json"
            events.append((protocol, target if isinstance(target, str) else None, encoded))
            if decisions is not None:
                decisions.append("redacted_json" if was_redacted else "parsed_json")
        except (ValueError, RecursionError):
            safe_records.append(record if retain_opaque else "[opaque record withheld]")
            events.append(("opaque", None, record if retain_opaque else None))
            if decisions is not None:
                decisions.append("malformed_retained" if retain_opaque else "malformed_withheld")
    suffix = "\x1e" if payload.endswith("\x1e") else ""
    return "\x1e".join(safe_records) + suffix, events


SCHEMA = """
CREATE TABLE capture_sessions(
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, started TEXT NOT NULL, ended TEXT,
 status TEXT NOT NULL
);
CREATE TABLE frames(
 session_id INTEGER REFERENCES capture_sessions(id), id TEXT, parent TEXT,
 url TEXT, last_seen TEXT, state TEXT, PRIMARY KEY(session_id,id)
);
CREATE TABLE connections(
 session_id INTEGER REFERENCES capture_sessions(id), id TEXT, target TEXT,
 url TEXT NOT NULL, opened TEXT NOT NULL, closed TEXT, PRIMARY KEY(session_id,id)
);
CREATE TABLE raw_messages(
 id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL, connection TEXT NOT NULL,
 seq INTEGER NOT NULL, observed TEXT NOT NULL, direction TEXT NOT NULL,
 format TEXT NOT NULL, payload TEXT,
 FOREIGN KEY(session_id,connection) REFERENCES connections(session_id,id),
 UNIQUE(session_id,connection,seq)
);
CREATE INDEX raw_observed ON raw_messages(observed);
CREATE TABLE parsed_events(
 message_id INTEGER REFERENCES raw_messages(id), ordinal INTEGER,
 protocol TEXT, target TEXT, body TEXT, PRIMARY KEY(message_id,ordinal)
);
CREATE INDEX parsed_target ON parsed_events(target);
CREATE TABLE rounds(
 session_id INTEGER REFERENCES capture_sessions(id), round_id TEXT,
 first_seen TEXT NOT NULL, betting_open TEXT, betting_closed TEXT, started TEXT,
 crashed TEXT, settled TEXT, multiplier REAL, evidence TEXT NOT NULL,
 PRIMARY KEY(session_id,round_id)
);
CREATE TABLE round_events(
 session_id INTEGER, round_id TEXT, message_id INTEGER REFERENCES raw_messages(id),
 FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id),
 PRIMARY KEY(session_id,round_id,message_id)
);
CREATE TABLE protocol_schemas(
 target TEXT, fields TEXT, first_seen TEXT, last_seen TEXT, count INTEGER,
 PRIMARY KEY(target,fields)
);
CREATE TABLE application_errors(
 id INTEGER PRIMARY KEY, session_id INTEGER REFERENCES capture_sessions(id),
 observed TEXT, detail TEXT
);
CREATE TABLE candidate_features(
 id INTEGER PRIMARY KEY, session_id INTEGER, round_id TEXT, name TEXT,
 available TEXT, value REAL, evidence TEXT,
 FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id),
 UNIQUE(session_id,round_id,name,available)
);
CREATE TABLE experiments(id INTEGER PRIMARY KEY, created TEXT, config TEXT, results TEXT);
CREATE TABLE experiment_predictions(
 experiment_id INTEGER REFERENCES experiments(id), ordinal INTEGER,
 actual INTEGER, probability REAL, baseline REAL,
 PRIMARY KEY(experiment_id,ordinal)
);
CREATE TABLE verification_results(
 session_id INTEGER, round_id TEXT, checked TEXT, evidence TEXT, result TEXT,
 FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id),
 PRIMARY KEY(session_id,round_id,checked)
);
"""


@contextmanager
def connection_cache(kib):
    if type(kib) is not int or kib <= 0:
        raise ValueError("Choose a positive SQLite cache target in KiB.")
    token = CONNECTION_CACHE_KIB.set(kib)
    try:
        yield
    finally:
        CONNECTION_CACHE_KIB.reset(token)


def connect(path, *, read_only=False):
    target = Path(path).resolve().as_uri() + "?mode=ro" if read_only else path
    db = sqlite3.connect(target, timeout=10, uri=read_only)
    db.row_factory = sqlite3.Row
    db.create_function("matches_crash", 3, matches_crash, deterministic=True)
    db.execute("PRAGMA foreign_keys=ON")
    if (cache := CONNECTION_CACHE_KIB.get()) is not None:
        db.execute(f"PRAGMA cache_size=-{cache}")
    from .round_projection import install_legacy_view

    install_legacy_view(db)
    return db


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db, db:
        prior_version = db.execute("PRAGMA user_version").fetchone()[0]
        if prior_version > SCHEMA_VERSION:
            raise RuntimeError(f"Unsupported SQLite schema version {prior_version}")
        db.execute("PRAGMA journal_mode=WAL")
        if 0 < prior_version < SCHEMA_VERSION:
            destination = path.parent / "backups"
            destination.mkdir(exist_ok=True)
            backup(path, destination / f"{path.stem}-before-v{SCHEMA_VERSION}-{uuid4().hex[:12]}.sqlite3")
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute("PRAGMA user_version=1")
            version = 1
        if version == 1:
            db.execute(
                """CREATE TABLE resource_observations(
                    session_id INTEGER REFERENCES capture_sessions(id), kind TEXT,
                    resource_type TEXT, origin TEXT, detail TEXT, first_seen TEXT,
                    last_seen TEXT, count INTEGER,
                    PRIMARY KEY(session_id,kind,resource_type,origin,detail)
                )"""
            )
            db.execute("PRAGMA user_version=2")
            version = 2
        if version == 2:
            db.execute(
                """CREATE TABLE round_forecasts(
                    session_id INTEGER REFERENCES capture_sessions(id), round_id TEXT,
                    created TEXT NOT NULL, threshold REAL NOT NULL, probability REAL NOT NULL,
                    method TEXT NOT NULL, trained_rounds INTEGER NOT NULL,
                    start_seen INTEGER NOT NULL DEFAULT 0, started TEXT, actual REAL,
                    PRIMARY KEY(session_id,round_id)
                )"""
            )
            db.execute("CREATE INDEX round_forecasts_by_round ON round_forecasts(round_id)")
            db.execute("PRAGMA user_version=3")
            version = 3
        if version == 3:
            db.execute("ALTER TABLE round_forecasts ADD COLUMN estimated_multiplier REAL")
            db.execute("PRAGMA user_version=4")
            version = 4
        if version == 4:
            db.execute("ALTER TABLE round_forecasts ADD COLUMN baseline_multiplier REAL")
            db.execute("ALTER TABLE round_forecasts ADD COLUMN multiplier_method TEXT")
            db.execute(
                """UPDATE round_forecasts SET baseline_multiplier=estimated_multiplier,
                   multiplier_method='Historical median' WHERE estimated_multiplier IS NOT NULL"""
            )
            db.execute("PRAGMA user_version=5")
            version = 5
        if version == 5:
            db.execute("ALTER TABLE round_forecasts ADD COLUMN over_five_probability REAL")
            db.execute("ALTER TABLE round_forecasts ADD COLUMN over_five_baseline REAL")
            db.execute("ALTER TABLE round_forecasts ADD COLUMN streak_pattern TEXT")
            db.execute("ALTER TABLE round_forecasts ADD COLUMN streak_probability_used INTEGER NOT NULL DEFAULT 0")
            db.execute("PRAGMA user_version=6")
            version = 6
        if version == 6:
            db.execute("ALTER TABLE round_forecasts ADD COLUMN log_chart_pattern TEXT")
            db.execute("ALTER TABLE round_forecasts ADD COLUMN log_chart_probability_used INTEGER NOT NULL DEFAULT 0")
            db.execute("PRAGMA user_version=7")
            version = 7
        if version == 7:
            db.execute("ALTER TABLE round_forecasts ADD COLUMN context_probability_model TEXT")
            db.execute("PRAGMA user_version=8")
            version = 8
        if version == 8:
            from .feed_features import backfill_feed_features

            db.execute("ALTER TABLE round_forecasts ADD COLUMN feed_context TEXT")
            backfill_feed_features(db)
            db.execute("PRAGMA user_version=9")
            version = 9
        if version == 9:
            db.execute("""CREATE TABLE message_arrival(
                message_id INTEGER PRIMARY KEY REFERENCES raw_messages(id),
                clock_id TEXT NOT NULL, monotonic_ns INTEGER NOT NULL,
                browser_monotonic_ns INTEGER, relay_delay_ms INTEGER
            )""")
            db.execute("""CREATE TABLE research_runs(
                id TEXT PRIMARY KEY, created TEXT NOT NULL, dataset_hash TEXT NOT NULL,
                cutoff TEXT NOT NULL, model_version TEXT NOT NULL,
                config TEXT NOT NULL, output TEXT NOT NULL, digest TEXT NOT NULL
            )""")
            db.execute("""CREATE TRIGGER research_runs_keep_update BEFORE UPDATE ON research_runs
                BEGIN SELECT RAISE(ABORT, 'research results are append-only'); END""")
            db.execute("""CREATE TRIGGER research_runs_keep_delete BEFORE DELETE ON research_runs
                BEGIN SELECT RAISE(ABORT, 'research results are append-only'); END""")
            db.execute("""CREATE TABLE reveal_checks(
                id INTEGER PRIMARY KEY, checked TEXT NOT NULL, algorithm TEXT NOT NULL,
                expected_digest TEXT NOT NULL, computed_digest TEXT NOT NULL, matched INTEGER NOT NULL
            )""")
            db.execute("CREATE INDEX rounds_by_started ON rounds(started)")
            db.execute("PRAGMA user_version=10")
            version = 10
        if version == 10:
            db.execute("""CREATE TRIGGER research_runs_keep_existing BEFORE INSERT ON research_runs
                WHEN EXISTS(SELECT 1 FROM research_runs WHERE id=NEW.id)
                BEGIN SELECT RAISE(ABORT, 'research results are append-only'); END""")
            db.execute("PRAGMA user_version=11")
            version = 11
        if version == 11:
            db.execute("""CREATE TABLE capture_receipts(
                message_id INTEGER PRIMARY KEY REFERENCES raw_messages(id),
                opcode INTEGER, payload_size INTEGER, retention TEXT NOT NULL, stored_sha256 TEXT
            )""")
            db.execute("""CREATE TABLE capture_watermarks(
                session_id INTEGER NOT NULL, connection TEXT NOT NULL, final_sequence INTEGER NOT NULL,
                PRIMARY KEY(session_id,connection),
                FOREIGN KEY(session_id,connection) REFERENCES connections(session_id,id)
            )""")
            db.execute("""CREATE TABLE round_stages(
                session_id INTEGER NOT NULL REFERENCES capture_sessions(id), round_id TEXT NOT NULL,
                message_id INTEGER NOT NULL REFERENCES raw_messages(id), observed TEXT NOT NULL,
                server_time TEXT, PRIMARY KEY(session_id,round_id)
            )""")
            db.execute("""CREATE TABLE reveal_rounds(
                check_id INTEGER PRIMARY KEY REFERENCES reveal_checks(id), session_id INTEGER NOT NULL,
                round_id TEXT NOT NULL, observed_multiplier REAL NOT NULL,
                FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id)
            )""")
            db.execute("CREATE INDEX reveal_rounds_by_round ON reveal_rounds(round_id)")
            db.execute("CREATE INDEX rounds_by_identifier ON rounds(round_id)")
            db.execute("CREATE INDEX rounds_by_session_started ON rounds(session_id,started)")
            db.execute("CREATE INDEX rounds_by_first_seen ON rounds(first_seen)")
            db.execute("CREATE INDEX round_stage_by_observed ON round_stages(observed)")
            db.execute("PRAGMA user_version=12")
            version = 12
        if version == 12:
            db.execute("ALTER TABLE candidate_features RENAME TO candidate_features_v12")
            db.execute("""CREATE TABLE feature_materializations(
                profile TEXT PRIMARY KEY, feature_version TEXT NOT NULL, dataset_hash TEXT NOT NULL,
                cutoff TEXT NOT NULL, source TEXT NOT NULL, configuration TEXT NOT NULL,
                round_count INTEGER NOT NULL, checked TEXT NOT NULL)""")
            db.execute("""CREATE TABLE candidate_features(
                id INTEGER PRIMARY KEY, session_id INTEGER, round_id TEXT, name TEXT,
                available TEXT, value REAL, evidence TEXT, profile TEXT REFERENCES feature_materializations(profile),
                cutoff TEXT, input_digest TEXT, validation_status TEXT,
                FOREIGN KEY(session_id,round_id) REFERENCES rounds(session_id,round_id),
                CHECK(profile IS NULL OR (
                    session_id IS NOT NULL AND round_id IS NOT NULL AND name IS NOT NULL
                    AND cutoff IS NOT NULL AND input_digest IS NOT NULL
                    AND validation_status IN ('verified','unavailable')
                    AND (available IS NULL OR available < cutoff)
                )),
                UNIQUE(profile,session_id,round_id,name))""")
            db.execute("""INSERT INTO candidate_features(id,session_id,round_id,name,available,value,evidence)
                SELECT id,session_id,round_id,name,available,value,evidence FROM candidate_features_v12""")
            db.execute("DROP TABLE candidate_features_v12")
            db.execute("""CREATE UNIQUE INDEX candidate_features_legacy_key
                ON candidate_features(session_id,round_id,name,available) WHERE profile IS NULL""")
            db.execute("PRAGMA user_version=13")
            version = 13
        if version == 13:
            from .capture_delivery import SCHEMA as delivery_schema
            from .occurrences import SCHEMA as occurrence_schema

            for statement in (*occurrence_schema, *delivery_schema):
                db.execute(statement)
            db.execute("PRAGMA user_version=14")
            version = 14
        if version == 14:
            from .round_projection import SCHEMA as projection_schema

            for statement in projection_schema:
                db.execute(statement)
            db.execute("PRAGMA user_version=15")
            version = 15
        if version != SCHEMA_VERSION:
            raise RuntimeError(f"Unsupported SQLite schema version {version}")


def inspect_database(path):
    with closing(connect(path)) as db:
        integrity = [row[0] for row in db.execute("PRAGMA integrity_check(10)")]
        references = [dict(row) for row in db.execute("PRAGMA foreign_key_check").fetchmany(10)]
        return {"ok": integrity == ["ok"] and not references, "integrity": integrity,
                "foreign_key_violations": references,
                "schema_version": db.execute("PRAGMA user_version").fetchone()[0],
                "journal_mode": db.execute("PRAGMA journal_mode").fetchone()[0]}


def backup(path, destination):
    with destination.open("xb"):
        pass
    with closing(connect(path)) as source, closing(connect(destination)) as copy:
        source.backup(copy)


def shape(value, path="$", depth=0):
    fields = {f"{path}:{type(value).__name__}"}
    if depth >= 12:
        return fields
    if isinstance(value, dict):
        for key, item in value.items():
            fields.update(shape(item, f"{path}.{key}", depth + 1))
    elif isinstance(value, list):
        for item in value:
            fields.update(shape(item, f"{path}[]", depth + 1))
    return fields


def reject_message(db, session, seq, observed, *, source, reason, arrival_ns=None):
    normalized, timestamp_status = normalize_timestamp(observed)
    append_receipt(db, source=source, session=session, sequence=seq, message=None, observed_utc=normalized or utc(),
                   timestamp_status=timestamp_status, clock=COLLECTOR_CLOCK,
                   arrival_ns=monotonic_ns() if arrival_ns is None else arrival_ns, disposition="rejected", reason=reason)


def save_message(db, session, connection, seq, observed, direction, payload,
                 retain_opaque=False, *, arrival_ns=None, browser_ns=None, relay_delay_ms=None,
                 opcode=None, payload_size=None, retention=None, source="storage", projection_decisions=()):
    if arrival_ns is None:
        arrival_ns = monotonic_ns()
    normalized, timestamp_status = normalize_timestamp(observed)
    reason = None
    if normalized is None:
        reason = "invalid_observed_timestamp"
    elif (type(session) is not int or not 0 < session < 2**63 or type(seq) is not int or not 0 < seq < 2**53
          or direction not in ("incoming", "outgoing") or not isinstance(connection, str) or not connection):
        reason = "invalid_message_envelope"
    elif not isinstance(payload, (str, bytes)):
        reason = "unsupported_payload_type"
    if reason is not None:
        reject_message(db, session, seq, observed, source=source, reason=reason, arrival_ns=arrival_ns)
        return None
    observed = normalized

    def receipt(message_id, disposition, reason, decisions=()):
        append_receipt(db, source=source, session=session, sequence=seq, message=message_id, observed_utc=observed,
                       timestamp_status=timestamp_status, clock=COLLECTOR_CLOCK, arrival_ns=arrival_ns,
                       disposition=disposition, reason=reason, event_decisions=decisions,
                       projection_decisions=projection_decisions if disposition == "accepted" else ())

    inserted = db.execute(
        """INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format,payload)
           SELECT ?,?,?,?,?,?,NULL WHERE EXISTS (SELECT 1 FROM connections WHERE session_id=? AND id=?)
           ON CONFLICT(session_id,connection,seq) DO NOTHING RETURNING id""",
        (session, connection, seq, observed, direction,
         "binary" if isinstance(payload, bytes) or opcode == 2 else "text", session, connection),
    ).fetchone()
    if inserted is None:
        existing = db.execute("SELECT id FROM raw_messages WHERE session_id=? AND connection=? AND seq=?",
                              (session, connection, seq)).fetchone()
        if existing is None:
            receipt(None, "rejected", "unknown_connection")
        else:
            receipt(existing[0], "duplicate", "duplicate_message_sequence")
        return None
    message_id = inserted[0]
    db.execute("INSERT INTO message_arrival VALUES (?,?,?,?,?)",
               (message_id, COLLECTOR_CLOCK, arrival_ns, browser_ns, relay_delay_ms))
    decisions = []
    raw, events = parse(payload, retain_opaque, decisions=decisions)
    db.execute("UPDATE raw_messages SET payload=? WHERE id=?", (raw, message_id))
    if retention is None:
        if retain_opaque and isinstance(payload, bytes):
            retention = "binary retained as base64"
        elif raw == payload:
            retention = "verbatim text"
        else:
            retention = "redacted or withheld"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw is not None else None
    db.execute("INSERT INTO capture_receipts VALUES (?,?,?,?,?)",
               (message_id, opcode, payload_size, retention, digest))
    for ordinal, (protocol, target, body) in enumerate(events):
        db.execute("INSERT INTO parsed_events VALUES (?,?,?,?,?)",
                   (message_id, ordinal, protocol, target, body))
        if protocol in {"json", "signalr-json"}:
            fields = json.dumps(sorted(shape(json.loads(body))), ensure_ascii=False)
            db.execute(
                """INSERT INTO protocol_schemas VALUES (?,?,?,?,1)
                   ON CONFLICT(target,fields) DO UPDATE SET
                   last_seen=max(last_seen,excluded.last_seen), count=count+1""",
                (target or "", fields, observed, observed),
            )
    withheld = WITHHELD.get(retention)
    if retention == "projected events" and payload == "[payload withheld]":
        withheld = "empty_projection_withheld"
    elif retention == "opaque withheld" and payload == "[invalid binary encoding]":
        withheld = "invalid_binary_encoding"
    if withheld:
        decisions = [withheld] * len(decisions)
    receipt(message_id, "accepted", withheld or ("projected_message" if retention == "projected events" else "stored_message"), decisions)
    return message_id


def close_connection(db, session, connection, observed, final_sequence=None):
    updated = db.execute("UPDATE connections SET closed=COALESCE(closed,?) WHERE session_id=? AND id=?",
                         (observed, session, connection))
    if updated.rowcount and type(final_sequence) is int and 0 <= final_sequence < 2**53:
        db.execute("""INSERT INTO capture_watermarks VALUES (?,?,?)
            ON CONFLICT(session_id,connection) DO UPDATE
            SET final_sequence=max(final_sequence,excluded.final_sequence)""",
                   (session, connection, final_sequence))

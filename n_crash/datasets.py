"""Receipt-qualified historical datasets and observation quality evidence."""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
import json
from math import isfinite
import re
import sqlite3
from typing import Literal

from .feature_provenance import audit_features
from .feature_store import VERSION as FEATURE_VERSION
from .feed_rounds import LIVE, MATCHING_CRASH_RECEIPTS, round_id
from .ingress import accepted_decision, iter_receipts, receipt_report, receipts_available, valid_accepted_decision
from .leakage import canonical
from .model_provenance import state_digest
from .quality_timeline import build_timeline
from .research_data import Round, fingerprint, microseconds, receipt_instant, utc_text
from .storage import SCHEMA_VERSION, connect, utc
from .v4_store import initialize, transaction


DEVELOPMENT_END = "2026-11-27T21:00:00.000000+00:00"
MANIFEST_VERSION = 3
ANNOUNCEMENT_MANIFEST_VERSION = 4
CAUSAL_ANNOUNCEMENT_MANIFEST_VERSION = 5
ORIGINAL_INGRESS_VERSION = 2
DATASET_KIND = "historical-development"
Quality = Literal["verified", "valid with limitations", "incomplete", "duplicate", "invalid",
                  "quarantined", "unverified"]
QUALITY = ("verified", "valid with limitations", "incomplete", "duplicate", "invalid", "quarantined", "unverified")
FEED_IDENTIFIER = re.compile(r"feed-([1-9][0-9]{0,15})\Z")
EARLIEST_RECEIPT = f"""(SELECT m.observed {MATCHING_CRASH_RECEIPTS}
    ORDER BY receipt_instant(m.observed) IS NULL,receipt_instant(m.observed),m.id,p.ordinal LIMIT 1)"""
PRE_CUTOFF_ROWS = f"""
    WITH scoped AS MATERIALIZED (
        SELECT r.session_id,r.round_id,r.first_seen,r.betting_open,r.betting_closed,
               r.started,r.crashed,r.settled,r.evidence,s.source,r.multiplier,
               CASE WHEN s.source='live' AND r.evidence=:live AND r.started IS NOT NULL
                         AND r.crashed IS NOT NULL AND before_cutoff(r.crashed,:cutoff_us)
                    THEN {EARLIEST_RECEIPT} END AS receipt
        FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
        WHERE r.first_seen<:scan_bound AND before_cutoff(r.first_seen,:cutoff_us)
        LIMIT -1
    )
    SELECT session_id,round_id,first_seen,betting_open,betting_closed,started,crashed,settled,evidence,source,
           multiplier IS NOT NULL AS completed,
           (typeof(multiplier) NOT IN ('integer','real') OR multiplier<1 OR multiplier>=10000000)
                AS invalid_result,
           CASE WHEN before_cutoff(receipt,:cutoff_us) THEN multiplier END AS result,
           receipt
    FROM scoped ORDER BY first_seen,session_id,round_id
"""


@dataclass(frozen=True, slots=True)
class QualityRules:
    gap_seconds: int = 120
    late_receipt_seconds: int = 120

    def __post_init__(self):
        for value in (self.gap_seconds, self.late_receipt_seconds):
            if type(value) is not int or not 1 <= value <= 86400:
                raise ValueError("Quality intervals must be whole seconds from 1 to 86400.")


@dataclass(frozen=True, slots=True)
class QualityIssue:
    session: int
    identifier: str
    first_seen: str
    reason: str
    classification: Quality
    detail: str = ""


def research_cutoff(value):
    if value is None:
        return min(utc_text(microseconds(utc())), DEVELOPMENT_END)
    cutoff = utc_text(microseconds(value))
    if cutoff > DEVELOPMENT_END:
        raise ValueError("The requested cutoff would open preregistered evaluation observations.")
    return cutoff


def parsed_normalization(db, cutoff):
    db.create_function("before_cutoff", 2, before_cutoff, deterministic=True)
    source = """FROM parsed_events e JOIN raw_messages m ON m.id=e.message_id
                WHERE m.observed < :cutoff AND before_cutoff(m.observed,:limit)"""
    # Legacy ISO strings can contain timezone offsets. Keep the indexed bound conservative.
    upper = (datetime.fromisoformat(cutoff) + timedelta(days=1)).isoformat(timespec="microseconds")
    bindings = {"cutoff": upper, "limit": microseconds(cutoff)}
    totals = db.execute("""SELECT count(*) AS parsed_before_cutoff,
                           count(*) FILTER (WHERE e.body IS NULL OR NOT json_valid(e.body)) AS malformed """
                        + source, bindings).fetchone()
    flagged = []
    if totals["malformed"]:
        flagged = [dict(row, classification="quarantined", reason="malformed_parsed_payload")
                   for row in db.execute("""SELECT e.message_id, e.ordinal, m.observed """ + source
                                         + " AND (e.body IS NULL OR NOT json_valid(e.body)) ORDER BY e.message_id,e.ordinal",
                                         bindings)]
    return dict(totals), flagged


def storage_evidence(path, cutoff=None):
    cutoff = research_cutoff(cutoff)
    columns = {
        "rounds": {"session_id", "round_id", "first_seen", "evidence"},
        "raw_messages": {"id", "session_id", "observed", "format"},
        "parsed_events": {"message_id", "ordinal", "protocol", "body"},
        "candidate_features": {"id", "profile", "cutoff", "input_digest", "validation_status"},
    }
    report = {"cutoff": cutoff, "expected_schema": SCHEMA_VERSION, "observed_schema": None,
              "integrity": "unavailable", "missing_columns": {}, "missing_indexes": [], "inconsistent_indexes": {},
               "foreign_key_valid": None, "normalization": None, "parsed_issues": [], "ingress_normalization": None}
    try:
        with closing(connect(path, read_only=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            report["observed_schema"] = db.execute("PRAGMA user_version").fetchone()[0]
            report["integrity"] = "ok" if db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok" else "failed"
            for table, required in columns.items():
                missing = required - {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                if missing:
                    report["missing_columns"][table] = sorted(missing)
            indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='index'")}
            expected_indexes = {"raw_observed": ["observed"], "parsed_target": ["target"]}
            report["missing_indexes"] = sorted(expected_indexes.keys() - indexes)
            for index, expected in expected_indexes.items():
                if index in indexes:
                    observed = [row["name"] for row in db.execute(f"PRAGMA index_info({index})")]
                    if observed != expected:
                        report["inconsistent_indexes"][index] = {"expected": expected, "observed": observed}
            report["foreign_key_valid"] = db.execute("PRAGMA foreign_key_check").fetchone() is None
            if report["integrity"] == "ok" and not report["missing_columns"]:
                report["normalization"], report["parsed_issues"] = parsed_normalization(db, cutoff)
                report["ingress_normalization"] = receipt_report(db, cutoff)
    except sqlite3.DatabaseError as error:
        code = getattr(error, "sqlite_errorcode", 0) & 255
        report["integrity"] = "failed" if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) else "unavailable"
    return report


def export_ingress_receipts(path, target, cutoff=None):
    cutoff = research_cutoff(cutoff)
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        stream = target.open("x", encoding="utf-8")
        try:
            with stream:
                for row in iter_receipts(db, cutoff):
                    stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def analyze(db, cutoff, rules):
    limit = microseconds(cutoff)
    db.create_function("before_cutoff", 2, before_cutoff, deterministic=True)
    db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
    groups = defaultdict(list)
    outcomes = Counter()
    issues = []
    counts = Counter()
    scanned = 0
    last_seen = None

    def mark(row, reason, classification, detail=""):
        outcomes[classification] += 1
        issues.append(QualityIssue(row["session_id"], row["round_id"], row["first_seen"],
                                   reason, classification, detail))

    scan_bound = utc_text(limit + 86_400_000_000)
    for row in db.execute(PRE_CUTOFF_ROWS, {"scan_bound": scan_bound, "cutoff_us": limit, "live": LIVE}):
        scanned += 1
        last_seen = row["first_seen"]
        if not row["completed"]:
            mark(row, "started_without_completion" if row["started"] else "missing_completion", "incomplete")
            continue
        if row["invalid_result"]:
            mark(row, "invalid_multiplier", "invalid")
            continue
        if row["source"] != "live" or row["evidence"] != LIVE:
            reason = "missing_provider_timestamps" if not row["started"] or not row["crashed"] else "unverified_source"
            mark(row, reason, "valid with limitations")
            continue
        match = FEED_IDENTIFIER.fullmatch(row["round_id"] or "")
        if match is None or round_id(int(match[1])) is None:
            mark(row, "invalid_provider_identifier", "invalid")
            continue
        if not row["started"] or not row["crashed"]:
            mark(row, "missing_provider_timestamps", "incomplete")
            continue
        if not row["receipt"]:
            mark(row, "missing_matching_receipt", "unverified")
            continue
        try:
            chronology = [microseconds(row[key]) for key in
                          ("betting_open", "betting_closed", "started", "crashed", "settled") if row[key]]
            start, crash, receipt = (microseconds(row[key]) for key in ("started", "crashed", "receipt"))
        except (TypeError, ValueError, OverflowError):
            mark(row, "invalid_timestamp", "invalid")
            continue
        if chronology != sorted(chronology) or receipt < crash:
            mark(row, "incorrect_event_order", "quarantined")
        elif receipt >= limit or row["result"] is None:
            mark(row, "receipt_outside_cutoff", "unverified")
        elif receipt - crash > rules.late_receipt_seconds * 1_000_000:
            mark(row, "late_receipt", "valid with limitations")
        else:
            item = Round(row["round_id"], start, crash, receipt, row["result"], row["session_id"])
            groups[item.identifier].append((item, row))

    retained = []
    for group in groups.values():
        if len({(item.start, item.crash, item.multiplier) for item, _ in group}) > 1:
            for _, row in group:
                mark(row, "conflicting_round_identifier", "quarantined")
            continue
        group.sort(key=lambda pair: (pair[0].available, pair[0].session))
        retained.append(group[0])
        for _, duplicate in group[1:]:
            mark(duplicate, "duplicate_observation", "duplicate",
                 f"Retained session {group[0][0].session}")

    eligible = []
    gaps = []
    for item, row in sorted(retained, key=lambda pair: (pair[0].start, pair[0].session, pair[0].identifier)):
        previous = eligible[-1] if eligible else None
        if previous and previous.crash >= item.start:
            mark(row, "overlapping_rounds", "quarantined", f"After {previous.identifier}")
            continue
        if previous and item.start - previous.crash > rules.gap_seconds * 1_000_000:
            gaps.append({"previous": previous.identifier, "current": item.identifier,
                         "start": utc_text(previous.crash), "end": utc_text(item.start),
                         "seconds": (item.start - previous.crash) / 1_000_000,
                         "cross_session": previous.session != item.session})
        outcomes["verified"] += 1
        counts[item.session] += 1
        eligible.append(item)

    report = {"cutoff": cutoff, "rules": asdict(rules), "rows_examined": scanned,
              "quality": {key: outcomes[key] for key in QUALITY},
              "reasons": dict(Counter(issue.reason for issue in issues)),
              "gaps": gaps, "last_seen": last_seen,
              "sessions": [{"session": row["id"], "status": row["status"], "started": row["started"],
                            "ended": row["ended"] if row["ended"] and row["ended"] < cutoff else None,
                            "eligible": counts[row["id"]]}
                           for row in db.execute("""SELECT id,status,started,ended FROM capture_sessions
                               WHERE started<? ORDER BY started,id""", (cutoff,))],
              "unscoped_first_seen": db.execute(
                  "SELECT count(*) FROM rounds WHERE julianday(first_seen) IS NULL").fetchone()[0]}
    return eligible, report, issues


def before_cutoff(timestamp, limit):
    try:
        return microseconds(timestamp) < limit
    except (TypeError, ValueError, OverflowError):
        return False


def source_revision(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        raise ValueError(f"Expected capture schema {SCHEMA_VERSION}, found schema {version}.")
    schema = [tuple(row) for row in db.execute("""SELECT type,name,sql FROM sqlite_schema
        WHERE sql IS NOT NULL ORDER BY type,name""")]
    return {"schema_version": version, "schema_sha256": state_digest(schema)}


def quality_report(capture, cutoff=None, *, rules=QualityRules()):
    cutoff = research_cutoff(cutoff)
    with closing(connect(capture, read_only=True)) as db:
        db.execute("BEGIN")
        revision = source_revision(db)
        eligible, report, issues = analyze(db, cutoff, rules)
        features = audit_features(db, cutoff)
        detail = [asdict(issue) for issue in issues]
        normalization, parsed_issues = parsed_normalization(db, cutoff)
        decisions = [dict(issue, disposition="excluded") for issue in detail]
        decisions.extend({"session": row.session, "identifier": row.identifier, "receipt": utc_text(row.available),
                          "reason": "earliest_matching_receipt", "classification": "verified", "disposition": "included"}
                         for row in eligible)
        decision_evidence = {"scope": "development quality rules", "round_count": len(decisions),
                             "round_decisions": decisions, "round_decisions_sha256": state_digest(decisions),
                             "parsed": normalization, "parsed_issues": parsed_issues}
        timeline = build_timeline(cutoff, QUALITY, eligible, detail, report["gaps"], features["issues"],
                                  report["unscoped_first_seen"])
        return dict(report, source_database=revision, issues=detail, timeline=timeline,
                    features=features["summary"], feature_profiles=features["profiles"],
                    feature_issues=features["issues"], decision_evidence=decision_evidence)


def create_dataset(capture, research, cutoff=None, *, rules=QualityRules()):
    from .historical_temporal import announcement_receipt

    cutoff = research_cutoff(cutoff)
    with closing(connect(capture, read_only=True)) as db:
        db.execute("BEGIN")
        revision = source_revision(db)
        eligible, quality, issues = analyze(db, cutoff, rules)
        ingress = original_ingress(db, eligible)
        announcements = {}
        announcement_receipts = {}
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='round_stages'").fetchone():
            limit = microseconds(cutoff)
            for index, item in enumerate(eligible):
                stamp, message, seen = announcement_receipt(db, item, limit)
                if stamp is not None:
                    announcements[str(index)] = [stamp, message]
                    if seen < item.start:
                        announcement_receipts[str(index)] = [seen, message]
    if not eligible:
        raise ValueError("No receipt-qualified development observations were available.")
    dated = {"first_start": utc_text(eligible[0].start), "last_start": utc_text(eligible[-1].start)}
    revision["development_view_sha256"] = state_digest([
        quality["quality"], quality["rules"], [asdict(issue) for issue in issues], fingerprint(eligible)])
    linked_count = sum("normalization" in receipt for receipt in ingress)
    if announcement_receipts:
        version = CAUSAL_ANNOUNCEMENT_MANIFEST_VERSION
    elif announcements:
        version = ANNOUNCEMENT_MANIFEST_VERSION
    else:
        version = MANIFEST_VERSION if linked_count else ORIGINAL_INGRESS_VERSION
    payload = {"version": version,
               "kind": DATASET_KIND, "source_database": revision,
               "date_range": dated, "eligibility": "exact-oncrash-receipts-before-cutoff-v1",
               "excluded": quality["reasons"], "feature_schema": FEATURE_VERSION,
               "fingerprint": fingerprint(eligible), "quality": quality["quality"],
               "research_cutoff": cutoff, "provenance": {"quality_rules": asdict(rules)},
               "observations": [asdict(item) for item in eligible], "ingress": ingress,
               "ingress_sha256": state_digest(ingress)}
    if linked_count:
        payload["normalization_link_count"] = linked_count
    if announcements:
        payload["announcement_clocks"] = announcements
        payload["announcement_sha256"] = state_digest(announcements)
    if announcement_receipts:
        payload["announcement_receipts"] = announcement_receipts
        payload["announcement_receipts_sha256"] = state_digest(announcement_receipts)
    identifier = state_digest(payload)
    initialize(research)
    with transaction(research) as db:
        row = db.execute("SELECT created,payload FROM datasets WHERE id=?", (identifier,)).fetchone()
        if row is None:
            created = utc()
            db.execute("INSERT INTO datasets VALUES (?,?,?)", (identifier, created, canonical(payload)))
        else:
            created = row["created"]
            if row["payload"] != canonical(payload):
                raise ValueError("Dataset payload does not match its identity.")
    return manifest_summary(identifier, created, payload)


def original_ingress(db, observations):
    db.create_function("receipt_instant", 1, receipt_instant, deterministic=True)
    select = f"""
        SELECT (SELECT json_array(m.id,p.ordinal,m.observed,p.body)
                {MATCHING_CRASH_RECEIPTS}
                ORDER BY receipt_instant(m.observed) IS NULL,receipt_instant(m.observed),m.id,p.ordinal LIMIT 1)
        FROM rounds r WHERE r.session_id=? AND r.round_id=?
    """
    receipts = []
    has_normalization = receipts_available(db)
    for observation in observations:
        record = db.execute(select, (observation.session, observation.identifier)).fetchone()
        if record is None or record[0] is None:
            raise ValueError("The selected observation has no matching original receipt.")
        message, ordinal, observed, body = json.loads(record[0])
        if microseconds(observed) != observation.available:
            raise ValueError("The selected observation receipt has an inconsistent timestamp.")
        receipt = {"session": observation.session, "round_id": observation.identifier,
                   "message_id": message, "parsed_ordinal": ordinal,
                   "receipt_utc": utc_text(observation.available), "source": "incoming_signalr_OnCrash",
                   "parsed_body_sha256": state_digest(body)}
        if has_normalization and (link := accepted_decision(db, message, ordinal)) is not None:
            receipt["normalization"] = link
        receipts.append(receipt)
    return receipts


def manifest_summary(identifier, created, payload):
    summary = {"id": identifier, "created": created, "count": len(payload["observations"]),
               **{key: value for key, value in payload.items() if key not in (
                   "observations", "ingress", "announcement_clocks", "announcement_receipts")}}
    if "ingress" in payload:
        summary["original_ingress"] = "recorded"
    if "announcement_clocks" in payload:
        summary["announcement_count"] = len(payload["announcement_clocks"])
    if "announcement_receipts" in payload:
        summary["pre_start_announcement_count"] = len(payload["announcement_receipts"])
    return summary


def decode_dataset(row):
    payload = json.loads(row["payload"])
    if (state_digest(payload) != row["id"] or payload["version"] not in
            (1, ORIGINAL_INGRESS_VERSION, MANIFEST_VERSION, ANNOUNCEMENT_MANIFEST_VERSION, CAUSAL_ANNOUNCEMENT_MANIFEST_VERSION)
            or payload["kind"] != DATASET_KIND or payload["feature_schema"] != FEATURE_VERSION):
        raise ValueError("Dataset is damaged or uses an incompatible schema.")
    observations = tuple(Round(**item) for item in payload["observations"])
    cutoff = microseconds(research_cutoff(payload["research_cutoff"]))
    if (not observations or fingerprint(observations) != payload["fingerprint"]
            or len({row.identifier for row in observations}) != len(observations)
            or any(not item.start <= item.crash <= item.available < cutoff
                   or not isfinite(item.multiplier) or item.multiplier < 1 for item in observations)
            or any(a.crash >= b.start for a, b in zip(observations, observations[1:]))):
        raise ValueError("Dataset failed chronology or fingerprint verification.")
    if payload["version"] >= ORIGINAL_INGRESS_VERSION:
        ingress = payload.get("ingress")
        if (not isinstance(ingress, list) or len(ingress) != len(observations)
                or state_digest(ingress) != payload.get("ingress_sha256")):
            raise ValueError("Dataset original ingress evidence is missing or damaged.")
        links = 0
        for item, receipt in zip(observations, ingress, strict=True):
            if (not isinstance(receipt, dict) or receipt.get("session") != item.session
                    or receipt.get("round_id") != item.identifier or receipt.get("receipt_utc") != utc_text(item.available)
                    or receipt.get("source") != "incoming_signalr_OnCrash"
                    or type(receipt.get("message_id")) is not int or receipt["message_id"] < 1
                    or type(receipt.get("parsed_ordinal")) is not int or receipt["parsed_ordinal"] < 0
                    or not isinstance(receipt.get("parsed_body_sha256"), str)
                    or re.fullmatch("[0-9a-f]{64}", receipt["parsed_body_sha256"]) is None):
                raise ValueError("Dataset original ingress evidence conflicts with the frozen cohort.")
            if "normalization" in receipt:
                if payload["version"] < MANIFEST_VERSION or not valid_accepted_decision(receipt["normalization"]):
                    raise ValueError("Dataset ingress normalization evidence is incompatible.")
                links += 1
        if ((payload["version"] == MANIFEST_VERSION and not links)
                or (payload["version"] >= MANIFEST_VERSION and payload.get("normalization_link_count", 0) != links)):
            raise ValueError("Dataset ingress normalization count is inconsistent.")
    if payload["version"] >= ANNOUNCEMENT_MANIFEST_VERSION:
        clocks = payload.get("announcement_clocks")
        if not isinstance(clocks, dict) or not clocks or state_digest(clocks) != payload.get("announcement_sha256"):
            raise ValueError("Frozen announcements are missing or damaged.")
        for position, entry in clocks.items():
            if (not re.fullmatch(r"0|[1-9][0-9]*", position) or int(position) >= len(observations)
                    or not isinstance(entry, list) or len(entry) != 2 or any(type(value) is not int for value in entry)
                    or not 0 < entry[0] <= observations[int(position)].start or entry[1] < 1):
                raise ValueError("Frozen announcement evidence conflicts with the recorded round.")
        if payload["version"] == CAUSAL_ANNOUNCEMENT_MANIFEST_VERSION:
            receipts = payload.get("announcement_receipts")
            if not isinstance(receipts, dict) or not receipts or state_digest(receipts) != payload.get("announcement_receipts_sha256"):
                raise ValueError("Frozen pre-start announcement receipts are missing or damaged.")
            for position, entry in receipts.items():
                if (position not in clocks or not isinstance(entry, list) or len(entry) != 2
                        or any(type(value) is not int for value in entry) or entry[1] != clocks[position][1]
                        or not clocks[position][0] <= entry[0] < observations[int(position)].start):
                    raise ValueError("A frozen announcement receipt was unavailable at round start.")
    return manifest_summary(row["id"], row["created"], payload), observations


def dataset_lineage(research, identifier):
    """Return original receipt identities for one verified manifest."""
    with closing(connect(research, read_only=True)) as db:
        row = db.execute("SELECT id,created,payload FROM datasets WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Dataset was not found.")
        manifest, _ = decode_dataset(row)
        lineage = {"id": identifier, "fingerprint": manifest["fingerprint"], "cutoff": manifest["research_cutoff"],
                "feature_schema": manifest["feature_schema"], "status": manifest.get("original_ingress", "unavailable_legacy"),
                "original_ingress": json.loads(row["payload"]).get("ingress")}
        if manifest["version"] >= MANIFEST_VERSION:
            count = manifest.get("normalization_link_count", 0)
            lineage.update(normalization_link_count=count, unrecorded_normalization_count=manifest["count"] - count)
        return lineage


def load_dataset(research, identifier, *, include_clocks=False, include_announcement_receipts=False):
    with closing(connect(research, read_only=True)) as db:
        row = db.execute("SELECT id,created,payload FROM datasets WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise ValueError("Dataset was not found.")
        decoded = decode_dataset(row)
        if include_clocks or include_announcement_receipts:
            payload = json.loads(row["payload"])
            if include_clocks:
                decoded = (*decoded, payload.get("announcement_clocks", {}))
            if include_announcement_receipts:
                decoded = (*decoded, payload.get("announcement_receipts", {}))
        return decoded


def list_datasets(research, *, include_start=False):
    if not research.is_file():
        return []
    first = ", json_extract(payload,'$.observations[0].start') AS first_start_us" if include_start else ""
    with closing(connect(research, read_only=True)) as db:
        return [dict(row) for row in db.execute(f"""SELECT id,created,
            json_extract(payload,'$.research_cutoff') AS research_cutoff,
            json_array_length(json_extract(payload,'$.observations')) AS count{first}
            FROM datasets ORDER BY created DESC,id""")]

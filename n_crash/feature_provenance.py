"""Read-only provenance and quarantine findings for stored research features."""

from collections import Counter
from functools import lru_cache
from itertools import groupby, islice
import json
from math import isfinite
import re

from .feature_reference import reference_fingerprint
from .feature_store import VERSION, configuration, reference_rows
from .research_data import FEATURES, microseconds, select_rounds, utc_text

FIELDS = ("session", "round", "feature", "available", "value", "evidence", "cutoff", "input_digest",
          "validation_status")
DIGEST = re.compile(r"[0-9a-f]{64}")
SAFE_LABEL = re.compile(r"[A-Za-z0-9_.:-]{1,120}")


def timestamp(value):
    try:
        return microseconds(value)
    except (TypeError, ValueError, OverflowError):
        return None


def is_digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def label(value):
    if value is None:
        return None
    return value if isinstance(value, str) and SAFE_LABEL.fullmatch(value) else "[invalid identifier]"


def evidence(row, classification, reasons, *, expected=None, observed=None):
    return {"id": row["id"], "session": row["session"], "round": label(row["round"]),
            "feature": label(row["feature"]), "profile": label(row["profile"]),
            "cutoff": row["cutoff"] if timestamp(row["cutoff"]) is not None else None,
            "available": row["available"] if timestamp(row["available"]) is not None else None,
            "input_digest": row["input_digest"] if is_digest(row["input_digest"]) else None,
            "expected_input_digest": expected,
            "validation_status": label(row["validation_status"]), "classification": classification,
            "reasons": reasons, "observed": utc_text(observed) if observed is not None else None}


def profile_reference(db, manifest, limit):
    cutoff = timestamp(manifest["cutoff"])
    if cutoff is None:
        return None, None, "invalid_profile_cutoff"
    if cutoff >= limit:
        return None, None, "profile_outside_audit_cutoff"
    if manifest["feature_version"] != VERSION:
        return None, None, "unsupported_feature_version"
    try:
        options = json.loads(manifest["configuration"])
        session = options["recorded_session"]
        if session is not None and (type(session) is not int or session <= 0):
            raise ValueError("Invalid recorded session")
        if configuration(**options)[1] != manifest["profile"]:
            return None, None, "profile_configuration_mismatch"
    except (ValueError, TypeError, KeyError, OverflowError):
        return None, None, "invalid_profile_configuration"
    rounds, _ = select_rounds(db, manifest["cutoff"], recorded_session=session)
    if len(rounds) != manifest["round_count"] or reference_fingerprint(rounds) != manifest["dataset_hash"]:
        return None, None, "profile_cohort_mismatch"
    return rounds, options["threshold"], "replayed"


def audit_features(db, cutoff):
    """Audit one SQLite snapshot without writing quarantine state or disclosing feature values."""
    limit = microseconds(cutoff)
    parse_time = lru_cache(maxsize=8192)(timestamp)
    findings, profiles = {}, []
    counts = Counter(rows=0, invalid_values=0, incomplete_provenance=0, inconsistent=0)

    def record(row, classification, reasons, expected=None, observed=None):
        key = (row["profile"], row["session"], row["round"], row["feature"], row["id"])
        if key in findings:
            prior = findings[key]
            reasons = list(dict.fromkeys(prior["reasons"] + reasons))
            classification = ("quarantined" if "quarantined" in (classification, prior["classification"])
                              else classification)
        findings[key] = evidence(row, classification, reasons, expected=expected, observed=observed)

    def scan(rows, known_keys=None, profile_status=None):
        in_scope = 0
        for row in rows:
            target = parse_time(row["target_start"])
            seen = parse_time(row["first_seen"])
            feature_cutoff = parse_time(row["cutoff"])
            if row["has_target"]:
                if seen is None or seen >= limit or (target is not None and target >= limit):
                    continue
                if target is None and feature_cutoff is not None and feature_cutoff >= limit:
                    continue
            elif feature_cutoff is None or feature_cutoff >= limit:
                continue
            in_scope += 1
            value = row["value"]
            available = parse_time(row["available"])
            provenance = row["profile"] is not None and is_digest(row["input_digest"])
            flags = []
            if not row["has_target"]:
                flags.append("missing_target_round")
            if value is not None and (type(value) not in (int, float) or not isfinite(value)):
                counts["invalid_values"] += 1
                flags.append("invalid_feature_value")
            if row["available"] is not None and available is None:
                flags.append("invalid_availability")
            if available is not None and (available >= limit or (feature_cutoff is not None and available >= feature_cutoff)):
                flags.append("availability_at_or_after_cutoff")
            if row["profile"] is not None:
                if feature_cutoff is None:
                    flags.append("invalid_feature_cutoff")
                elif target is None or feature_cutoff != target:
                    flags.append("feature_cutoff_differs_from_target")
                state = row["validation_status"]
                if (state == "verified" and (value is None or available is None)
                        or state == "unavailable" and (value is not None or row["available"] is not None)
                        or state not in ("verified", "unavailable")):
                    flags.append("inconsistent_validation_status")
                if row["feature"] not in FEATURES and profile_status == "replayed":
                    flags.append("unregistered_feature")
                if known_keys is not None and (row["session"], row["round"]) not in known_keys:
                    flags.append("round_outside_profile_cohort")
            if flags:
                counts["inconsistent"] += 1
            reasons = flags[:]
            if not provenance:
                counts["incomplete_provenance"] += 1
                reasons.append("legacy_feature_without_profile" if row["profile"] is None else "invalid_input_digest")
            if profile_status and profile_status != "replayed":
                reasons.append(profile_status)
            if reasons:
                quarantine = flags or (row["profile"] is not None and not provenance) or profile_status in (
                    "missing_profile", "invalid_profile_configuration", "profile_configuration_mismatch", "invalid_profile_cutoff")
                observed = next((stamp for stamp in (target, seen, feature_cutoff)
                                 if stamp is not None and stamp < limit), None)
                record(row, "quarantined" if quarantine else "unverified", reasons, observed=observed)
        counts["rows"] += in_scope
        return in_scope

    select = """SELECT f.id,f.session_id AS session,f.round_id AS round,f.name AS feature,
        f.available,f.value,f.evidence,f.cutoff,f.input_digest,f.validation_status,f.profile,
        r.session_id IS NOT NULL AS has_target,r.started AS target_start,r.first_seen
        FROM candidate_features f LEFT JOIN rounds r ON r.session_id=f.session_id AND r.round_id=f.round_id"""
    orphaned = select + """ WHERE f.profile IS NOT NULL AND NOT EXISTS
        (SELECT 1 FROM feature_materializations m WHERE m.profile=f.profile)"""
    scan(db.execute(select + " WHERE f.profile IS NULL"))
    scan(db.execute(orphaned), profile_status="missing_profile")
    for manifest in db.execute("SELECT * FROM feature_materializations ORDER BY profile"):
        profile = manifest["profile"]
        rounds, threshold, status = profile_reference(db, manifest, limit)
        keys = {(row.session, row.identifier) for row in rounds} if rounds is not None else None
        scanned = scan(db.execute(select + " WHERE f.profile=?", (profile,)), keys, status)
        if scanned or rounds is not None:
            profiles.append({"profile": label(profile), "cutoff": manifest["cutoff"] if timestamp(manifest["cutoff"])
                             is not None else None, "reference_status": status, "rows": scanned,
                             "feature_version": label(manifest["feature_version"])})
        if rounds is None:
            continue
        groups = ((key, tuple(rows)) for key, rows in groupby(reference_rows(rounds, threshold), lambda row: row[:2]))
        while batch := list(islice(groups, 128)):
            placeholders = ",".join("(?,?)" for _ in batch)
            arguments = [part for key, _ in batch for part in key]
            query = f"""WITH requested(session, round) AS (VALUES {placeholders})
                SELECT f.id, r.session_id AS session, r.round_id AS round, r.first_seen, f.name AS feature,
                       f.available, f.value, f.evidence, f.cutoff, f.input_digest, f.validation_status, f.profile
                FROM requested q CROSS JOIN rounds r
                  ON r.session_id=q.session AND r.round_id=q.round
                LEFT JOIN candidate_features f
                  ON f.profile=? AND f.session_id=q.session AND f.round_id=q.round"""
            saved, first_seen = {}, {}
            for row in db.execute(query, (*arguments, profile)):
                key = row["session"], row["round"]
                first_seen[key] = row["first_seen"]
                if row["id"] is not None:
                    saved[(*key, row["feature"])] = row
            for key, group in batch:
                if (seen := parse_time(first_seen[key])) is None or seen >= limit:
                    continue
                for expected in group:
                    current = saved.get(expected[:3])
                    if current is None:
                        row = dict(zip(FIELDS, expected), id=None, profile=profile)
                        record(row, "quarantined", ["missing_materialized_feature"], expected[7], parse_time(expected[6]))
                        continue
                    changes = [f"reference_{field}_mismatch" for field, value in zip(FIELDS[3:], expected[3:])
                               if current[field] != value]
                    if changes:
                        record(current, "quarantined", changes, expected[7], parse_time(expected[6]))

    issues = sorted(findings.values(), key=lambda item: (item["id"] is None, item["id"] or 0,
                                                        item["profile"] or "", item["session"] or 0,
                                                        item["round"] or "", item["feature"] or ""))
    counts.update(Counter(item["classification"] for item in issues))
    return {"summary": dict(counts, quarantined=counts["quarantined"], unverified=counts["unverified"]),
            "profiles": profiles, "issues": issues}

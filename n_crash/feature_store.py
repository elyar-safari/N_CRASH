"""Build and verify the versioned, replaceable cache of causal research features."""

import argparse
from collections import deque
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from math import isfinite

from .feature_reference import reference_fingerprint, standard_row
from .leakage import audit_feature_values, canonical
from .research_data import FEATURES, fingerprint, load_rounds, make_features, microseconds, select_rounds, utc_text
from .storage import connect, initialize, utc

VERSION = "standard-causal-1"
CLOCK_FEATURES = frozenset(("hour_sin", "hour_cos", "weekday_sin", "weekday_cos"))


def configuration(threshold, recorded_session):
    if not isfinite(threshold) or threshold <= 1:
        raise ValueError("Choose a finite threshold above 1×.")
    options = {"threshold": float(threshold), "recorded_session": recorded_session}
    profile = sha256(canonical([VERSION, options]).encode()).hexdigest()
    return options, profile


def reconstruct(rounds, threshold):
    """Validate values and strict receipt times before generating the stored evidence."""
    matrix, times = make_features(rounds, threshold)
    if len({row.identifier for row in rounds}) != len(rounds) or any(
        not row.start <= row.crash <= row.available or not isfinite(row.multiplier) or row.multiplier < 1
        for row in rounds
    ) or any(left.crash >= right.start for left, right in zip(rounds, rounds[1:])):
        raise ValueError("Invalid source chronology for materialization.")
    if issues := audit_feature_values(rounds, matrix, times, threshold):
        raise ValueError(issues[0])

    # Keep a separate receipt-ordered ledger for the inputs represented by each row.
    released = deque(maxlen=32)
    ordered = iter(sorted(rounds, key=lambda row: row.available))
    prior = next(ordered, None)
    for row, values, available in zip(rounds, matrix, times, strict=True):
        while prior is not None and prior.available < row.start:
            released.append(prior)
            prior = next(ordered, None)
        eligible = [r for r in released if r.session == row.session and row.start - r.available <= 60_000_000]
        provenance = fingerprint(eligible)
        cutoff = utc_text(row.start)
        for name, value in zip(FEATURES, values, strict=True):
            known = isfinite(value)
            clock = name in CLOCK_FEATURES or (name == "recent_count" and not eligible)
            at = utc_text(row.start - 1) if clock else utc_text(available) if known and available is not None else None
            source = "calendar/cutoff" if clock else "receipt-qualified session history"
            payload = (row.session, row.identifier, name, at, float(value) if known else None, source,
                       cutoff, provenance, "verified" if known else "unavailable")
            yield payload


UPSERT = """INSERT INTO candidate_features(session_id,round_id,name,available,value,evidence,cutoff,input_digest,
                                          validation_status,profile)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(profile,session_id,round_id,name) DO UPDATE SET
                available=excluded.available,value=excluded.value,evidence=excluded.evidence,
                cutoff=excluded.cutoff,input_digest=excluded.input_digest,validation_status=excluded.validation_status
            WHERE available IS NOT excluded.available OR value IS NOT excluded.value
                  OR evidence IS NOT excluded.evidence OR cutoff IS NOT excluded.cutoff
                  OR input_digest IS NOT excluded.input_digest OR validation_status IS NOT excluded.validation_status"""


def materialize(path, *, threshold=5., cutoff=None, recorded_session=None):
    options, profile = configuration(threshold, recorded_session)
    cutoff = utc_text(microseconds(cutoff or utc()))
    initialize(path)
    rounds, _ = load_rounds(path, cutoff, recorded_session=recorded_session)
    data_hash = fingerprint(rounds)
    records = list(reconstruct(rounds, threshold))
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT cutoff FROM feature_materializations WHERE profile=?", (profile,)).fetchone()
        if current and current["cutoff"] > cutoff:
            raise ValueError("This profile already contains a later cutoff. Use a separate database to replay an older one.")
        if fingerprint(load_rounds(path, cutoff, recorded_session=recorded_session)[0]) != data_hash:
            raise ValueError("The source cohort changed during materialization. Retry on a stable cutoff.")
        db.execute("""INSERT INTO feature_materializations VALUES (?,?,?,?,?,?,?,?)
                      ON CONFLICT(profile) DO UPDATE SET dataset_hash=excluded.dataset_hash,cutoff=excluded.cutoff,
                          round_count=excluded.round_count,checked=excluded.checked WHERE
                          dataset_hash IS NOT excluded.dataset_hash OR cutoff IS NOT excluded.cutoff""",
                   (profile, VERSION, data_hash, cutoff, "recorded rounds" if recorded_session is not None
                    else "verified live capture receipts", canonical(options), len(rounds), utc()))
        # Match the capture columns' affinity so the correlated lookup can use both index keys.
        db.execute("""CREATE TEMP TABLE feature_cohort(
            session_id INTEGER NOT NULL,round_id TEXT NOT NULL,PRIMARY KEY(session_id,round_id))""")
        db.executemany("INSERT INTO feature_cohort VALUES (?,?)", ((r.session, r.identifier) for r in rounds))
        prior = db.total_changes
        db.execute("""DELETE FROM candidate_features WHERE profile=? AND NOT EXISTS (
                      SELECT 1 FROM feature_cohort c WHERE c.session_id=candidate_features.session_id
                      AND c.round_id=candidate_features.round_id)""", (profile,))
        db.executemany(UPSERT, ((*record, profile) for record in records))
        cache_changes = db.total_changes - prior
    return {"profile": profile, "rounds": len(rounds), "rows": len(records), "changes": cache_changes,
            "dataset_hash": data_hash, "cutoff": cutoff}


def reference_rows(rounds, threshold):
    ordered = sorted(rounds, key=lambda row: row.available)
    end = 0
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)

    def timestamp(microseconds):
        return (epoch + timedelta(microseconds=microseconds)).isoformat(timespec="microseconds")

    for row in rounds:
        while end < len(ordered) and ordered[end].available < row.start:
            end += 1
        eligible = [prior for prior in ordered[max(0, end - 32):end]
                    if prior.session == row.session and prior.available >= row.start - 60_000_000]
        cutoff = timestamp(row.start)
        last_receipt = timestamp(eligible[-1].available) if eligible else None
        digest = reference_fingerprint(eligible)
        for name, value in zip(FEATURES, standard_row(row.start, eligible, threshold), strict=True):
            known = isfinite(value)
            clock = name in CLOCK_FEATURES or (name == "recent_count" and not eligible)
            available = timestamp(row.start - 1) if clock else last_receipt if known else None
            source = "calendar/cutoff" if clock else "receipt-qualified session history"
            key = (row.session, row.identifier, name)
            yield (*key, available, float(value) if known else None, source, cutoff, digest,
                        "verified" if known else "unavailable")


def cached_rows(db, profile):
    cursor = db.execute("""SELECT session_id,round_id,name,available,value,evidence,cutoff,input_digest,
                           validation_status FROM candidate_features WHERE profile=?""", (profile,))
    return {tuple(row[:3]): tuple(row) for row in cursor}


def verify(path, profile):
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        manifest = db.execute("SELECT * FROM feature_materializations WHERE profile=?", (profile,)).fetchone()
        if not manifest or manifest["feature_version"] != VERSION:
            raise ValueError("Unknown materialization profile or feature version.")
        options = json.loads(manifest["configuration"])
        if configuration(**options)[1] != profile:
            raise ValueError("The materialization profile does not match its configuration.")
        rounds, _ = select_rounds(db, manifest["cutoff"], recorded_session=options["recorded_session"])
        saved = cached_rows(db, profile)
        for expected in reference_rows(rounds, options["threshold"]):
            if saved.pop(expected[:3], None) != expected:
                raise ValueError("Materialized feature differs from independent reference.")
        if saved or len(rounds) != manifest["round_count"] or reference_fingerprint(rounds) != manifest["dataset_hash"]:
            raise ValueError("The cached feature cohort does not match the current source.")
    return {"ok": True, "rounds": len(rounds), "rows": len(rounds) * len(FEATURES)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--threshold", type=float, default=5.)
    parser.add_argument("--cutoff")
    parser.add_argument("--recorded-session", type=int)
    parser.add_argument("--verify", metavar="PROFILE")
    args = parser.parse_args()
    if not args.database.is_file():
        parser.error("Choose an existing capture database or a restored backup.")
    result = (verify(args.database, args.verify) if args.verify else
              materialize(args.database, threshold=args.threshold, cutoff=args.cutoff,
                          recorded_session=args.recorded_session))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()


"""Check that preflight records remain available in live read-only storage."""

import argparse
from contextlib import closing
import json
from pathlib import Path

from n_crash.storage import connect
from n_crash.v4_health import sha256


KEYS = {
    "raw_messages": ("id",),
    "rounds": ("session_id", "round_id"),
    "candidate_features": ("id",),
    "research_runs": ("id",),
    "round_forecasts": ("session_id", "round_id"),
    "experiment_predictions": ("experiment_id", "ordinal"),
}
IMMUTABLE = {
    "research_runs": ("created", "dataset_hash", "cutoff", "model_version", "config", "output", "digest"),
    "candidate_features": ("session_id", "round_id", "name", "available", "value", "evidence",
                           "profile", "cutoff", "input_digest", "validation_status"),
    "round_forecasts": ("created", "threshold", "probability", "method", "trained_rounds", "estimated_multiplier",
                        "baseline_multiplier", "multiplier_method"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with closing(connect(args.capture, read_only=True)) as db:
        db.execute("ATTACH DATABASE ? AS original", (args.snapshot.resolve().as_uri() + "?mode=ro",))
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        integrity = db.execute("PRAGMA main.integrity_check").fetchall()
        fk = db.execute("PRAGMA main.foreign_key_check").fetchone()
        tables = {}
        for table, keys in KEYS.items():
            match = " AND ".join(f"current.{key} IS previous.{key}" for key in keys)
            fields = IMMUTABLE.get(table)
            equality = " AND ".join(f"current.{field} IS previous.{field}" for field in fields) if fields else "1"
            baseline = db.execute(f"SELECT count(*) FROM original.{table}").fetchone()[0]
            preserved = db.execute(f"""SELECT count(*) FROM original.{table} previous
                WHERE EXISTS (SELECT 1 FROM main.{table} current WHERE {match} AND {equality})""").fetchone()[0]
            numbers = {"preflight": baseline, "preserved": preserved,
                       "current": db.execute(f"SELECT count(*) FROM main.{table}").fetchone()[0],
                       "depth": "identity and preserved fields" if fields else "identity"}
            if table == "rounds":
                comparisons = """current.multiplier IS previous.multiplier
                             AND current.evidence IS previous.evidence
                             AND (previous.started IS NULL OR current.started IS previous.started)
                             AND (previous.crashed IS NULL OR current.crashed IS previous.crashed)"""
                completed = db.execute("SELECT count(*) FROM original.rounds WHERE multiplier IS NOT NULL").fetchone()[0]
                same = db.execute(f"""SELECT count(*) FROM original.rounds previous
                    WHERE previous.multiplier IS NOT NULL AND EXISTS (
                    SELECT 1 FROM main.rounds current WHERE {match} AND {comparisons})""").fetchone()[0]
                numbers.update(preflight_completed=completed, same_completed_evidence=same)
            tables[table] = numbers
        result = {"schema_version": db.execute("PRAGMA main.user_version").fetchone()[0],
                  "integrity": [row[0] for row in integrity], "foreign_key_check": fk is None,
                  "preflight_sha256": sha256(args.snapshot), "tables": tables}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    if result["integrity"] != ["ok"] or not result["foreign_key_check"] or any(
            row["preflight"] != row["preserved"] for row in tables.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

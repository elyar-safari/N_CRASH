"""Export a versioned, read-only companion snapshot without Qt or Windows APIs."""

import argparse
from contextlib import closing
import json
from pathlib import Path

from .forecast_records import classify_candidate, read_forecast_records
from .formula_registry import candidate_metadata, definitions
from .storage import connect, utc

CONTRACT_VERSION = "n-crash-companion-1"


def snapshot(path, limit=50):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Choose a completed-round limit from 1 to 500.")
    registry = definitions()
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        rounds = [dict(row) for row in db.execute(
            """SELECT r.round_id AS id,r.started AS started_utc,r.crashed AS completed_utc,r.multiplier,r.occurrence_id
               FROM capture_rounds r JOIN capture_sessions s ON s.id=r.session_id
               WHERE s.source='live' AND r.evidence='Game feed crash result'
                     AND r.started IS NOT NULL AND r.crashed IS NOT NULL AND r.multiplier>=1
                     AND r.quarantined=0 AND r.duplicate_of IS NULL
               ORDER BY r.started DESC,r.session_id DESC LIMIT ?""", (limit,))]
        health = {"schema_version": db.execute("PRAGMA user_version").fetchone()[0],
                  "storage_readable": True, "capture_state": "unreported"}
        stats = {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                 for table in ("rounds","raw_messages","research_runs","candidate_features")}
    archive = next((run["record"] for run in read_forecast_records(path) if run["kind"] == "historical-experiment"), {})
    evaluations = []
    for candidate in archive.get("candidates", ()):
        family, version = candidate_metadata(candidate, archive, registry)
        holdout = candidate.get("holdout", {})
        measured = holdout.get("metrics", {})
        evaluations.append({"id": candidate["id"], "name": candidate.get("method"), "family": family, "version": version,
                            "validation": candidate.get("status"), "type": classify_candidate(
                                dict(candidate, formula_family=family)),
                            "holdout": {k: measured[k] for k in ("rounds","mae","rmse","brier","log_loss") if k in measured},
                            "gain_interval_95": holdout.get("point_test", {}).get("ci95")})
    return {"contract_version": CONTRACT_VERSION, "as_of_utc": utc(), "completed_rounds": rounds,
            "research": {"id": archive.get("id"), "version": archive.get("version"), "results": evaluations},
            "formula_registry": [vars(item) for item in registry.values()], "application_health": health,
            "database_statistics": stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    print(json.dumps(snapshot(args.database, args.limit), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()


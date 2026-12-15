"""Compare incremental feature writes, unchanged retries and full replay on one causal fixture."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from n_crash.feature_store import materialize, verify
from n_crash.storage import connect
from scripts.benchmark_v4_lineage import seed


def clone(source, target):
    with closing(connect(source, read_only=True)) as db, closing(sqlite3.connect(target)) as copied:
        db.backup(copied)


def stored_rows(path, profile):
    with closing(connect(path, read_only=True)) as db:
        return [tuple(row) for row in db.execute("""SELECT id,session_id,round_id,name,available,value,evidence,
            cutoff,input_digest,validation_status FROM candidate_features WHERE profile=? ORDER BY id""", (profile,))]


def measured_materialize(path, cutoff, durations):
    started = perf_counter()
    result = materialize(path, cutoff=cutoff)
    durations.append((perf_counter() - started) * 1_000)
    return result


def benchmark(folder, rounds):
    start = datetime(2025, 1, 1, 12, tzinfo=timezone.utc)
    observed_cutoff = (start + timedelta(seconds=(rounds // 2) * 5 + 3)).isoformat(timespec="microseconds")
    final_cutoff = (start + timedelta(seconds=rounds * 5 + 3)).isoformat(timespec="microseconds")
    durations = {name: [] for name in ("incremental", "idempotent_retry", "full_replay")}
    trials = []
    with TemporaryDirectory(dir=folder) as directory:
        directory = Path(directory)
        capture = directory / "synthetic.sqlite3"
        seed(capture, rounds)
        for repeat in range(3):
            incremental = directory / f"incremental-{repeat}.sqlite3"
            full = directory / f"full-{repeat}.sqlite3"
            clone(capture, incremental)
            clone(capture, full)
            earlier = materialize(incremental, cutoff=observed_cutoff)
            profile = earlier["profile"]
            prior_rows = stored_rows(incremental, profile)
            cases = (("incremental", incremental), ("full_replay", full))
            results = {label: measured_materialize(path, final_cutoff, durations[label])
                       for label, path in (cases if repeat % 2 == 0 else reversed(cases))}
            after_rows = stored_rows(incremental, profile)
            full_rows = stored_rows(full, profile)
            retry = measured_materialize(incremental, final_cutoff, durations["idempotent_retry"])
            advanced, fresh = results["incremental"], results["full_replay"]
            if (not earlier["rows"] or earlier["rounds"] != rounds // 2 or retry["changes"] != 0
                    or prior_rows != after_rows[:len(prior_rows)] or stored_rows(incremental, profile) != after_rows
                    or [row[1:] for row in after_rows] != [row[1:] for row in full_rows]
                    or advanced["rounds"] != rounds or advanced["dataset_hash"] != fresh["dataset_hash"]
                    or advanced["changes"] != fresh["rows"] - earlier["rows"] or fresh["changes"] != fresh["rows"]):
                raise ValueError("Incremental feature persistence diverged from the matched full replay.")
            expected = {"ok": True, "rounds": rounds, "rows": fresh["rows"]}
            if verify(incremental, profile) != expected or verify(full, profile) != expected:
                raise ValueError("The fixture failed independent causal feature reconstruction.")
            trials.append({"initial_rows": earlier["rows"], "incremental_changes": advanced["changes"],
                           "full_replay_changes": fresh["changes"], "retry_changes": retry["changes"],
                           "original_row_ids_preserved": len(prior_rows), "verified_feature_rows": fresh["rows"],
                           "cohort_sha256": fresh["dataset_hash"]})
    return {"rounds": rounds, "initial_cutoff": observed_cutoff, "final_cutoff": final_cutoff,
            "timings": {name: {"median_ms": median(samples), "samples_ms": samples} for name, samples in durations.items()},
            "trials": trials,
            "scope": "Synthetic causal fixture. Incremental persistence suppresses unchanged database writes. "
                     "The materializer reconstructs the full feature cohort on each call."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=4096)
    args = parser.parse_args()
    if args.rounds < 80:
        parser.error("Use at least 80 fixture rounds.")
    result = benchmark(args.output.parent, args.rounds)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)


if __name__ == "__main__":
    main()

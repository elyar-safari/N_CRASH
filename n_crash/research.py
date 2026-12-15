"""Offline research entry point and immutable result storage."""

import argparse
from contextlib import closing
from importlib.metadata import PackageNotFoundError, version
import json
import logging
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from .leakage import canonical, intact_record, record_digest
from .diagnostics import calculation_failure
from .model_provenance import check_fit_provenance, with_fit_provenance
from .research_control import check_cancelled
from .research_data import fingerprint, load_rounds
from .storage import DATA, connect, initialize, utc

ADAPTIVE_VERSION = "adaptive-time-1"
CATALOG_VERSION = "formula-catalog-1"
FORMULA_VERSION = "formula-lab-1"
BENCHMARK_VERSION = "offline-research-2"
PHASE2_VERSION = "offline-phase-2-v1"


def dependency_versions():
    installed = {}
    for name in ("numpy", "scipy", "scikit-learn", "threadpoolctl", "psutil", "catboost", "lightgbm", "xgboost"):
        try:
            installed[name] = version(name)
        except PackageNotFoundError:
            continue
    return installed


def save_run(path, result, configuration, model_version):
    identifier, created = uuid4().hex, utc()
    with closing(connect(path)) as db, db:
        return insert_run(db, identifier, created, result, configuration, model_version)


def insert_run(db, identifier, created, result, configuration, model_version):
    """Append an immutable result using the caller's transaction."""
    result = with_fit_provenance(result, configuration, model_version)
    dataset = result["dataset"]
    dataset_hash, cutoff = dataset["sha256"], dataset["cutoff"]
    config, output = canonical(configuration), canonical(result)
    digest = record_digest(identifier, created, dataset_hash, cutoff, model_version, config, output)
    db.execute("INSERT INTO research_runs VALUES (?,?,?,?,?,?,?,?)",
               (identifier, created, dataset_hash, cutoff, model_version, config, output, digest))
    return dict(result, id=identifier, created=created, version=model_version, configuration=configuration)


def decode_run(row):
    if row is None:
        return None
    if not intact_record(row):
        raise ValueError("The saved research record failed its integrity check.")
    try:
        output = json.loads(row["output"])
        config = json.loads(row["config"])
    except (TypeError, RecursionError) as exc:
        raise ValueError("The saved research record has invalid JSON.") from exc
    if not isinstance(output, dict) or not isinstance(config, dict):
        raise ValueError("The saved research record must contain configuration and result objects.")
    try:
        check_fit_provenance(output, config, row["model_version"])
    except (KeyError, TypeError) as exc:
        raise ValueError("The fitted model provenance is malformed.") from exc
    return dict(output, id=row["id"], created=row["created"], version=row["model_version"],
                configuration=config)


def run_research(path, threshold, cutoff=None, seed=42, optional=False, recorded_session=None, *,
                 sequence_device=None, since=None, cancel=None, development_only=False):
    import math

    if not math.isfinite(threshold) or threshold <= 1:
        raise ValueError("Choose a threshold above 1×.")
    from .research_models import MODEL_VERSION, OPTIONAL_SETTINGS, TREE_SETTINGS, benchmark
    from .research_statistics import statistical_report

    started = perf_counter()
    check_cancelled(cancel)
    if development_only:
        from .datasets import research_cutoff

        cutoff = research_cutoff(cutoff)
    else:
        cutoff = cutoff or utc()
    rounds, exclusions = load_rounds(path, cutoff, recorded_session=recorded_session, since=since,
                                      cutoff_exclusive=development_only)
    dataset_hash = fingerprint(rounds)
    configuration = {
        "threshold": threshold, "seed": seed, "recorded_session": recorded_session,
        "optional_trees": optional, "partitions": [.55, .15, .12, .18],
        "sequence_device": sequence_device,
        "since": since,
        "versions": dependency_versions(), "tree_parameters": TREE_SETTINGS,
        "optional_tree_parameters": OPTIONAL_SETTINGS if optional else {},
        "logistic_c": .3, "statistics_permutations": 399, "paired_resamples": 1999,
    }
    try:
        result = benchmark(rounds, threshold, seed, optional, sequence_device=sequence_device, cancel=cancel)
    except ValueError as exc:
        failure = calculation_failure(exc)
        result = {"status": "rejected", "failure_code": failure.code, "reason": failure.detail}
    result["dataset"] = {"rounds": len(rounds), "excluded": exclusions, "sha256": dataset_hash, "cutoff": cutoff,
                         "since": since}
    if development_only:
        result["dataset"]["cutoff_exclusive"] = True
    if result["status"] == "completed":
        result["statistics"] = statistical_report([row.multiplier for row in rounds], threshold, seed)
    result["seconds"] = perf_counter() - started
    check_cancelled(cancel)
    return save_run(path, result, configuration, MODEL_VERSION)


def latest_result(path):
    with closing(connect(path)) as db:
        row = db.execute("SELECT * FROM research_runs WHERE model_version IN ('offline-research-1','offline-research-2') "
                         "ORDER BY rowid DESC LIMIT 1").fetchone()
    return decode_run(row)


def read_run(path, identifier):
    with closing(connect(path)) as db:
        return decode_run(db.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone())


def verified_runs(path, versions, on_issue=None):
    """Read each immutable record independently. Quarantine only in the read view."""
    placeholders = ",".join("?" for _ in versions)
    with closing(connect(path, read_only=True)) as db:
        for row in db.execute(
            f"SELECT * FROM research_runs WHERE model_version IN ({placeholders}) ORDER BY created DESC,rowid DESC",
            tuple(versions),
        ):
            try:
                yield decode_run(row)
            except (ValueError, TypeError, OverflowError, RecursionError):
                logging.getLogger(__name__).warning("Skipped an invalid immutable research record (row digest or payload)")
                if on_issue:
                    on_issue()


def list_runs(path, model_version, limit=30):
    with closing(connect(path)) as db:
        return [dict(row) for row in db.execute(
            "SELECT id,created FROM research_runs WHERE model_version=? ORDER BY rowid DESC LIMIT ?",
            (model_version, limit),
        )]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATA / "databases" / "capture.sqlite3")
    parser.add_argument("--threshold", type=float, default=2)
    parser.add_argument("--cutoff")
    parser.add_argument("--since", help="Include rounds starting from this ISO 8601 time.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--recorded-session", type=int)
    parser.add_argument("--optional-trees", action="store_true")
    parser.add_argument("--sequence-device", choices=("cpu", "cuda"),
                        help="Include CPU or CUDA sequence models and the CPU HMM.")
    archived = parser.add_mutually_exclusive_group()
    archived.add_argument("--replay-benchmark", nargs=2, metavar=("RUN_ID", "MODEL"),
                          help="Reconstruct a model's archived holdout probabilities from the original capture.")
    archived.add_argument("--benchmark-optimization", metavar="RUN_ID",
                          help="Read verified optimizer settings and stopping evidence from an archived benchmark.")
    args = parser.parse_args()
    if args.benchmark_optimization:
        from .benchmark_replay import read_benchmark_optimization

        try:
            results = read_benchmark_optimization(args.database, args.benchmark_optimization)
        except ValueError as error:
            parser.error(str(error))
    elif args.replay_benchmark:
        from .benchmark_replay import restore_benchmark

        run_id, name = args.replay_benchmark
        try:
            fitted = restore_benchmark(args.database, run_id, name)
            results = {"run_id": run_id, "model": name, "record_sha256": fitted.record_sha256,
                       "state_sha256": fitted.state_sha256, **fitted.replay_capture(args.database)}
        except ValueError as error:
            parser.error(str(error))
    else:
        from .datasets import research_cutoff

        try:
            args.cutoff = research_cutoff(args.cutoff)
        except ValueError as error:
            parser.error(str(error))
        initialize(args.database)
        results = run_research(args.database, args.threshold, args.cutoff, args.seed,
                               args.optional_trees, args.recorded_session, sequence_device=args.sequence_device,
                               since=args.since, development_only=True)
    print(json.dumps(results, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

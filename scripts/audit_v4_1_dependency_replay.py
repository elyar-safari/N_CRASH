"""Reproduce the benchmark replay dtype boundary across two isolated scikit-learn installations."""

import argparse
from dataclasses import replace
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def probe(root, sites, fixture, output, source):
    if not (sys.flags.isolated and sys.flags.no_site):
        raise ValueError("This diagnostic requires Python -I -S.")
    sys.path[:0] = [*(str(p) for p in sites), str(root)]
    import numpy as np
    import scipy
    import sklearn
    from threadpoolctl import threadpool_limits
    from n_crash import research_models
    from n_crash.benchmark_replay import PROBABILITY_TOLERANCE, restore_benchmark
    from n_crash.formula_lab import synthetic_rounds
    from n_crash.research import save_run
    from n_crash.research_data import fingerprint, utc_text
    from n_crash.storage import initialize

    assert (np.__version__, scipy.__version__) == ("2.2.6", "1.15.3")
    assert Path(sklearn.__file__).resolve().is_relative_to(sites[0])
    rounds = synthetic_rounds("known", 19, 420)
    starts = (rounds[0].start + index * 15_000_000 for index in range(len(rounds)))
    rounds = tuple(replace(row, start=start, crash=start + 2_000_000, available=start + 3_000_000,
                           session=1 + (i >= 380)) for i, (row, start) in enumerate(zip(rounds, starts, strict=True)))
    models = ("Logistic regression", "Stacked logistic regression", "Platt calibration", "Isotonic calibration")
    seen = []
    actual_fit = research_models.fit_with_solver_observations

    def observed(model, x, y):
        warnings = actual_fit(model, x, y)
        estimator = model.steps[-1][1] if hasattr(model, "steps") else model
        if isinstance(estimator, research_models.LogisticRegression):
            seen.append({"design_dtype": x.dtype.name, "coefficient_dtype": estimator.coef_.dtype.name})
        return warnings

    research_models.fit_with_solver_observations = observed
    with threadpool_limits(limits=1):
        result = research_models.benchmark(rounds, 2.)
    assert result["status"] == "completed" and result["audit"]["passed"]
    initialize(fixture)
    captured = save_run(fixture, {**result, "dataset": {"rounds": len(rounds), "sha256": fingerprint(rounds),
                        "cutoff": utc_text(rounds[-1].available)}}, {"seed": 42, "threshold": 2.}, research_models.MODEL_VERSION)
    previous_id = json.loads(source.read_bytes())["archive_id"] if source else None
    previous_database = source.with_suffix(".sqlite3") if source else None
    paths = {"new": (fixture, captured["id"])}
    if previous_database:
        paths["previous"] = previous_database, previous_id
    reports = {}
    for scope, (database, identifier) in paths.items():
        before = digest(database)
        for name in models:
            restored = restore_benchmark(database, identifier, name)
            try:
                row = restored.replay_holdout(rounds)
            except ValueError as error:
                if str(error) != "Reconstructed probabilities differ from the archived benchmark holdout.":
                    raise
                reports.setdefault(scope, {})[name] = {"status": "rejected_existing_tolerance"}
            else:
                reports.setdefault(scope, {})[name] = {"status": "reproduced", "holdout_rows": len(row["probabilities"]),
                        "maximum_delta": row["max_absolute_difference"], "archive_trace_verified": row["archive_trace_verified"]}
        assert digest(database) == before
    output.write_text(json.dumps({"scikit_learn": sklearn.__version__, "numpy": np.__version__, "scipy": scipy.__version__,
        "archive_id": captured["id"], "archive_sha256": digest(fixture), "tolerance": PROBABILITY_TOLERANCE,
        "fit_dtypes": seen, "replay": reports}, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("locked", type=Path)
    parser.add_argument("overlay", type=Path)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--fixture", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    locked, overlay = args.locked.resolve(strict=True), args.overlay.resolve(strict=True)
    if args.probe:
        sites = (locked,) if locked == overlay else (overlay, locked)
        probe(root, sites, args.fixture, args.output, args.previous)
        return
    results = {}
    checks = (("locked", locked, None), ("alternate", overlay, "locked"), ("locked-reopen", locked, "alternate"))
    for label, selected, previous in checks:
        output = args.output.parent / (label + ".json")
        cmd = [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()), str(output), str(locked), str(selected),
               "--probe", "--fixture", str(output.with_suffix(".sqlite3"))]
        if previous:
            cmd.extend(("--previous", str(args.output.parent / (previous + ".json"))))
        subprocess.run(cmd, check=True, cwd=root, timeout=90)
        results[label] = json.loads(output.read_bytes())
    for name, row in results.items():
        assert row["tolerance"] == 1e-12, name
    logistic = "Logistic regression"
    assert results["locked"]["scikit_learn"] == results["locked-reopen"]["scikit_learn"] == "1.8.0"
    assert results["alternate"]["scikit_learn"] == "1.9.1"
    assert results["locked"]["fit_dtypes"][0]["coefficient_dtype"] == "float64"
    assert results["alternate"]["fit_dtypes"][0]["coefficient_dtype"] == "float32"
    assert results["locked"]["replay"]["new"][logistic]["maximum_delta"] == 0
    assert results["alternate"]["replay"]["new"][logistic]["status"] == "rejected_existing_tolerance"
    assert results["locked-reopen"]["replay"]["previous"][logistic]["status"] == "rejected_existing_tolerance"
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

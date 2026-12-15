"""Run the preregistered coverage operating-characteristic study on disposable archives."""

import argparse
from hashlib import sha256
from itertools import groupby
import json
from math import ceil, exp, log, sqrt
from pathlib import Path
from random import Random
from statistics import NormalDist, correlation, mean, stdev
import subprocess

from n_crash import experiments, historical_coverage, v4_verification
from n_crash.datasets import load_dataset
from n_crash.research_data import microseconds
from tests.test_registry_calendar import calendar_fixture


PROTOCOL = "docs/verification/v4-1-20261207/SYNTHETIC_COVERAGE_CONTROLS_PROTOCOL.md"
PREREGISTRATION = "8003798"
ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ("exchangeable", "stationary_ar1", "location_shift")
REPLICATES = 24
SHIFT_START = microseconds("2025-06-24T06:00:00+00:00")
CONFIG = experiments.Configuration(size=32, coverage_grid_version=historical_coverage.GRID_VERSION)


def generate(scenario, index):
    seed = 2026120700 + 100 * SCENARIOS.index(scenario) + index
    rng = Random(seed)
    for day in range(28):
        for position in range(80):
            draw = rng.gauss(0, 1)
            z = .85 * z + sqrt(1 - .85**2) * draw if scenario == "stationary_ar1" and position else draw
            yield exp(2 + .25 * z + (1.5 if scenario == "location_shift" and day >= 23 else 0))


def fixture_run(output, scenario, index):
    folder = output / scenario / str(index)
    folder.mkdir(parents=True)
    multipliers = generate(scenario, index)
    capture, research, dataset = calendar_fixture(folder, multiplier_at=lambda _: next(multipliers), days=28)
    assert next(multipliers, None) is None
    capture_sha256 = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(research, dataset["id"])
    job = experiments.create(research, f"Synthetic coverage {scenario} {index}", historical_coverage.METHOD,
                             dataset=dataset["id"], config=CONFIG)
    experiments.request(research, job, "queued")
    assert experiments.run_one(research) == job
    receipt = experiments.read(research, job)
    verified = v4_verification.verify(research, job)
    assert verified["passed"] and verified["checks"]["historical_coverage_references"]
    assert verified["checks"]["exclusive_observation_cutoff"]
    assert load_dataset(research, dataset["id"]) == frozen
    assert sha256(capture.read_bytes()).hexdigest() == capture_sha256
    findings = receipt["result"]["calculation"]["findings"]
    grid = findings["block_length_sensitivity"]
    assert tuple(grid["lengths"]) == historical_coverage.GRID_LENGTHS

    rows = frozen[1]
    holdout_start = findings["partitions"]["holdout"]["first_start_us"]
    holdout = [row for row in rows if row.start >= holdout_start]
    assert len(holdout) == findings["partitions"]["holdout"]["count"]
    shifted_fraction = 0.
    if scenario == "location_shift":
        partition = findings["partitions"]["calibration"]
        assert partition["latest_receipt_us"] < SHIFT_START
        shifted_fraction = sum(row.start >= SHIFT_START for row in holdout) / len(holdout)
        assert shifted_fraction >= .95

    ordinary, shifted = NormalDist(2, .25), NormalDist(3.5, .25)
    targets = {}
    for level, row in findings["coverage"].items():
        low, high = row["interval_log"]
        truth = (1 - shifted_fraction) * (ordinary.cdf(high) - ordinary.cdf(low))
        truth += shifted_fraction * (shifted.cdf(high) - shifted.cdf(low))
        n = findings["partitions"]["calibration"]["count"] + 1
        targets[level] = {
            "coverage": row["coverage"], "iid_reference": ceil(n * int(level) / 100) / n,
            "conditional_marginal_coverage": truth,
            "bounds": {length: entry["coverage"][level]["coverage_block_95"]
                       for length, entry in grid["entries"].items()},
        }
    from math import log
    left, right = [], []
    for _, run in groupby(rows, key=lambda row: row.session):
        sequence = [log(row.multiplier) for row in run]
        left.extend(sequence[:-1])
        right.extend(sequence[1:])
    return {"index": index, "dataset_sha256": dataset["fingerprint"], "capture_sha256": capture_sha256,
            "holdout_sha256": findings["partitions"]["holdout"]["sha256"],
            "result_sha256": receipt["result_sha256"], "reference_count": len(verified["references"]),
            "shifted_fraction": shifted_fraction, "lag_one": correlation(left, right), "targets": targets}


def summarize(rows):
    assert len(rows) == REPLICATES and len({row["dataset_sha256"] for row in rows}) == REPLICATES
    stats = {}
    for level in ("80", "90"):
        targets = [row["targets"][level] for row in rows]
        coverage = [row["coverage"] for row in targets]
        lengths = {}
        for length in map(str, historical_coverage.GRID_LENGTHS):
            available = [(row["bounds"][length], row["conditional_marginal_coverage"])
                         for row in targets if row["bounds"][length] is not None]
            lengths[length] = {"available": len(available),
                               "mean_width": mean(upper - lower for (lower, upper), _ in available) if available else None,
                               "contained": sum(lower <= truth <= upper for (lower, upper), truth in available)}
        stats[level] = {"mean_coverage": mean(coverage), "sd": stdev(coverage),
                        "monte_carlo_se": stdev(coverage) / sqrt(len(coverage)),
                        "iid_reference": mean(row["iid_reference"] for row in targets),
                        "mean_conditional_marginal_coverage": mean(row["conditional_marginal_coverage"] for row in targets),
                        "block_lengths": lengths}
    return {"mean_lag_one": mean(row["lag_one"] for row in rows),
            "mean_shifted_fraction": mean(row["shifted_fraction"] for row in rows), "targets": stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new directory for disposable capture and research archives")
    output = parser.parse_args().output
    protocol = subprocess.check_output(["git", "show", f"{PREREGISTRATION}:{PROTOCOL}"], cwd=ROOT)
    assert (ROOT / PROTOCOL).read_bytes().replace(b"\r\n", b"\n") == protocol.replace(b"\r\n", b"\n")
    output.mkdir(parents=True)
    all_rows = {}
    for scenario in SCENARIOS:
        all_rows[scenario] = [fixture_run(output, scenario, index) for index in range(REPLICATES)]
        print(f"{scenario}: {REPLICATES} verified", flush=True)
    summaries = {scenario: summarize(rows) for scenario, rows in all_rows.items()}
    checks = {
        "iid_lag": abs(summaries["exchangeable"]["mean_lag_one"]) <= .10,
        "iid_coverage": all(abs(row["mean_coverage"] - row["iid_reference"]) <= .025
                            for row in summaries["exchangeable"]["targets"].values()),
        "dependent_lag": .70 <= summaries["stationary_ar1"]["mean_lag_one"] <= .95,
        "shifted_coverage": all(row["mean_coverage"] < .10 for row in summaries["location_shift"]["targets"].values()),
    }
    payload = {"protocol_commit": PREREGISTRATION, "protocol_sha256": sha256(protocol).hexdigest(),
               "checks": checks, "summaries": summaries, "replicates": all_rows}
    (output / "synthetic-coverage-controls.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({"checks": checks, "summaries": summaries}, indent=2))
    return int(not all(checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())

"""Chronological point-forecast check for models using actual pre-start announcements."""

import argparse
import json
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from n_crash.formula_lab import compare_losses
from n_crash.research_data import load_rounds, utc_text
from n_crash.research_statistics import adjusted_pvalues
from n_crash.round_context import ALL_FEATURES, METHODS, fit_context_method, stage_fingerprint, stage_targets, staged_rounds
from n_crash.storage import DATA, utc


def outcomes(fitted, sample, baseline):
    x, actual = stage_targets(sample)
    estimate = np.maximum(1., fitted.predict(x, None)[0])
    gain = abs(actual - baseline) - abs(actual - estimate)
    paired = np.sign(np.where(np.isclose(gain, 0, rtol=0, atol=1e-12), 0., gain))
    return paired, {"closer": int(np.sum(paired > 0)), "tied": int(np.sum(paired == 0)),
                    "farther": int(np.sum(paired < 0))}


def benchmark(path, cutoff):
    rounds, _ = load_rounds(path, cutoff)
    samples = staged_rounds(path, rounds)
    if len(samples) < 360:
        raise ValueError("At least 360 verified rounds with pre-start announcements are required.")
    middle, final = int(.60 * len(samples)), int(.80 * len(samples))
    train = [item for item in samples[:middle] if item[1].available < samples[middle][0]]
    validation = [item for item in samples[middle:final] if item[1].available < samples[final][0]]
    holdout = samples[final:]
    x, y = stage_targets(train)
    baseline = float(np.median(y))
    results, fitted = {}, {}
    with threadpool_limits(limits=1):
        for method in METHODS:
            name, features, _ = method
            fitted[name] = fit_context_method(method, x, y)
            _, score = outcomes(fitted[name], validation, baseline)
            results[name] = {"validation": score, "uses_time_date_and_id": features == ALL_FEATURES}
        combined = [name for name, row in results.items() if row["uses_time_date_and_id"]]
        leader = max(combined, key=lambda name: (results[name]["validation"]["closer"] -
                                                 results[name]["validation"]["farther"]))
        for name, model in fitted.items():
            paired, score = outcomes(model, holdout, baseline)
            results[name].update(holdout=score, test=compare_losses(paired, 42))
    correction = adjusted_pvalues({name: row["test"]["p"] for name, row in results.items()})
    for name, row in results.items():
        row["test"]["p_holm"] = correction[name]
        row["validated"] = correction[name] < .05 and row["test"]["ci95"][0] > 0
    return {"cutoff": cutoff, "verified_rounds": len(rounds), "eligible_announcements": len(samples),
            "stage_sha256": stage_fingerprint(samples), "training_rounds": len(train),
            "validation_rounds": len(validation), "first_validation_announcement": utc_text(validation[0][0]),
            "holdout_rounds": len(holdout), "first_holdout_announcement": utc_text(holdout[0][0]),
            "baseline": baseline, "selected_combined_formula": leader, "models": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATA / "databases" / "capture.sqlite3")
    parser.add_argument("--cutoff")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(benchmark(args.database, args.cutoff or utc()), indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()

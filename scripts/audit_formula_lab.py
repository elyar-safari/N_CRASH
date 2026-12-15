"""Reproduce the formula audit from a copy of the capture database."""

import argparse
from collections import Counter
import csv
from dataclasses import replace
import json
from pathlib import Path

from n_crash.formula_lab import Configuration, Control, experiment, run_formula_lab, synthetic_rounds
from n_crash.point_tolerance import ABSOLUTE, RELATIVE, tolerance_review


def compact(result):
    return {key: value for key, value in result.items() if key != "candidates"} | {
        "candidates": [
            row | {"holdout": {key: value for key, value in row.get("holdout", {}).items()
                               if key not in ("raw_outputs", "point_estimates", "threshold_probabilities")}}
            for row in result["candidates"]
        ]
    }


def summarize(result, *, controls=True):
    return {
        "status": result["status"], "message": result["message"],
        "active_seconds": result.get("active_seconds"),
        "candidates": dict(Counter(row["status"] for row in result["candidates"])),
        "search": result.get("checkpoint", {}).get("search"),
        "validated": [{k: row[k] for k in ("id", "method", "expression", "validated_targets")} |
                      {"mae_gain": row["holdout"]["point_test"]["gain"]}
                      for row in result["candidates"] if row["id"] in result["validated"]] if controls else
        result["validated"],
    }


def accuracy_columns(result, review=None):
    if review is None:
        review = tolerance_review(result, by_range=False, by_date=False)
    columns = {
        "Shared holdout n": "rounds", "Shared holdout MAE": "mae", "Shared baseline MAE": "baseline_mae",
        "Shared MAE gain": "mae_gain", "Shared relative MAE gain (%)": "relative_mae_gain_pct",
        "Exact matches": "exact", "Exact matches (%)": "exact_pct", "Within 0.05× count": "near_exact",
        "Mean relative error (%)": "mean_relative_error_pct", "Overestimated (%)": "overestimate_pct",
        "Underestimated (%)": "underestimate_pct", "Largest absolute error": "max_abs_error",
    }
    fields = [*columns, *(f"Within {value:.2f}× (%)" for value in ABSOLUTE),
              *(f"Within {value:g}% relative (%)" for value in RELATIVE),
              "Repeated corrected MAE gain across dates"]
    values = {row["key"]: [*(row.get(key) for key in columns.values()),
                          *(row.get("absolute_pct", {}).get(str(level)) for level in ABSOLUTE),
                          *(row.get("relative_pct", {}).get(str(level)) for level in RELATIVE),
                          row.get("repeated_mae_gain")] for row in review["formulas"]}
    return fields, values


def leaderboard(path, result):
    fields = ["Formula ID", "Method", "Expression", "Complexity", "Train n", "Validation n", "Calibration n", "Holdout n"]
    fields += [f"{sample} {label}" for sample in ("Train", "Validation", "Holdout")
               for label in ("MAE", "RMSE", "Median AE", "Brier", "Log loss", "ECE")]
    fields += ["Holdout baseline MAE", "Holdout baseline Brier", "Holdout MAE gain", "MAE gain CI lower",
               "MAE gain CI upper", "MAE p Holm", "Holdout Brier gain", "Brier gain CI lower", "Brier gain CI upper",
               "Brier p Holm", "Raw distinct", "Displayed distinct", "Protected rows", "Floored rows", "Status", "Reason"]
    accuracy_fields, accuracy = accuracy_columns(result)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow([*fields, *accuracy_fields])
        for row in result["candidates"]:
            expression = row["expression"]
            if expression.lstrip().startswith(("=", "+", "-", "@")):
                expression = "'" + expression
            counts = row["counts"]
            line = [row["id"], row["method"], expression, row.get("complexity"),
                    *(counts[key] for key in ("train", "validation", "calibration", "holdout"))]
            for sample in ("train", "validation", "holdout"):
                metrics = row.get(sample, {}).get("metrics", {})
                line.extend(metrics.get(key) for key in ("mae", "rmse", "median_ae", "brier", "log_loss", "ece"))
            hold = row.get("holdout", {})
            line.extend(hold.get("baseline", {}).get(key) for key in ("mae", "brier"))
            for name in ("point_test", "probability_test"):
                effect = hold.get(name, {})
                line.extend((effect.get("gain"), *effect.get("ci95", [None, None]), effect.get("p_holm")))
            numerical = hold.get("numerical", {})
            line.extend(numerical.get(key) for key in ("raw_distinct", "display_distinct", "protected_rows", "floored_rows"))
            writer.writerow([*line, row["status"], row["reason"], *accuracy[row["id"]]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path, help="Writable audit copy of the capture database")
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    arguments = parser.parse_args()
    config = Configuration(seconds=240)
    result = run_formula_lab(arguments.database, config, cutoff=arguments.cutoff, control=Control(config.seconds, print))
    print(json.dumps(summarize(result, controls=False)))
    if result["status"] != "completed":
        raise SystemExit(1)
    controls = []
    for kind, seeds in (("known", [42, 97]), ("iid", [11, 19, 37, 42, 53, 71, 97, 123, 163, 201])):
        for seed in seeds:
            local = replace(config, engine="Native", seed=seed, candidates=48, finalists=3)
            replay = experiment(synthetic_rounds(kind, seed), local, Control(local.seconds))
            controls.append({"scenario": kind, "seed": seed, **summarize(replay)})
            print(kind, seed, replay["message"], f'{replay["active_seconds"]:.2f}s', flush=True)
    adapter = replace(config, engine="gplearn", methods=(), candidates=35, finalists=3, seconds=60)
    gplearn = experiment(synthetic_rounds("known", 42), adapter, Control(adapter.seconds))
    print("gplearn", json.dumps(summarize(gplearn)))
    registry = compact(result)
    registry["synthetic_controls"] = controls
    registry["gplearn_comparison"] = summarize(gplearn)
    arguments.output.mkdir(exist_ok=True, parents=True)
    (arguments.output / "FORMULA_REGISTRY.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    arguments.evidence.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
                                  encoding="utf-8")
    leaderboard(arguments.output / "FORMULA_LEADERBOARD.csv", result)
    print(f'Saved immutable formula run {result["id"]} · cohort {result["dataset"]["sha256"]}')


if __name__ == "__main__":
    main()

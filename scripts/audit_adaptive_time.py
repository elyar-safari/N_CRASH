"""Verify the adaptive time laboratory against an archived, writable database copy."""

import argparse
from collections import Counter
import csv
from dataclasses import replace
from datetime import datetime
import json
import math
from pathlib import Path
from statistics import fmean

from n_crash.formula_lab import Configuration, Control, experiment, run_formula_lab, synthetic_rounds
from n_crash.adaptive_time import TIME_LIBRARY
from n_crash.istanbul import ISTANBUL, istanbul
from n_crash.point_tolerance import replay_points
from n_crash.research import ADAPTIVE_VERSION, CATALOG_VERSION, read_run
from n_crash.research_data import load_rounds
from n_crash.temporal_diagnostics import calendar_report, regime_report
from scripts.audit_formula_lab import accuracy_columns


def shifting(seed, count=1440):
    rows = synthetic_rounds("known", seed, count)
    boundary = count // 2
    return [replace(row, multiplier=row.multiplier + (3.5 if i >= boundary else 0.))
            for i, row in enumerate(rows)], boundary


def summarize(result):
    validated = set(result["validated"])
    return {"status": result["status"], "seconds": result["active_seconds"],
            "status_counts": dict(Counter(row["status"] for row in result["candidates"])),
            "validated": [{"method": row["method"], "expression": row["expression"],
                           "targets": row["validated_targets"], "gain": row["holdout"]["point_test"]["gain"]}
                          for row in result["candidates"] if row["id"] in validated]}


def verify_scores(result):
    baseline = result["baseline"]["holdout"]["point"]
    actual = [row["actual"] for row in result["holdout_observations"]]
    checked = 0
    for formula in result["candidates"]:
        holdout = formula.get("holdout")
        if not holdout:
            continue
        assert len(holdout["raw_outputs"]) == len(actual)
        scored = [(a, abs(a - max(1., raw))) for a, raw in zip(actual, holdout["raw_outputs"]) if raw is not None]
        assert len(scored) == holdout["metrics"]["rounds"]
        assert math.isclose(fmean(error for _, error in scored), holdout["metrics"]["mae"], rel_tol=1e-12)
        actual_gain = fmean(abs(a-baseline)-error for a, error in scored)
        assert math.isclose(actual_gain, holdout["point_test"]["gain"], abs_tol=1e-12)
        checked += 1
    return {"formulas": checked, "rounds": len(actual)}


def comparison_csv(path, result, review=None):
    accuracy_fields, accuracy = accuracy_columns(result, review)
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Formula ID", "Method", "Expression", "Version", "Complexity", "Train scored", "Validation scored",
                         "Holdout scored", "Train MAE", "Validation MAE", "Holdout MAE", "Baseline MAE",
                         "Holdout RMSE", "Holdout median AE", "Brier", "Log loss", "ECE", "MAE gain",
                         "MAE gain CI lower", "MAE gain CI upper", "Holm p", "Stable quarters", "Raw distinct",
                         "Status", "Reason", "Holdout eligible", "Holdout coverage", "Validation rank", *accuracy_fields])
        complete = [row for row in result["candidates"]
                    if row.get("validation", {}).get("metrics", {}).get("rounds") == row["counts"]["validation"]]
        ranked = sorted(complete, key=lambda row: (row["validation"]["metrics"]["mae"], row["id"]))
        ranks = {row["id"]: i for i, row in enumerate(ranked, 1)}
        for row in result["candidates"]:
            holdout = row.get("holdout", {})
            metrics = holdout.get("metrics", {})
            test = holdout.get("point_test", {})
            expression = row["expression"]
            if expression.lstrip().startswith(("=", "+", "-", "@")):
                expression = "'" + expression
            writer.writerow([row["id"], row["method"], expression, result["version"], row.get("complexity"),
                             *(row.get(key, {}).get("metrics", {}).get("rounds") for key in ("train", "validation", "holdout")),
                             row.get("train", {}).get("metrics", {}).get("mae"),
                             row.get("validation", {}).get("metrics", {}).get("mae"),
                             metrics.get("mae"), holdout.get("baseline", {}).get("mae"),
                             *(metrics.get(name) for name in ("rmse", "median_ae", "brier", "log_loss", "ece")),
                             test.get("gain"), *test.get("ci95", [None, None]), test.get("p_holm"),
                             sum(x > 0 for x in test["quarter_gains"]) if test else None,
                             holdout.get("numerical", {}).get("raw_distinct"), row["status"], row["reason"],
                             row["counts"]["holdout"], metrics["rounds"] / row["counts"]["holdout"] if metrics else None,
                             ranks.get(row["id"]), *accuracy[row["id"]]])


def csv_outputs(output, result):
    comparison_csv(output / "FORMULA_COMPARISON.csv", result)
    reference = result["baseline"]["holdout"]["point"]
    with (output / "ACTUAL_VS_PREDICTED_RESULTS.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Round ID", "Istanbul date", "Istanbul time", "Actual", "Estimate", "Raw estimate", "Abs. error",
                         "Error percent", "Baseline estimate", "Error gain", "90% low", "90% high", "Formula ID",
                         "Method", "Version", "Simulated cutoff UTC", "Replay generated UTC", "Prediction status"])
        for row in result["candidates"]:
            raw_outputs = row.get("holdout", {}).get("raw_outputs")
            if raw_outputs is None:
                continue
            estimates = replay_points(row, len(result["holdout_observations"]))
            radius = row["uncertainty_radius_90"]
            for observed, raw, estimate in zip(result["holdout_observations"], raw_outputs, estimates, strict=True):
                local = istanbul(observed["started"])
                actual = observed["actual"]
                err = abs(actual-estimate) if estimate is not None else None
                writer.writerow((observed["round_id"], local.date().isoformat(), local.strftime("%H:%M:%S"),
                                 actual, estimate, raw, err, 100*err/actual if err is not None else None, reference,
                                 abs(actual-reference)-err if err is not None else None,
                                 max(1., estimate-radius) if estimate is not None else None,
                                 estimate+radius if estimate is not None else None, row["id"], row["method"],
                                 result["version"], observed["started"], result["replay_generated_at"],
                                 "Scored" if err is not None else "Unsupported inputs"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--catalog", action="store_true")
    parser.add_argument("--run-id", help="Export an already completed adaptive or catalog replay.")
    args = parser.parse_args()
    config = Configuration(adaptive=True, catalog=args.catalog,
                           methods=(*Configuration().methods, *(m.name for m in TIME_LIBRARY)),
                           engine="Native" if args.catalog else Configuration().engine,
                           seconds=600 if args.catalog else 240, candidates=128 if args.catalog else 96,
                           finalists=10 if args.catalog else 5)
    if args.run_id:
        result = read_run(args.database, args.run_id)
        if (not result or result["version"] not in (ADAPTIVE_VERSION, CATALOG_VERSION)
                or result["dataset"]["cutoff"] != args.cutoff):
            raise SystemExit("Saved adaptive run does not match the requested cutoff.")
        config = Configuration(**result["configuration"]["options"])
    else:
        result = run_formula_lab(args.database, config, cutoff=args.cutoff, control=Control(config.seconds, print))
    if result["status"] != "completed":
        raise SystemExit(result["message"])
    checks = verify_scores(result)
    print("Captured:", json.dumps(summarize(result), ensure_ascii=False), flush=True)
    controls = []
    for kind, seeds in (("known", [42, 97]), ("iid", [11, 37, 123]), ("changing", [42])):
        for seed in seeds:
            if kind == "changing":
                rows, boundary = shifting(seed)
            else:
                rows, boundary = synthetic_rounds(kind, seed), None
            local = replace(config, engine="Native", seed=seed, candidates=60, finalists=3)
            sample = experiment(rows, local, Control(local.seconds))
            measurement = summarize(sample)
            measurement.update(kind=kind, seed=seed, rounds=len(rows), planted_change=boundary,
                               validated=[{"method": row["method"], "expression": row["expression"],
                                           "targets": row["validated_targets"]}
                                          for row in sample["candidates"] if row["status"] == "Validated"])
            measurement["detectors"] = {
                name: row.get("indices", []) for name, row in sample["adaptive_diagnostics"]["regimes"]["detectors"].items()
            }
            controls.append(measurement)
            print("Control:", kind, seed, measurement["status_counts"], measurement["detectors"], flush=True)
    rounds, _ = load_rounds(args.database, args.cutoff)
    sensitivity = {width: calendar_report(rounds, width) for width in (5, 15, 30)}
    evidence = {"result": result, "controls": controls, "score_check": checks, "comparison_widths": sensitivity}
    args.evidence.write_text(json.dumps(evidence, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    args.output.mkdir(exist_ok=True, parents=True)
    ledger = {key: value for key, value in result.items() if key not in ("holdout_observations", "holdout_round_ids")}
    ledger["candidates"] = [row | {"holdout": {key: value for key, value in row.get("holdout", {}).items()
                                              if key not in ("raw_outputs", "point_estimates", "threshold_probabilities")}}
                            for row in result["candidates"]]
    (args.output / "FORMULA_LEADERBOARD.json").write_text(
        json.dumps(ledger, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    csv_outputs(args.output, result)
    print(f"Saved immutable captured replay {result['id']} and verified {checks}.", flush=True)


if __name__ == "__main__":
    main()

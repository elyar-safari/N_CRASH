"""Run, replicate, compare, and export offline Phase 2 experiments."""

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from time import perf_counter

from .benchmark_features import training_receipt
from .leakage import audit_training, canonical
from .research import PHASE2_VERSION as VERSION
from .research import dependency_versions, read_run, save_run
from .research_control import check_cancelled
from .replay import ReplayEvent, simulate
from .research_data import FEATURES, fingerprint, fit_partition, load_rounds, make_features, microseconds, split_indices, utc_text
from .scientific_verification import classify, compare_reports
from .storage import DATA, initialize, utc


FAULTS = {"delay_every": 13, "delay_us": 25_000_000, "drop_every": 19}


def hash_json(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def artifact_probabilities(artifact, matrix):
    import numpy as np
    from scipy.special import expit

    if artifact["estimator"] == "constant-v1":
        return np.full(len(matrix), artifact["probability"])
    selected = matrix[:, [tuple(FEATURES).index(name) for name in artifact["features"]]]
    missing = np.isnan(selected)
    filled = np.where(missing, artifact["imputer_fill"], selected)
    augmented = np.column_stack((filled, missing[:, artifact["missing_indicator_indices"]]))
    scaled = (augmented - artifact["scaler_mean"]) / artifact["scaler_scale"]
    return expit(scaled @ artifact["coefficient"] + artifact["intercept"])


def replay_outcomes(rounds, threshold, first_test):
    origin = rounds[0].start
    events = sorted((ReplayEvent(i, row.available - origin, "outcomes", "incoming", None)
                     for i, row in enumerate(rounds)), key=lambda event: (event.elapsed_us, event.ordinal))
    outage_start = rounds[first_test].start - origin
    scheduled = simulate(events, **FAULTS, outage=(outage_start, outage_start + 45_000_000))
    delivered = {event.ordinal: origin + event.elapsed_us for event in scheduled if event.kind == "message"}
    hidden = max(row.available for row in rounds) + FAULTS["delay_us"] + 1
    modified = [replace(row, available=delivered.get(index, hidden)) for index, row in enumerate(rounds)]
    matrix, _ = make_features(modified, threshold)
    return matrix, {"dropped_results": len(rounds) - len(delivered),
                    "delayed_results": sum(when > rounds[index].available for index, when in delivered.items()),
                    "outage_us": 45_000_000}


def run_phase2(path, threshold=2., *, seed=42, cutoff=None, since=None, recorded_session=None,
               max_rounds=30_000, trials=7, time_limit=15., replica=None, optimizer="bounded", cancel=None,
               development_only=False):
    import numpy as np
    from threadpoolctl import threadpool_limits

    from .phase2_models import Phase2SearchCancelled, adversarial_report, explain_model, feature_study, tune
    from .phase2_statistics import bayesian_gain, conformal_report, signal_report
    from .phase2_synthetic import synthetic_report
    from .research_models import FITTING, fit_with_solver_observations, fitted_state, logistic, paired_gain, quality
    from .research_statistics import adjusted_pvalues

    if replica is not None:
        if replica.get("version") != VERSION or not replica.get("artifact") or not since:
            raise ValueError("Replication needs a completed Phase 2 experiment and an explicit new start date.")
        threshold = replica["configuration"]["threshold"]
        seed = replica["configuration"]["seed"]
        trials = replica["configuration"]["trials"]
        time_limit = replica["configuration"]["optimization_seconds"]
        max_rounds = replica["configuration"]["max_rounds"]
        optimizer = replica["configuration"].get("optimizer", "bounded")
        if microseconds(since) <= replica["dataset"]["range_us"][1]:
            raise ValueError("Replication input must start after the original experiment's available outcomes.")
    if (not 1 < threshold <= 1_000_000 or not 1 <= trials <= 9 or not 0 < time_limit <= 120
            or not 300 <= max_rounds <= 60_000 or optimizer not in {"bounded", "optuna"}):
        raise ValueError("Invalid threshold, optimization budget, or dataset size.")
    if development_only:
        from .datasets import research_cutoff

        cutoff = research_cutoff(cutoff)
    else:
        cutoff = utc_text(microseconds(cutoff or utc()))
    since = utc_text(microseconds(since)) if since else None
    if since and microseconds(since) >= microseconds(cutoff):
        raise ValueError("The start must precede the cutoff.")
    start = perf_counter()
    check_cancelled(cancel)
    rounds, excluded = load_rounds(path, cutoff, recorded_session=recorded_session, since=since,
                                   cutoff_exclusive=development_only)
    rounds = rounds[-max_rounds:]
    protocol = {"threshold": threshold, "seed": seed, "trials": trials, "optimization_seconds": time_limit,
                "max_rounds": max_rounds, "estimator": "logistic-interventional-v1",
                "versions": dependency_versions(), "version": VERSION,
                "partitions": [.55, .15, .12, .18], "signal_draws": 199, "replay_disturbances": FAULTS}
    if optimizer == "optuna":
        protocol["optimizer"] = optimizer
    config = dict(protocol, cutoff=cutoff, since=since, recorded_session=recorded_session,
                  replicates=replica["id"] if replica else None)
    result = {"status": "rejected", "dataset": {"rounds": len(rounds), "cutoff": cutoff, "excluded": excluded,
                "sha256": fingerprint(rounds), "range_us": [rounds[0].start, max(row.available for row in rounds)]
                if rounds else None}, "configuration_sha256": hash_json(config), "protocol_sha256": hash_json(protocol)}
    if development_only:
        result["dataset"]["cutoff_exclusive"] = True

    def finish():
        check_cancelled(cancel)
        result["classification"] = classify(result, replica)
        result["seconds"] = perf_counter() - start
        return save_run(path, result, config, VERSION)

    if len(rounds) < 300:
        result["reason"] = "Phase 2 needs at least 300 verified rounds."
        return finish()
    matrix, times = make_features(rounds, threshold)
    partitions, purged = split_indices(rounds)
    audit = audit_training(rounds, times, partitions, feature_names=FEATURES, allowed_features=FEATURES,
                           fit_dependencies=FITTING, matrix=matrix, threshold=threshold, cancel=cancel)
    result["audit"] = audit
    if not audit["passed"] or min(map(len, partitions.values())) < 20:
        result["reason"] = "The provenance audit failed or a partition is too small."
        return finish()
    train, validation, calibration, holdout = (np.asarray(part) for part in partitions.values())
    labels = np.asarray([row.multiplier >= threshold for row in rounds])

    with threadpool_limits(limits=2):
        baseline = float((labels[train].sum() + 1) / (len(train) + 2))
        if replica:
            artifact = replica["artifact"]
            baseline = replica["baseline_probability"]
            result["fixed_model_from"] = replica["id"]
        else:
            result["fitted_inputs"] = {"training_sha256": fingerprint(rounds[index] for index in train),
                                       "feature_selection_sha256": fingerprint(rounds[index] for index in validation),
                                       "training_partition": fit_partition(rounds, train, validation)}
            result["feature_definitions"] = FEATURES
            result["preprocessing"] = {"location": "artifact", "columns": list(FEATURES)}
            try:
                optimization = tune(rounds, matrix, labels, train, trials=trials, time_limit=time_limit,
                                    optimizer=optimizer, seed=seed, cancel=cancel)
            except Phase2SearchCancelled as error:
                result.update(status="cancelled", reason="Phase 2 nested search cancelled before fitting the final classifier.",
                              classification="Cancelled", optimization=error.optimization, seconds=perf_counter() - start)
                error.run_id = save_run(path, result, config, VERSION)["id"]
                raise
            c = optimization["chosen_c"]
            selected, study = feature_study(rounds, matrix, labels, train, validation, c, seed, cancel=cancel)
            result.update(optimization=optimization, feature_study=study)
            check_cancelled(cancel)
            if np.unique(labels[train]).size < 2:
                artifact = {"estimator": "constant-v1", "probability": baseline}
                classifier_solver = {"probability": baseline}
            else:
                train_x, holdout_x = matrix[train][:, selected], matrix[holdout][:, selected]
                model = logistic(c)
                warnings = fit_with_solver_observations(model, train_x, labels[train])
                classifier_solver = fitted_state(model, convergence_warnings=warnings, training_rows=len(train))
                explanation = explain_model(model, train_x, holdout_x, study["features_used"])
                artifact = explanation.pop("artifact")
                result["shap"] = explanation
        artifact_id = hash_json(artifact)
        validation_pred = artifact_probabilities(artifact, matrix[validation])
        train_pred = artifact_probabilities(artifact, matrix[train])
        predicted = artifact_probabilities(artifact, matrix[holdout])
        actual = labels[holdout]
        reference = np.full(len(actual), baseline)
        early, late = np.array_split(np.arange(len(actual)), 2)
        rng = np.random.default_rng(seed)
        in_training = matrix[train]
        detectable = np.isfinite(in_training).any(axis=0)
        scale = np.zeros(matrix.shape[1])
        scale[detectable] = np.nanstd(in_training[:, detectable], axis=0)
        noise = matrix[holdout] + rng.normal(size=matrix[holdout].shape) * (.15 * scale)
        missing = matrix[holdout].copy()
        missing[rng.random(missing.shape) < .10] = np.nan
        replayed, result["outcome_replay"] = replay_outcomes(rounds, threshold, holdout[0])
        evidence = {
            "combined": paired_gain(actual, predicted, reference, seed),
            "early_holdout": paired_gain(actual[early], predicted[early], reference[early], seed),
            "late_holdout": paired_gain(actual[late], predicted[late], reference[late], seed),
            "noisy_features": paired_gain(actual, artifact_probabilities(artifact, noise), reference, seed),
            "missing_features": paired_gain(actual, artifact_probabilities(artifact, missing), reference, seed),
            "replayed_capture_faults": paired_gain(actual, artifact_probabilities(artifact, replayed[holdout]), reference, seed),
        }
        for name, corrected in adjusted_pvalues({name: row["p"] for name, row in evidence.items()}).items():
            evidence[name]["holm_p"] = corrected
        if replica:
            validation_gain = float(np.mean((labels[validation] - baseline) ** 2 -
                                            (labels[validation] - validation_pred) ** 2))
        else:
            validation_gain = float(np.mean((labels[validation] - baseline) ** 2)
                                    - study["validation_brier_full"])
        result.update(
            status="completed", partitions={name: len(rows) for name, rows in partitions.items()}, purged=purged,
            baseline_probability=baseline, evidence=evidence, validation_gain=validation_gain,
            artifact=artifact, artifact_sha256=artifact_id,
            model_id=hash_json([artifact_id, baseline, threshold]),
            metrics={"training": quality(labels[train], train_pred), "validation": quality(labels[validation], validation_pred),
                     "holdout": quality(actual, predicted), "baseline": quality(actual, reference),
                     "mean_absolute_disagreement_with_baseline": float(np.abs(predicted - reference).mean())},
            bayesian=bayesian_gain((actual - reference) ** 2 - (actual - predicted) ** 2),
            adversarial=adversarial_report(rounds, matrix, train, holdout, seed),
        )
    # Keep exploratory conditional tests out of the final holdout and all fitting.
    discovery = np.concatenate((train, validation))
    result["signal"] = signal_report(matrix[discovery], labels[discovery], threshold, seed)
    check_cancelled(cancel)
    result["synthetic"] = synthetic_report(seed, threshold)
    conformal_fit = {}
    result["conformal"] = conformal_report(np.log([row.multiplier for row in rounds]), train, calibration, holdout,
                                           seed, fit=conformal_fit)
    conformal_fit["training_sha256"] = fingerprint(rounds[index] for index in train)
    conformal_fit["calibration_sha256"] = fingerprint(rounds[index] for index in calibration)
    result["fitted_models"] = {"conformal": conformal_fit}
    if result.get("artifact") and not replica:
        result["fitted_models"]["classifier"] = result["artifact"]
        result["fitted_models"]["classifier_solver"] = classifier_solver
        if artifact.get("features"):
            inputs = {name: result["fitted_models"][name] for name in ("classifier", "classifier_solver")}
            result["fitted_inputs"]["training_features"] = training_receipt(rounds, matrix, train, threshold, inputs,
                                                                           columns=artifact["features"])
    result.setdefault("fitted_inputs", {}).setdefault("training_sha256", conformal_fit["training_sha256"])
    result["fitted_inputs"]["conformal_calibration_sha256"] = conformal_fit["calibration_sha256"]
    result.setdefault("feature_definitions", {})
    result["feature_definitions"] = {**result["feature_definitions"], "conformal": "Log of the multiplier"}
    result.setdefault("preprocessing", {"location": "fitted_models", "conformal": "Natural logarithm"})
    coverage = result["conformal"]["holdout"]["90"]["coverage_wilson"]
    result["uncertainty_check"] = {"coverage_compatible": bool(coverage and coverage[0] <= .9 <= coverage[1]),
                                   "method": "90% marginal conformal coverage and Wilson diagnostic on the holdout"}
    return finish()


def report_text(result):
    dataset = result["dataset"]
    lines = ["# N_CRASH Phase 2 experiment", "", f"Run `{result['id']}` · {result['created']}",
             "", f"**{result['classification']}** on {dataset['rounds']:,} rounds.", "",
             f"Dataset SHA-256 `{dataset['sha256']}`", "",
             f"Configuration SHA-256 `{result['configuration_sha256']}`", ""]
    if result["status"] != "completed":
        return "\n".join(lines + [result["reason"], ""])
    evidence = result["evidence"]
    lines.extend(["| Evaluation | Brier gain | Holm p |", "|---|---:|---:|"])
    for name, row in evidence.items():
        lines.append(f"| {name.replace('_', ' ').capitalize()} | {row['brier_improvement']:+.6f} | {row['holm_p']:.4f} |")
    intervals = result["conformal"]["holdout"]["90"]
    lines.extend(["", f"Holdout Brier {result['metrics']['holdout']['brier']:.6f}. "
                  f"Baseline {result['metrics']['baseline']['brier']:.6f}.",
                  "", f"90% conformal interval coverage {intervals['coverage']:.1%}. "
                  f"Mean multiplier width {intervals['mean_width_multiplier']}.",
                  "", f"Adversarial validation AUC {result['adversarial']['auc']:.4f}.",
                  "", f"Artifact SHA-256 `{result['artifact_sha256']}`.",
                  "", "SHAP and ablation describe model behavior on these data. "
                  "Conformal coverage depends on exchangeability. Bayesian results depend on the stated priors.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATA / "databases" / "capture.sqlite3")
    parser.add_argument("--threshold", type=float, default=2.)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--cutoff")
    parser.add_argument("--since")
    parser.add_argument("--recorded-session", type=int)
    parser.add_argument("--max-rounds", type=int, default=30_000)
    parser.add_argument("--trials", type=int, default=7)
    parser.add_argument("--time-limit", type=float, default=15)
    parser.add_argument("--optimizer", choices=("bounded", "optuna"), default="bounded")
    parser.add_argument("--replicate")
    parser.add_argument("--compare", nargs=2)
    parser.add_argument("--optimization-run", metavar="RUN_ID", help="Read archived Phase 2 optimizer evidence.")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.optimization_run:
        from .phase2_optimizer import read_phase2_optimization

        print(json.dumps(read_phase2_optimization(args.database, args.optimization_run), indent=2, allow_nan=False))
        return
    initialize(args.database)

    def read(identifier):
        result = read_run(args.database, identifier)
        if result is None or result["version"] != VERSION:
            parser.error(f"No Phase 2 run with ID {identifier}.")
        return result

    if args.compare:
        print(json.dumps(compare_reports(*(read(identifier) for identifier in args.compare)), indent=2))
        return
    result = run_phase2(args.database, args.threshold, seed=args.seed, cutoff=args.cutoff, since=args.since,
                        recorded_session=args.recorded_session, max_rounds=args.max_rounds, trials=args.trials,
                        time_limit=args.time_limit, optimizer=args.optimizer,
                        replica=read(args.replicate) if args.replicate else None)
    if args.report:
        with args.report.open("x", encoding="utf-8") as output:
            output.write(report_text(result))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

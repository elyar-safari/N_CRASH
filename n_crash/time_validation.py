"""Offline calendar ablation and full-precision replay evidence."""

from collections import Counter
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from math import isfinite
from time import perf_counter

from .live_times import keys
from .model_provenance import numeric_input_identity
from .research import decode_run, save_run
from .research_data import FEATURES, fingerprint, fit_partition, load_rounds, make_features, split_indices
from .statistical_estimators import shrunk_rate
from .storage import connect, utc


VERSION = "istanbul-time-replay-1"
CALENDAR = ("hour_sin", "hour_cos", "weekday_sin", "weekday_cos")
MINIMUM_ROUNDS = 240
MINIMUM_VALIDATION_OR_HOLDOUT = 40
MINIMUM_CALIBRATION = 20
BIN_PRIOR_STRENGTH = 30
STACKING_SETTINGS = {"C": .3, "max_iter": 200}
ENSEMBLE_ERROR_FLOOR = 1e-6


def replay_trace(rows, matrix, prediction, model, generated, evaluated, *, fallback=False, cache="Bypassed"):
    """Record complete numeric values and distinguish equal values from repeated inputs."""
    records = [
        {"round_id": row.identifier, "cutoff_us": row.start,
         "feature_sha256": sha256(features.astype("<f4").tobytes()).hexdigest(),
         "raw_output": float(value), "numeric_precision": "binary64", "model": model}
        for row, features, value in zip(rows, matrix, prediction)
    ]
    return {"model": model, "model_loading": "Fitted in offline replay",
            "feature_generated": generated, "inference_executed": evaluated,
            "cache": cache, "fallback": fallback, "inference_error": None,
            "constant_output": len(records) > 1 and len({row["raw_output"] for row in records}) == 1,
            "unique_outputs": len({row["raw_output"] for row in records}),
            "distinct_features": len({row["feature_sha256"] for row in records}),
            "records": records}


def compare_time_features(rounds, threshold=2., seed=42, *, negative=False, cancel=None, registry_trace=False):
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from .leakage import audit_training
    from .research_control import check_cancelled
    from .research_models import FITTING, factories, fit_predict, fit_with_solver_observations, fitted_state, paired_gain, quality
    from .research_statistics import adjusted_pvalues
    from .sequence_models import HMM, enable_optional_runtime, hmm_predictions, sequence_starts

    if len(rounds) < MINIMUM_ROUNDS:
        return {"status": "rejected", "reason": f"At least {MINIMUM_ROUNDS} verified, timed rounds are needed."}
    matrix, available = make_features(rounds, threshold)
    generated = utc()
    partitions, purged = split_indices(rounds)
    audit = audit_training(rounds, available, partitions, feature_names=FEATURES,
                           allowed_features=FEATURES, fit_dependencies=FITTING, matrix=matrix,
                           threshold=threshold, cancel=cancel)
    if not audit["passed"]:
        return {"status": "rejected", "reason": "Time or feature provenance failed.", "audit": audit}
    train, validation, calibration, held = [np.asarray(part, dtype=int) for part in partitions.values()]
    if min(len(validation), len(held)) < MINIMUM_VALIDATION_OR_HOLDOUT or len(calibration) < MINIMUM_CALIBRATION:
        return {"status": "rejected", "reason": "Too few chronologically eligible replay rows.", "audit": audit}
    score = np.r_[validation, held]
    ensemble_rows = train[len(train) * 4 // 5:]
    ensemble_start = rounds[ensemble_rows[0]].start
    base_train = np.asarray([index for index in train if index < ensemble_rows[0]
                             and rounds[index].available < ensemble_start], dtype=int)
    score_with_ensemble = np.r_[ensemble_rows, score]
    labels = np.asarray([row.multiplier >= threshold for row in rounds])
    baseline = shrunk_rate(labels[train].sum(), len(train))
    if np.unique(labels[base_train]).size < 2:
        return {"status": "rejected", "failure_code": "insufficient-data", "audit": audit,
                "reason": "The time comparison needs both outcome classes in the classifier training prefix.",
                "statistical_baseline": {"method": "Historical frequency", "probability": float(baseline)}}
    predicted = {"Historical frequency": np.full(len(score), baseline)}
    fitted_models = {"Historical frequency": {"probability": float(baseline)}}
    included = [index for index, name in enumerate(FEATURES) if name not in CALENDAR]
    without_time = matrix[:, included]
    comparisons = {}
    candidates, _ = factories(seed, False)
    ensemble = {"no time": [], "Istanbul time": []}
    for name, factory in candidates.items():
        check_cancelled(cancel)
        for suffix, inputs in (("no time", without_time), ("Istanbul time", matrix)):
            key = f"{name} · {suffix}"
            receipt = {}
            probabilities = fit_predict(factory, inputs, labels, base_train, score_with_ensemble,
                                        impute=name != "Logistic regression", receipt=receipt)
            fitted_models[key] = receipt
            ensemble[suffix].append(probabilities[:len(ensemble_rows)])
            predicted[key] = probabilities[len(ensemble_rows):]
        comparisons[f"{name} · Istanbul time"] = f"{name} · no time"
    for suffix in ("no time", "Istanbul time"):
        fitted = np.column_stack(ensemble[suffix])
        scoring = np.column_stack([predicted[f"{name} · {suffix}"] for name in candidates])
        ensemble_labels = labels[ensemble_rows]
        predicted[f"Simple ensemble · {suffix}"] = scoring.mean(axis=1)
        components = [f"{name} · {suffix}" for name in candidates]
        fitted_models[f"Simple ensemble · {suffix}"] = {"components": components}
        weights = 1 / np.maximum(np.mean((fitted - ensemble_labels[:, None]) ** 2, axis=0), ENSEMBLE_ERROR_FLOOR)
        weights /= weights.sum()
        predicted[f"Weighted ensemble · {suffix}"] = scoring @ weights
        fitted_models[f"Weighted ensemble · {suffix}"] = {"components": components, "weights": weights.tolist()}
        if np.unique(ensemble_labels).size == 2:
            check_cancelled(cancel)
            stacked = LogisticRegression(**STACKING_SETTINGS)
            observed = fit_with_solver_observations(stacked, fitted, ensemble_labels)
            check_cancelled(cancel)
            predicted[f"Stacked ensemble · {suffix}"] = stacked.predict_proba(scoring)[:, 1]
            fitted_models[f"Stacked ensemble · {suffix}"] = {
                "components": components,
                **fitted_state(stacked, convergence_warnings=observed, training_rows=len(fitted)),
                "fit_inputs": {"probability_matrix": numeric_input_identity(fitted),
                               "binary_outcome": numeric_input_identity(ensemble_labels.astype(np.uint8))},
            }
            if registry_trace:
                fitted_models[f"Stacked ensemble · {suffix}"]["frozen_training_probabilities"] = fitted.tolist()
    for model in ("Simple ensemble", "Weighted ensemble", "Stacked ensemble"):
        named = f"{model} · Istanbul time"
        if named in predicted:
            comparisons[named] = f"{model} · no time"
    for index, name in ((0, "Hour of day"), (1, "Minute of hour"), (2, "Day of week"), (4, "Time-of-day quarter hour")):
        totals, hits = Counter(), Counter()
        for row in train:
            key = keys(rounds[row].start)[index]
            totals[key] += 1
            hits[key] += bool(labels[row])
        values = [keys(rounds[row].start)[index] for row in score]
        predicted[name] = np.array([shrunk_rate(hits[key], totals[key], prior=baseline, strength=BIN_PRIOR_STRENGTH) for key in values])
        fitted_models[name] = {"counts": dict(totals), "hits": dict(hits), "prior": float(baseline), "strength": BIN_PRIOR_STRENGTH}
        comparisons[name] = "Historical frequency"
    unavailable = {}
    if not negative and not registry_trace:
        enable_optional_runtime()
        try:
            from hmmlearn.hmm import CategoricalHMM
        except (ImportError, OSError):
            unavailable[HMM] = "The optional hmmlearn runtime is unavailable."
        else:
            if np.unique(labels[train]).size > 1:
                fitted_models[HMM] = {}
                predicted[HMM] = hmm_predictions(CategoricalHMM, rounds, labels, train, score,
                                                 sequence_starts(rounds), seed, receipt=fitted_models[HMM])
            else:
                unavailable[HMM] = "The training split contained only one outcome class."
    evaluated = utc()
    report = {}
    for split, rows, portion in (("validation", validation, slice(0, len(validation))),
                                ("holdout", held, slice(len(validation), None))):
        measured = labels[rows]
        metrics = {}
        tests = {}
        for name, values in predicted.items():
            check_cancelled(cancel)
            metrics[name] = quality(measured, values[portion])
            if name != "Historical frequency":
                metrics[name]["baseline_gain"] = paired_gain(
                    measured, values[portion], predicted["Historical frequency"][portion], seed,
                )
        for name, reference in comparisons.items():
            tests[name] = paired_gain(measured, predicted[name][portion], predicted[reference][portion], seed)
        corrections = adjusted_pvalues({name: test["p"] for name, test in tests.items()})
        for name, test in tests.items():
            test.update(holm_p=corrections[name], reference=comparisons[name])
        report[split] = {"models": metrics, "time_tests": tests}
    supported = [name for name in comparisons if all(
        report[split]["time_tests"][name]["holm_p"] < .05
        and report[split]["time_tests"][name]["interval"]["lower"] > 0 for split in report
    )]
    traced = "Logistic regression · Istanbul time"
    result = {"status": "completed", "audit": audit, "threshold": threshold, "seed": seed,
            "partitions": {name: {"count": len(items), "from_us": rounds[items[0]].start,
                                  "to_us": rounds[items[-1]].start} for name, items in partitions.items()},
            "purged": purged, **report, "unavailable": unavailable,
            "fitted_models": fitted_models,
            "feature_definitions": FEATURES,
            "preprocessing": {"columns": list(FEATURES),
                              "no_time_columns": [name for name in FEATURES if name not in CALENDAR],
                              "location": "fitted_models"},
            "fitted_inputs": {"training_sha256": fingerprint(rounds[index] for index in base_train),
                              "ensemble_sha256": fingerprint(rounds[index] for index in ensemble_rows),
                              "frequency_sha256": fingerprint(rounds[index] for index in train),
                              "base_partition": fit_partition(rounds, base_train, ensemble_rows),
                              "ensemble_partition": fit_partition(rounds, ensemble_rows, validation)},
            "fit_protocol": {"base_model_rows": len(base_train), "ensemble_rows": len(ensemble_rows),
                             "ensemble_fit_end_us": max(rounds[i].available for i in ensemble_rows)},
            "supported_on_both": supported, "eligible_for_live": False,
            "diagnostics": replay_trace([rounds[index] for index in held], matrix[held],
                                        predicted[traced][len(validation):], traced, generated, evaluated)}
    if registry_trace:
        result["holdout_replay"] = {"round_ids": [rounds[index].identifier for index in held],
                                    "probabilities": {name: values[len(validation):].tolist() for name, values in predicted.items()}}
    return result


def run_time_validation(path, threshold=2., seed=42, *, recorded_session=None, cutoff=None, cancel=None,
                        development_only=False):
    import numpy as np
    from threadpoolctl import threadpool_limits

    if not isfinite(threshold) or threshold <= 1:
        raise ValueError("Choose a threshold above 1×.")
    started = perf_counter()
    if development_only:
        from .datasets import research_cutoff

        cutoff = research_cutoff(cutoff)
    else:
        cutoff = cutoff or utc()
    rounds, exclusions = load_rounds(path, cutoff, recorded_session=recorded_session,
                                     cutoff_exclusive=development_only)
    with threadpool_limits(limits=2):
        result = compare_time_features(rounds, threshold, seed, cancel=cancel)
        if result["status"] == "completed":
            rng = np.random.default_rng(np.random.SeedSequence([seed, 731]))
            simulated = [replace(row, multiplier=float(value)) for row, value in
                         zip(rounds, 1 + rng.exponential(1.45, len(rounds)))]
            result["independent_control"] = compare_time_features(simulated, threshold, seed, negative=True, cancel=cancel)
    result["dataset"] = {"rounds": len(rounds), "excluded": exclusions, "sha256": fingerprint(rounds), "cutoff": cutoff}
    if development_only:
        result["dataset"]["cutoff_exclusive"] = True
    result["seconds"] = perf_counter() - started
    return save_run(path, result, {"threshold": threshold, "seed": seed, "cutoff": cutoff,
                                  "recorded_session": recorded_session}, VERSION)


def latest_time_validation(path):
    with closing(connect(path)) as db:
        row = db.execute("""SELECT * FROM research_runs WHERE model_version=?
                            AND json_extract(output,'$.status')='completed' ORDER BY rowid DESC LIMIT 1""", (VERSION,))
        return decode_run(row.fetchone())

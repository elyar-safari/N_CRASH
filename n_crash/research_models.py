from base64 import b64encode
import json
import math
from importlib.metadata import version
from importlib.util import find_spec
from zlib import compress

import numpy as np
from scipy import stats
from sklearn.ensemble import ExtraTreesClassifier, IsolationForest, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

from .analysis import bootstrap_interval
from .benchmark_features import training_receipt
from .diagnostics import InsufficientData, calculation_failure
from .drift_monitor import drift_alerts
from .leakage import audit_training
from .model_provenance import numeric_input_identity
from .optimizer_evidence import (fitted_optimizer, logistic_stopping, observe_convergence_warnings, receipt as optimizer_receipt,
                                 tree_stopping)
from .research import BENCHMARK_VERSION as MODEL_VERSION
from .research_control import check_cancelled
from .research_data import FEATURES, fingerprint, fit_partition, make_features, split_indices
from .research_statistics import adjusted_pvalues
from .statistical_estimators import shrunk_rate


FITTING = {"model": ("train",), "selection": ("train", "validation"),
           "calibration": ("train", "validation", "calibration")}
TREE_SETTINGS = {"n_estimators": 48, "max_depth": 6, "min_samples_leaf": 20, "n_jobs": 2}
OPTIONAL_SETTINGS = {
    "CatBoost": {"iterations": 48, "depth": 5, "verbose": False, "thread_count": 2, "allow_writing_files": False},
    "LightGBM": {"n_estimators": 48, "max_depth": 5, "n_jobs": 2, "verbosity": -1},
    "XGBoost": {"n_estimators": 48, "max_depth": 4, "n_jobs": 2, "eval_metric": "logloss"},
}
BASELINE = "Historical frequency"
RANDOM_REFERENCE = "Independent random reference"
LOGISTIC_STRENGTH = {"Logistic regression": .3, "Stacked logistic regression": .3, "Platt calibration": 1.}
LOGISTIC_ITERATIONS = 200
MINIMUM_ROUNDS = 160
MINIMUM_PARTITION = 10


def probability_logit(values):
    values = np.clip(values, 1e-8, 1 - 1e-8)
    return np.log(values / (1 - values)).reshape(-1, 1)


def logistic(c=LOGISTIC_STRENGTH["Logistic regression"]):
    return make_pipeline(SimpleImputer(strategy="constant", fill_value=0, add_indicator=True, keep_empty_features=True),
                         StandardScaler(), LogisticRegression(C=c, max_iter=LOGISTIC_ITERATIONS))


def factories(seed, optional):
    models = {
        "Logistic regression": logistic,
        "Random forest": lambda: RandomForestClassifier(random_state=seed, **TREE_SETTINGS),
        "Extra trees": lambda: ExtraTreesClassifier(random_state=seed, **TREE_SETTINGS),
    }
    unavailable = []
    if optional:
        imports = {"CatBoost": ("catboost", "CatBoostClassifier"),
                   "LightGBM": ("lightgbm", "LGBMClassifier"),
                   "XGBoost": ("xgboost", "XGBClassifier")}
        from importlib import import_module

        for name, (module, class_name) in imports.items():
            if not find_spec(module):
                unavailable.append(name)
                continue
            settings = dict(OPTIONAL_SETTINGS[name])
            settings["random_seed" if name == "CatBoost" else "random_state"] = seed
            cls = getattr(import_module(module), class_name)
            models[name] = lambda cls=cls, settings=settings: cls(**settings)
    return models, unavailable


def fit_with_solver_observations(model, matrix, labels):
    estimator = model.steps[-1][1] if isinstance(model, Pipeline) else model
    if not isinstance(estimator, LogisticRegression):
        model.fit(matrix, labels)
        return None
    with observe_convergence_warnings() as observed:
        model.fit(matrix, labels)
    return observed


def tree_optimization(provider, budget, effective, rounds, training_rows, *, best=None, early=False, history=None):
    settings = {"provider": provider, "requested_rounds": budget, "effective": effective, "training_rows": training_rows}
    return optimizer_receipt("tree", settings, tree_stopping(budget, rounds, best, early, history or {}))


def fitted_state(model, *, convergence_warnings=None, training_rows=None):
    """Return fitted numerical state as inert archive data."""
    if isinstance(model, Pipeline):
        return {name: fitted_state(step, convergence_warnings=convergence_warnings, training_rows=training_rows)
                for name, step in model.steps}
    if isinstance(model, SimpleImputer):
        return {"fill": [float(value) if np.isfinite(value) else None for value in model.statistics_],
                "missing_indicators": model.indicator_.features_.tolist()}
    if isinstance(model, StandardScaler):
        return {"mean": model.mean_.tolist(), "scale": model.scale_.tolist()}
    if isinstance(model, LogisticRegression):
        settings = model.get_params(deep=False)
        iterations = model.n_iter_.tolist()
        optimization = optimizer_receipt("logistic", settings, logistic_stopping(settings, iterations, convergence_warnings))
        return {"coefficients": model.coef_.tolist(), "intercept": model.intercept_.tolist(),
                "classes": model.classes_.tolist(), "iterations": iterations,
                "iteration_limit": model.max_iter, "tolerance": model.tol, "solver": model.solver, "c": model.C,
                "optimization": optimization}
    if isinstance(model, IsotonicRegression):
        state = {"inputs": model.X_thresholds_.tolist(), "outputs": model.y_thresholds_.tolist()}
        if training_rows is not None:
            settings = {"effective": model.get_params(deep=False), "backend_version": version("scikit-learn"),
                        "training_rows": training_rows, "precision": model.X_thresholds_.dtype.name,
                        "objective": "nondecreasing least squares"}
            stopping = {"status": "pool_adjacent_violators_solution", "iterations": None, "knots": len(state["inputs"])}
            state["optimization"] = fitted_optimizer("isotonic", settings, stopping, state)
        return state
    if isinstance(model, (RandomForestClassifier, ExtraTreesClassifier)):
        trees = []
        for estimator in model.estimators_:
            tree = estimator.tree_
            trees.append({"left": tree.children_left.tolist(), "right": tree.children_right.tolist(),
                          "feature": tree.feature.tolist(), "threshold": tree.threshold.tolist(),
                          "missing_goes_left": tree.missing_go_to_left.tolist(), "value": tree.value.tolist()})
        optimization = tree_optimization(type(model).__name__, model.n_estimators, model.get_params(deep=False),
                                         len(trees), training_rows)
        return {"classes": model.classes_.tolist(), "trees": trees, "optimization": optimization}
    if type(model).__module__.startswith("xgboost."):
        booster = model.get_booster()
        optimization = tree_optimization("XGBoost", model.get_num_boosting_rounds(), json.loads(booster.save_config()),
                                         booster.num_boosted_rounds(), training_rows,
                                         best=getattr(model, "best_iteration", None), early=bool(model.early_stopping_rounds),
                                         history=getattr(model, "evals_result_", None))
        return {"format": "xgboost-ubj", "state_base64": b64encode(booster.save_raw()).decode("ascii"),
                "optimization": optimization}
    if type(model).__module__.startswith("catboost."):
        effective = model.get_all_params()
        best = model.get_best_iteration()
        optimization = tree_optimization("CatBoost", int(effective["iterations"]), effective, int(model.tree_count_),
                                         training_rows, best=None if best is None or best < 0 else int(best),
                                         early=bool(model.get_param("early_stopping_rounds") or model.get_param("od_wait")),
                                         history=model.get_evals_result())
        return {"format": "catboost-cbm", "state_base64": b64encode(model._serialize_model()).decode("ascii"),
                "optimization": optimization}
    if type(model).__module__.startswith("lightgbm."):
        best = model.best_iteration_
        effective = dict(model.booster_.params)
        early = bool(best or any(effective.get(name) for name in ("early_stopping_round", "early_stopping_rounds")))
        optimization = tree_optimization("LightGBM", model.n_estimators, effective,
                                         model.booster_.current_iteration(), training_rows,
                                         best=best or None, early=early, history=model.evals_result_)
        return {"format": "lightgbm-text", "state": model.booster_.model_to_string(), "optimization": optimization}
    raise NotImplementedError("This classifier has no registered fit-state format.")


def fit_predict(factory, matrix, target, train, score, *, impute=False, receipt=None):
    labels = target[train]
    if np.unique(labels).size < 2:
        raise InsufficientData("Classifier training requires both outcome classes.")
    model = factory()
    if impute:
        model = make_pipeline(SimpleImputer(strategy="constant", fill_value=0, add_indicator=True), model)
    if receipt is None:
        model.fit(matrix[train], labels)
    else:
        observed = fit_with_solver_observations(model, matrix[train], labels)
        receipt.update(fitted_state(model, convergence_warnings=observed, training_rows=len(labels)))
    return model.predict_proba(matrix[score])[:, 1]


def quality(actual, predictions):
    probability = np.clip(np.asarray(predictions, dtype=float), 1e-8, 1 - 1e-8)
    positive = probability >= .5
    true_positive = int(np.sum(positive & actual))
    precision = true_positive / int(positive.sum()) if positive.any() else None
    recall = true_positive / int(actual.sum()) if actual.any() else None
    f1 = 2 * true_positive / (int(positive.sum()) + int(actual.sum())) if positive.any() or actual.any() else None
    bins = np.minimum(9, (probability * 10).astype(int))
    reliability = []
    calibration_error = 0.0
    for bucket in range(10):
        chosen = bins == bucket
        count = int(chosen.sum())
        if not count:
            continue
        expected, measured = float(probability[chosen].mean()), float(actual[chosen].mean())
        adjustment = 1.96 ** 2 / count
        center = (measured + adjustment / 2) / (1 + adjustment)
        radius = 1.96 * math.sqrt((measured * (1 - measured) + adjustment / 4) / count) / (1 + adjustment)
        reliability.append({"rounds": count, "predicted": expected, "observed": measured,
                            "observed_interval": [max(0., center - radius), min(1., center + radius)]})
        calibration_error += count / len(actual) * abs(expected - measured)
    return {
        "rounds": len(actual), "brier": float(np.mean((actual - probability) ** 2)),
        "log_loss": float(-np.mean(np.where(actual, np.log(probability), np.log1p(-probability)))),
        "roc_auc": float(roc_auc_score(actual, probability)) if np.unique(actual).size == 2 else None,
        "precision": precision, "recall": recall, "f1": f1, "ece": calibration_error, "reliability": reliability,
    }


def paired_gain(actual, candidate, baseline, seed):
    differences = (actual - baseline) ** 2 - (actual - candidate) ** 2
    width = max(2, round(len(actual) ** (1 / 3)))
    blocks = np.add.reduceat(differences, np.arange(0, len(actual), width))
    total = blocks.sum()
    rng = np.random.default_rng(seed)
    above = sum(np.dot(blocks, rng.choice((-1, 1), size=len(blocks))) >= total - 1e-14 for _ in range(1999))
    return {"brier_improvement": float(differences.mean()), "p": (1 + above) / 2000,
            "interval": bootstrap_interval(differences.tolist(), seed, 600)}


def walk_forward_metrics(rounds, matrix, target, validation, seed):
    results = {}
    for mode in ("expanding", "rolling"):
        predicted, expected, reference = [], [], []
        fitted_folds = []
        for fold in np.array_split(validation, 3):
            if not len(fold):
                continue
            boundary = rounds[fold[0]].start
            first = max(0, int(fold[0]) - 1000) if mode == "rolling" else 0
            train = [index for index in range(first, fold[0]) if rounds[index].available < boundary]
            if len(train) < 20 or np.unique(target[train]).size < 2:
                continue
            fitted = {}
            predicted.extend(fit_predict(logistic, matrix, target, train, fold, receipt=fitted))
            expected.extend(target[fold])
            prior = float((target[train].sum() + 1) / (len(train) + 2))
            reference.extend(np.full(len(fold), prior))
            fitted_folds.append({"partition": fit_partition(rounds, train, fold), "fitted": fitted,
                                 "baseline_probability": prior})
        if predicted:
            actual = np.asarray(expected)
            results[mode] = {"model": quality(actual, predicted), "baseline": quality(actual, reference),
                             "fitted_folds": fitted_folds}
    return results


def data_drift(matrix, target, train, holdout, probabilities, seed):
    drift = {}
    for index, name in enumerate(FEATURES):
        before, after = matrix[train, index], matrix[holdout, index]
        valid_before, valid_after = before[np.isfinite(before)], after[np.isfinite(after)]
        if len(valid_before) >= 20 and len(valid_after) >= 20:
            ks = stats.ks_2samp(valid_before, valid_after, method="asymp")
            drift[name] = {"distance": float(ks.statistic), "p": float(ks.pvalue),
                           "missing_rate_change": float(1 - len(valid_after) / len(after)
                                                        - (1 - len(valid_before) / len(before)))}
    for name, corrected in adjusted_pvalues({name: row["p"] for name, row in drift.items()}).items():
        drift[name]["holm_p"] = corrected
    def native_array(values):
        return np.ascontiguousarray(np.nan_to_num(values, nan=0.), dtype="<f4")

    training = native_array(matrix[train])
    scoring = native_array(matrix[holdout])
    isolation = IsolationForest(n_estimators=48, max_samples=256, contamination=.02, random_state=seed, n_jobs=2)
    with observe_convergence_warnings(UserWarning) as warnings:
        isolation.fit(training)
    state = {"offset": float(isolation.offset_), "max_samples": isolation.max_samples_, "seed": seed,
             "preprocessing": "Non-finite input replaced by zero for missing NaN",
             "trees": [{"left": tree.tree_.children_left.tolist(), "right": tree.tree_.children_right.tolist(),
                        "feature": tree.tree_.feature.tolist(), "threshold": tree.tree_.threshold.tolist(),
                        "counts": tree.tree_.n_node_samples.tolist(), "columns": columns.tolist()}
                       for tree, columns in zip(isolation.estimators_, isolation.estimators_features_, strict=True)]}

    def archive_input(array):
        return {**numeric_input_identity(array), "codec": "zlib-binary32-le", "bytes_base64":
                b64encode(compress(array.tobytes(), level=3)).decode("ascii")}

    flags = isolation.predict(scoring) < 0
    optimizer = fitted_optimizer("benchmark_isolation", {"effective": isolation.get_params(deep=False),
                                   "resolved_max_samples": int(isolation.max_samples_), "columns": list(FEATURES),
                                   "precision": "float32", "fit_side": "training", "score_side": "holdout",
                                   "training_matrix": archive_input(training), "scoring_matrix": archive_input(scoring),
                                   "holdout_flags": numeric_input_identity(flags.astype(np.uint8))},
                                 {**tree_stopping(isolation.n_estimators, len(state["trees"]), None, False, {}),
                                  "native_warnings": warnings}, state)
    train_lag = matrix[train, 0]
    finite = train_lag[np.isfinite(train_lag)]
    outliers = 0
    if len(finite) >= 20:
        lower, upper = np.quantile(finite, [.25, .75])
        outliers = int(np.sum((matrix[holdout, 0] > upper + 3 * (upper - lower))
                              | (matrix[holdout, 0] < lower - 3 * (upper - lower))))
    y = target[holdout]
    middle = len(y) // 2
    return {
        "feature_ks": drift, "threshold_rate_train": float(target[train].mean()),
        "threshold_rate_holdout": float(y.mean()),
        "isolation_forest_flags": int(flags.sum()), "fitted_isolation": state, "isolation_optimization": optimizer,
        "robust_lag_outliers": outliers,
        "first_holdout_half": quality(y[:middle], probabilities[:middle]),
        "second_holdout_half": quality(y[middle:], probabilities[middle:]),
        "monitor": drift_alerts(y, probabilities, seed),
    }


def benchmark(rounds, threshold, seed=42, optional=False, *, sequence_device=None, cancel=None, reference_trace=False):
    if sequence_device not in (None, "cpu", "cuda"):
        raise ValueError("Choose CPU or CUDA for sequence models.")
    if len(rounds) < MINIMUM_ROUNDS:
        raise ValueError(f"At least {MINIMUM_ROUNDS} verified rounds are needed for the four-part benchmark.")
    matrix, times = make_features(rounds, threshold)
    partitions, purged = split_indices(rounds)
    audit = audit_training(rounds, times, partitions, feature_names=FEATURES,
                           allowed_features=FEATURES, fit_dependencies=FITTING, matrix=matrix,
                           threshold=threshold, cancel=cancel)
    if not audit["passed"]:
        return {"audit": audit, "status": "rejected"}
    if min(len(part) for part in partitions.values()) < MINIMUM_PARTITION:
        return {"audit": audit, "status": "rejected", "reason": "Too few rounds after the temporal purge."}
    train, validation, calibration, holdout = partitions.values()
    target = np.asarray([row.multiplier >= threshold for row in rounds], dtype=bool)
    smoothed = float(shrunk_rate(target[train].sum(), len(train)))
    baseline_only = {"method": BASELINE, "probability": smoothed, "training_rounds": len(train)}
    if np.unique(target[train]).size < 2:
        return {"status": "rejected", "failure_code": "insufficient-data", "audit": audit,
                "reason": "Classifier training requires both outcome classes. Only the statistical baseline is available.",
                "statistical_baseline": baseline_only}
    learned, unavailable = factories(seed, optional)
    scoring = np.asarray([*train, *validation, *calibration, *holdout])
    split = np.cumsum([len(train), len(validation), len(calibration)])
    predictions, failed, fitted_models = {}, {}, {}
    for name, factory in learned.items():
        check_cancelled(cancel)
        try:
            receipt = {}
            predictions[name] = np.split(
                fit_predict(factory, matrix, target, train, scoring, impute=name != "Logistic regression", receipt=receipt), split,
            )
            fitted_models[name] = receipt
        except Exception as error:
            failure = calculation_failure(error)
            if failure.code == "cancelled":
                raise
            failed[name] = {"code": failure.code, "detail": failure.detail}
    direct_fits = fitted_models.copy()
    sequential = {}
    if sequence_device:
        from .sequence_models import sequence_predictions

        values, missing, sequential = sequence_predictions(
            rounds, matrix, target, train, scoring, sequence_device, seed, cancel,
        )
        sequential["unavailable"] = missing
        fitted_models.update(sequential.pop("fitted_models"))
        predictions.update({name: np.split(probabilities, split) for name, probabilities in values.items()})
    base_names = list(predictions)
    if not base_names:
        return {"status": "rejected", "failure_code": "unavailable", "audit": audit,
                "reason": "No experimental classifiers could be fitted. Only the statistical baseline is available.",
                "statistical_baseline": baseline_only, "model_failures": failed}
    empirical = float(target[train].mean())
    for name, probability in ((BASELINE, smoothed), ("Empirical distribution", empirical)):
        predictions[name] = [np.full(len(part), probability) for part in partitions.values()]
        fitted_models[name] = {"probability": probability}
    stacks = [np.column_stack([predictions[name][index] for name in base_names]) for index in range(4)]
    halfway = len(validation) // 2
    selection = target[validation][halfway:]
    ensemble_end = rounds[validation[halfway]].start
    ensemble_indices = [index for index in range(halfway) if rounds[validation[index]].available < ensemble_end]
    if not ensemble_indices:
        return {"audit": audit, "status": "rejected", "reason": "The ensemble fit partition is empty after purging."}
    fit_labels = target[validation][ensemble_indices]
    ensemble_fit = stacks[1][ensemble_indices]
    scores = np.mean((ensemble_fit - fit_labels[:, None]) ** 2, axis=0)
    weights = 1 / np.maximum(scores, 1e-6)
    weights /= weights.sum()
    predictions["Simple average"] = [stack.mean(axis=1) for stack in stacks]
    predictions["Weighted average"] = [stack @ weights for stack in stacks]
    fitted_models["Simple average"] = {"components": base_names}
    fitted_models["Weighted average"] = {"components": base_names, "weights": weights.tolist()}
    if np.unique(fit_labels).size == 2:
        stacker = LogisticRegression(C=LOGISTIC_STRENGTH["Stacked logistic regression"], max_iter=LOGISTIC_ITERATIONS)
        observed = fit_with_solver_observations(stacker, ensemble_fit, fit_labels)
        predictions["Stacked logistic regression"] = [stacker.predict_proba(stack)[:, 1] for stack in stacks]
        fitted_models["Stacked logistic regression"] = {"components": base_names,
                                                        **fitted_state(stacker, convergence_warnings=observed)}
    chosen = min(predictions, key=lambda name: np.mean((predictions[name][1][halfway:] - selection) ** 2))
    calibration_target = target[calibration]
    calibration_source, holdout_source = predictions[chosen][2:]
    if np.unique(calibration_target).size == 2:
        platt = LogisticRegression(C=LOGISTIC_STRENGTH["Platt calibration"], max_iter=LOGISTIC_ITERATIONS)
        observed = fit_with_solver_observations(platt, probability_logit(calibration_source), calibration_target)
        isotonic = IsotonicRegression(out_of_bounds="clip").fit(calibration_source, calibration_target)
        fitted_models["Platt calibration"] = {"source": chosen, **fitted_state(platt, convergence_warnings=observed)}
        fitted_models["Isotonic calibration"] = {"source": chosen, **fitted_state(isotonic, training_rows=len(calibration))}
        for name, probability in (("Platt calibration", platt.predict_proba(probability_logit(holdout_source))[:, 1]),
                                  ("Isotonic calibration", isotonic.predict(holdout_source))):
            predictions[name] = [None, None, None, probability]
    actual = target[holdout]
    metrics = {}
    for name, (training, validation_preds, _, test) in predictions.items():
        check_cancelled(cancel)
        metrics[name] = {
            "training": quality(target[train], training) if training is not None and name in [*base_names, BASELINE, "Empirical distribution"] else None,
            "validation": quality(selection, validation_preds[halfway:]) if validation_preds is not None else None,
            "holdout": quality(actual, test),
            "gain": paired_gain(actual, test, predictions[BASELINE][3], seed) if name != BASELINE else None,
        }
    tests = {name: row["gain"]["p"] for name, row in metrics.items() if row["gain"]}
    corrected, fdr = adjusted_pvalues(tests), adjusted_pvalues(tests, fdr=True)
    for name in tests:
        metrics[name]["gain"].update(holm_p=corrected[name], fdr_p=fdr[name])

    random = np.random.default_rng(np.random.SeedSequence([seed, 105]))
    reference_training, reference_validation, _, reference_holdout = np.split(
        (random.random(len(scoring)) < smoothed).astype(float), split,
    )
    metrics[RANDOM_REFERENCE] = {
        "training": quality(target[train], reference_training),
        "validation": quality(selection, reference_validation[halfway:]),
        "holdout": quality(actual, reference_holdout),
        "gain": None,
    }
    if reference_trace:
        predictions[RANDOM_REFERENCE] = (reference_training, reference_validation, None, reference_holdout)
        fitted_models[RANDOM_REFERENCE] = {"seed_sequence": [seed, 105], "sampling_probability": smoothed,
                                           "role": "negative-control"}
    generator = np.random.default_rng(seed)
    negative = generator.random(len(target)) < smoothed
    negative_gain = None
    negative_fit = {}
    if np.unique(negative[train]).size == 2:
        negative_predictions = fit_predict(logistic, matrix, negative, train, holdout, receipt=negative_fit)
        negative_reference = np.full(len(holdout), (negative[train].sum() + 1) / (len(train) + 2))
        negative_gain = paired_gain(negative[holdout], negative_predictions, negative_reference, seed)
    registry = {}
    for index, (name, description) in enumerate(FEATURES.items()):
        values = matrix[validation[halfway:], index]
        valid = np.isfinite(values)
        both_classes = np.unique(selection[valid]).size == 2
        p = float(stats.mannwhitneyu(values[valid & selection], values[valid & ~selection]).pvalue) if both_classes else None
        registry[name] = {
            "definition": description, "source": "Calendar cutoff" if index >= 11 else "Verified prior round results",
            "availability": "At the start cutoff" if index >= 11 else "Only results received before cutoff",
            "missing": "Constant zero imputation with a training-fitted missing indicator",
            "leakage_risk": "Audited timestamps and declared provenance",
            "validation_auc": float(roc_auc_score(selection[valid], values[valid])) if both_classes else None,
            "validation_p": p,
        }
    for name, p in adjusted_pvalues({name: row["validation_p"] for name, row in registry.items()}, fdr=True).items():
        registry[name]["validation_fdr_p"] = p
    gain = metrics[chosen]["gain"]
    established = bool(gain and gain["interval"] and gain["interval"]["lower"] > 0
                       and gain["holm_p"] < .05)
    return {
        "status": "completed", "audit": audit, "threshold": threshold, "seed": seed,
        "partitions": {name: {"rounds": len(indices), "from_us": rounds[indices[0]].start,
                              "to_us": rounds[indices[-1]].start} for name, indices in partitions.items()},
        "purged": purged, "selected_on_validation": chosen, "models": metrics,
        "single_holdout_improvement": established, "unavailable_optional_models": unavailable, "model_failures": failed,
        "sequence_models": sequential,
        "fitted_models": fitted_models,
        "holdout_replay": {"round_ids": [rounds[index].identifier for index in holdout],
                           "cohort_sha256": fingerprint(rounds[index] for index in holdout),
                           "probabilities": {name: splits[3].tolist() for name, splits in predictions.items()}},
        "feature_definitions": FEATURES,
        "preprocessing": {"columns": list(FEATURES), "location": "fitted_models"},
        "fitted_inputs": {"training_sha256": fingerprint(rounds[index] for index in train),
                          "training_features": training_receipt(rounds, matrix, train, threshold, direct_fits),
                          "ensemble_sha256": fingerprint(rounds[validation[index]] for index in ensemble_indices),
                          "calibration_sha256": fingerprint(rounds[index] for index in calibration),
                          "training_partition": fit_partition(rounds, train, validation)},
        "walk_forward": walk_forward_metrics(rounds, matrix, target, validation, seed),
        "negative_control": {"method": "Independent seeded Bernoulli labels",
                             "status": "successful" if negative_gain else "insufficient-data",
                             "brier_gain": negative_gain, "fitted": negative_fit,
                             "seed": seed, "label_probability": float(smoothed)},
        "independent_random_reference": {"training_probability": smoothed, "seed": seed,
                                         "method": "Seeded Bernoulli guesses compared to observed outcomes",
                                         "holdout_accuracy": float(np.mean(reference_holdout == actual)),
                                         "expected_accuracy": float(actual.mean() * smoothed
                                                                    + (1 - actual.mean()) * (1 - smoothed))},
        "ensemble": {"components": base_names, "weights": weights.tolist(),
                     "mean_holdout_disagreement": float(stacks[3].std(axis=1).mean())},
        "feature_registry": registry,
        "drift": data_drift(matrix, target, train, holdout, holdout_source, seed),
    }

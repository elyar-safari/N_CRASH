"""Bounded model selection and explanations for the offline logistic model."""

from time import monotonic

import numpy as np
from scipy import stats
from sklearn.ensemble import ExtraTreesClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline

from .model_provenance import numeric_input_identity
from .optimizer_evidence import receipt
from .research_control import ResearchCancelled, check_cancelled
from .research_data import FEATURES, fit_partition
from .research_models import fit_predict, fit_with_solver_observations, fitted_state, logistic, paired_gain
from .research_statistics import adjusted_pvalues


CANDIDATES = (.3, .03, 3., .003, 30., .1, 1., .01, 10.)
GROUPS = {"recent outcomes": tuple(range(9)), "capture timing": (9, 10), "calendar": (11, 12, 13, 14)}
MIN_TRAIN = 30
SEARCH_IMPROVEMENT = 1e-8


class Phase2SearchCancelled(ResearchCancelled):
    def __init__(self, optimization):
        super().__init__("Research cancelled.")
        self.optimization = optimization
        self.run_id = None


def forward_folds(rounds, training, checks, count):
    training = np.asarray(training, dtype=int)
    for test in np.array_split(checks, count):
        if not len(test):
            continue
        before = rounds[test[0]].start
        fit = np.asarray([index for index in training if index < test[0] and rounds[index].available < before])
        if len(fit) >= MIN_TRAIN:
            yield fit, test


def tune(rounds, matrix, labels, train, *, trials, time_limit, patience=4, optimizer="bounded", seed=42, cancel=None):
    if optimizer == "optuna":
        try:
            import optuna
        except ImportError as error:
            raise RuntimeError("Optuna mode requires the optional Optuna package.") from error
    start = monotonic()
    deadline = start + time_limit
    outer_count = 3
    outer = list(forward_folds(rounds, train, train[len(train) // 2:], outer_count))
    trial_records = []
    nested = []
    search_partitions = {}
    scopes = {}
    defaults = CANDIDATES[:trials]
    active = None

    def search(folds, scope):
        nonlocal active
        active = scope
        diagnostics = scopes[scope] = {"folds": len(folds), "stop_reason": "no_folds", "interrupted_trial": None}
        if folds:
            search_partitions[scope] = [fit_partition(rounds, fit, score) for fit, score in folds]
        check_cancelled(cancel)
        if not folds:
            return defaults[0]
        best = None
        stale = 0
        study = None
        if optimizer == "optuna":
            study = optuna.create_study(direction="minimize",
                                        sampler=optuna.samplers.TPESampler(seed=seed, n_startup_trials=2))
            study.enqueue_trial({"c": defaults[0]})
        reason = "candidate_limit"
        for default in defaults:
            check_cancelled(cancel)
            if monotonic() >= deadline:
                reason = "time_limit"
                break
            if stale >= patience:
                reason = "patience"
                break
            trial = study.ask() if study else None
            c = trial.suggest_categorical("c", CANDIDATES) if trial else default
            pending = diagnostics["interrupted_trial"] = {"c": c, "folds_completed": 0}
            loss = []
            fitted_folds = []
            for fit, score in folds:
                check_cancelled(cancel)
                fitted = {}
                values = fit_predict(lambda: logistic(c), matrix, labels, fit, score, receipt=fitted)
                loss.append(float(np.mean((labels[score] - values) ** 2)))
                fitted_folds.append(fitted)
                pending["folds_completed"] += 1
                check_cancelled(cancel)
            score = float(np.mean(loss))
            if trial:
                study.tell(trial, score)
            trial_records.append({"stage": scope, "c": c, "brier": score, "fold_brier": loss,
                                  "fitted_folds": fitted_folds})
            diagnostics["interrupted_trial"] = None
            if best is None or score < best[0] - SEARCH_IMPROVEMENT:
                best, stale = (score, c), 0
            else:
                stale += 1
        diagnostics["stop_reason"] = reason
        return best[1] if best else defaults[0]

    def result(chosen, *, cancelled=False):
        expired = monotonic() >= deadline
        histories = {scope: [row["brier"] for row in trial_records if row["stage"] == scope] for scope in scopes}
        final = histories.get("final_training_search", [])
        settings = {"optimizer": optimizer, "optimizer_version": optuna.__version__ if optimizer == "optuna" else None,
                    "seed": seed, "candidate_grid": list(CANDIDATES),
                    "candidate_limit_per_search": trials, "patience": patience, "time_limit_seconds": time_limit,
                    "minimum_improvement": SEARCH_IMPROVEMENT, "objective": "mean_forward_fold_brier",
                    "sampler": {"name": "TPESampler", "n_startup_trials": 2,
                                "enqueued_c": defaults[0]} if optimizer == "optuna" else None}
        stopping = {"status": "cancelled" if cancelled else "time_limit" if expired else "completed",
                    "planned_outer_folds": len(outer), "outer_folds_evaluated": len(nested),
                    "cancelled_at": active if cancelled else None, "time_limit_reached": expired,
                    "scopes": {scope: {**state, "objectives": histories[scope],
                                       "trials_completed": len(histories[scope])} for scope, state in scopes.items()}}
        return {"chosen_c": chosen, "trials": trial_records, "nested_outer": nested,
                "search_partitions": search_partitions, "seed": seed, "candidate_grid": list(CANDIDATES),
                "c_brier_range": max(final) - min(final) if len(final) > 1 else None,
                "candidate_limit_per_search": trials, "patience": patience, "time_limit_seconds": time_limit,
                "time_limit_reached": expired, "receipt": receipt("phase2_nested_search", settings, stopping),
                "tuning_scope": "Training period only. Deadline checked between candidates and outer evaluations.",
                **({"optimizer": "optuna", "optimizer_version": optuna.__version__} if optimizer == "optuna" else {})}

    try:
        active = "before_search"
        check_cancelled(cancel)
        for index, (fit, score) in enumerate(outer, 1):
            active = f"outer_{index}"
            check_cancelled(cancel)
            if monotonic() >= deadline:
                break
            inner = list(forward_folds(rounds, fit, fit[len(fit) // 2:], 2))
            selected = search(inner, f"inner_{index}")
            active = f"outer_{index}"
            if not inner or monotonic() >= deadline:
                continue
            fitted = {}
            prediction = fit_predict(lambda: logistic(selected), matrix, labels, fit, score, receipt=fitted)
            check_cancelled(cancel)
            nested.append({"c": selected, "rounds": len(score), "brier": float(np.mean((labels[score] - prediction) ** 2)),
                           "partition": fit_partition(rounds, fit, score), "fitted": fitted, "fold": index})
        chosen = search(outer, "final_training_search")
        active = "after_search"
        check_cancelled(cancel)
    except ResearchCancelled as error:
        if active in scopes:
            scopes[active]["stop_reason"] = "cancelled"
        raise Phase2SearchCancelled(result(None, cancelled=True)) from error
    return result(chosen)


def feature_study(rounds, matrix, labels, training, validation, c, seed, *, cancel=None):
    names = tuple(FEATURES)
    columns = tuple(range(len(names)))
    candidates = {name: (index,) for index, name in enumerate(names)} | GROUPS
    folds = list(forward_folds(rounds, training, validation, 3))
    actual = np.concatenate([labels[score] for _, score in folds])
    rng = np.random.default_rng(seed)
    original = []
    shuffled = {name: [] for name in names}
    removed = {name: [] for name in candidates}
    fitted_folds = []
    for fit, score in folds:
        check_cancelled(cancel)
        train_y = labels[fit]
        fit_record = {"partition": fit_partition(rounds, fit, score), "removed": {}}
        fitted_folds.append(fit_record)
        if np.unique(train_y).size < 2:
            probability = (train_y.sum() + 1) / (len(train_y) + 2)
            fit_record["full"] = {"probability": float(probability)}
            original.extend(np.full(len(score), probability))
            for values in shuffled.values():
                values.append(0.)
        else:
            model = logistic(c)
            warnings = fit_with_solver_observations(model, matrix[fit], train_y)
            fit_record["full"] = fitted_state(model, convergence_warnings=warnings, training_rows=len(fit))
            reference = model.predict_proba(matrix[score])[:, 1]
            original.extend(reference)
            base_brier = np.mean((labels[score] - reference) ** 2)
            for index, name in enumerate(names):
                test = matrix[score].copy()
                for block in np.array_split(np.arange(len(score)), max(1, len(score) // 128)):
                    test[block, index] = rng.permutation(test[block, index])
                probabilities = model.predict_proba(test)[:, 1]
                shuffled[name].append(float(np.mean((labels[score] - probabilities) ** 2) - base_brier))
        for name, excluded in candidates.items():
            check_cancelled(cancel)
            remaining = [index for index in columns if index not in excluded]
            fitted = {}
            removed[name].extend(fit_predict(lambda: logistic(c), matrix[:, remaining], labels, fit, score,
                                             receipt=fitted))
            fit_record["removed"][name] = {"columns": [names[index] for index in remaining], "fitted": fitted}
    full = np.asarray(original)
    edges = np.cumsum([len(score) for _, score in folds])[:-1]
    ablation = {}
    for name, values in removed.items():
        predictions = np.asarray(values)
        differences = (actual - full) ** 2 - (actual - predictions) ** 2
        ablation[name] = paired_gain(actual, predictions, full, seed)
        ablation[name]["fold_gains"] = [float(block.mean()) for block in np.split(differences, edges)]
    for name, p in adjusted_pvalues({name: report["p"] for name, report in ablation.items()}).items():
        ablation[name]["holm_p"] = p
    eligible = [name for name, row in ablation.items() if row["holm_p"] < .05 and row["interval"]
                and row["interval"]["lower"] > 0 and min(row["fold_gains"]) > 0]
    # Freeze at most one removal so interacting exclusions are never combined untested.
    selected = max(eligible, key=lambda name: ablation[name]["brier_improvement"]) if eligible else None
    selected_columns = [column for column in columns if not selected or column not in candidates[selected]]
    redundant = []
    for left, name in enumerate(names):
        for right in range(left + 1, len(names)):
            a, b = matrix[training, left], matrix[training, right]
            both = np.isfinite(a) & np.isfinite(b)
            if both.sum() < 40 or np.ptp(a[both]) == 0 or np.ptp(b[both]) == 0:
                continue
            rho = float(stats.spearmanr(a[both], b[both]).statistic)
            if abs(rho) >= .85:
                redundant.append({"features": [name, names[right]], "spearman": rho, "rounds": int(both.sum())})
    report = {"ablation": ablation, "validation_brier_full": float(np.mean((actual - full) ** 2)),
              "permutation_importance": shuffled, "redundancy": redundant, "removed": selected,
              "features_used": [names[column] for column in selected_columns], "fitted_folds": fitted_folds,
              "seed": seed}
    return selected_columns, report


def explain_model(model, train_x, score_x, names):
    imputer, scaler, logistic_model = model.steps[0][1], model.steps[1][1], model.steps[2][1]
    training = scaler.transform(imputer.transform(train_x))
    scored = scaler.transform(imputer.transform(score_x))
    mean = training.mean(axis=0)
    coefficient = logistic_model.coef_[0]
    values = (scored - mean) * coefficient
    indicators = imputer.indicator_.features_.tolist()
    clustered = values[:, :len(names)].copy()
    for offset, feature in enumerate(indicators, len(names)):
        clustered[:, feature] += values[:, offset]
    center = float(logistic_model.intercept_[0] + mean @ coefficient)
    reconstruction = center + clustered.sum(axis=1)
    return {
        "unit": "log odds", "expected_log_odds": center,
        "mean_absolute_shap": dict(zip(names, np.abs(clustered).mean(axis=0).tolist())),
        "max_additivity_error": float(np.max(np.abs(reconstruction - model.decision_function(score_x)))),
        "artifact": {"estimator": "sklearn-logistic-v1", "features": names, "missing_indicator_indices": indicators,
                     "imputer_fill": imputer.statistics_.tolist(), "scaler_mean": scaler.mean_.tolist(),
                     "scaler_scale": scaler.scale_.tolist(), "coefficient": coefficient.tolist(),
                     "intercept": float(logistic_model.intercept_[0])},
    }


def adversarial_report(rounds, matrix, train, holdout, seed):
    domains = [np.asarray(train), np.asarray(holdout)]
    boundaries = [int(.65 * len(domain)) for domain in domains]
    fitting = np.concatenate([domain[:boundary] for domain, boundary in zip(domains, boundaries)])
    scoring = np.concatenate([domain[boundary:] for domain, boundary in zip(domains, boundaries)])
    fit_y = np.repeat([0, 1], boundaries)
    score_y = np.repeat([0, 1], [len(domain) - boundary for domain, boundary in zip(domains, boundaries)])
    model = make_pipeline(SimpleImputer(strategy="constant", add_indicator=True, keep_empty_features=True),
                          ExtraTreesClassifier(n_estimators=48, max_depth=6, n_jobs=2, random_state=seed,
                                               min_samples_leaf=12, class_weight="balanced"))
    fitting_matrix = matrix[fitting]
    model.fit(fitting_matrix, fit_y)
    native_matrix = model[0].transform(fitting_matrix).astype(np.float32, copy=False)
    test = matrix[scoring]
    auc = float(roc_auc_score(score_y, model.predict_proba(test)[:, 1]))
    rng = np.random.default_rng(seed)
    importance = {}
    for index, name in enumerate(FEATURES):
        permuted = test.copy()
        permuted[:, index] = rng.permutation(permuted[:, index])
        importance[name] = {
            "auc_drop": auc - float(roc_auc_score(score_y, model.predict_proba(permuted)[:, 1])),
            "test_minus_train_missing_rate": float(np.isnan(matrix[holdout, index]).mean()
                                                  - np.isnan(matrix[train, index]).mean()),
        }
    sessions = [{rounds[index].session for index in domain} for domain in domains]
    fit_sessions = {rounds[index].session for index in fitting}
    score_sessions = {rounds[index].session for index in scoring}
    return {"auc": auc, "scored_rows": len(scoring), "feature_shift": importance,
            "fit_diagnostic": {"partition": fit_partition(rounds, fitting, scoring),
                               "fitted": fitted_state(model, training_rows=len(fitting)),
                               "fit_inputs": {"feature_order": list(FEATURES),
                                              "prepared_matrix": numeric_input_identity(native_matrix),
                                              "collection_period": numeric_input_identity(fit_y)},
                               "seed": seed, "targets": "Collection period, never production outcomes"},
            "sessions_per_domain": [len(session) for session in sessions],
            "shared_domain_sessions": len(sessions[0] & sessions[1]),
            "shared_fit_score_sessions": len(fit_sessions & score_sessions),
            "sampling_note": "Classifier distinguishes collection periods. Shared sessions and calendar features can explain separation."}

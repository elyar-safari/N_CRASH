"""Extended Registry contracts backed by existing Formula Lab and benchmark estimators."""

from dataclasses import dataclass
from math import fsum, sqrt

import numpy as np

from .model_provenance import numeric_input_identity, state_digest


@dataclass(frozen=True)
class Method:
    solver: str
    kind: str
    objective: str
    domain: str = "multiplier"
    needs_prior: bool = False
    univariate: bool = False


METHODS = {
    "model:Huber regression": Method("Formula Laboratory Huber", "huber", "L2-regularized concomitant-scale Huber loss"),
    "model:Quantile regression": Method("Formula Laboratory quantile", "quantile", "Median pinball loss with L1 penalty"),
    "model:Bayesian regression": Method("Formula Laboratory Bayesian Ridge", "bayes", "Gaussian marginal likelihood"),
    "model:Polynomial regression": Method("Formula Laboratory polynomial Ridge", "polynomial",
                                           "Squared error plus L2 penalty, with quadratic and cubic prior-log terms",
                                           needs_prior=True),
    "model:Additive calendar splines": Method("Formula Laboratory quadratic splines", "splines",
                                              "Log-response squared error plus L2 penalty on the spline basis"),
    "model:Lognormal distribution fit": Method("Formula Laboratory lognormal fit", "distribution",
                                               "Maximum likelihood with fixed zero location", univariate=True),
    "probability:random-forest": Method("Benchmark random forest", "Random forest",
                                        "Classification impurity reduction in bootstrapped trees", "probability"),
    "probability:extra-trees": Method("Benchmark extra trees", "Extra trees",
                                      "Classification impurity reduction at randomized splits", "probability"),
    "probability:empirical-distribution": Method("Benchmark empirical distribution", "empirical",
                                                  "Bernoulli likelihood on the training outcomes", "probability",
                                                  univariate=True),
}


def reason(key, groups):
    method = METHODS[key]
    if method.univariate:
        return "This outcome-only distribution uses the frozen training outcomes without selected covariates." if groups else None
    if not groups:
        return "Choose at least one compatible versioned feature group."
    if method.needs_prior and "multipliers" not in groups:
        return "Polynomial regression needs Prior multipliers for its polynomial coordinate."
    return None


def point_inputs(matrix, names, training_rows, kind):
    from .formula_library import TINY, polynomial_inputs

    recipe = {}
    if kind == "polynomial":
        coordinate = names.index("prior_log_multiplier")
        matrix = polynomial_inputs(matrix, coordinate)
        names = [*names, "prior_log_multiplier²", "prior_log_multiplier³"]
        recipe["polynomial_coordinate"] = coordinate
    if kind == "splines":
        used = np.flatnonzero(np.ptp(matrix[training_rows], axis=0) > TINY)
        matrix = matrix[:, used]
        names = [names[i] for i in used]
        recipe["nonconstant_coordinates"] = used.tolist()
    return matrix, list(names), recipe


def fit_extended(item, row, prepared, groups, threshold, seed):
    from .adaptive_time import smoothed
    from .benchmark_replay import imputer
    from .formula_lab import imputation, impute
    from .formula_library import LIBRARY, fit_method, linear_formula
    from .optimizer_evidence import fitted_optimizer
    from .registry_features import CONTRACTS
    from .research_models import factories, fit_predict, quality

    key = item["key"]
    method = METHODS[key]
    contract = CONTRACTS[key]
    train, holdout, y = prepared.train, prepared.holdout, prepared.target
    if len(train) < contract.minimum_training_rows or len(holdout) < 2:
        return dict(row, reason="The selected development partitions have too few training or eligible holdout rounds.")
    matrix, names = prepared.design(groups)
    identities = prepared.identity(groups, matrix)
    if method.domain == "multiplier":
        medians = imputation(matrix[train])
        design, terms, recipe = point_inputs(impute(matrix, medians), names, train, method.kind)
        if method.kind == "splines":
            if not terms:
                return dict(row, reason="The training partition has no nonconstant spline coordinates.")
            fitted = smoothed("splines", design[train], y[train], list(range(len(terms))), terms)
        elif method.univariate:
            definition = next(spec for spec in LIBRARY if spec.kind == method.kind)
            fitted = fit_method(definition, design[train], None, y[train], seed)
        else:
            fitted = linear_formula(design[train], y[train], terms, method.kind, record_solver_parameters=True)
        predicted, flags = fitted.predict(design[holdout], None)
        if not np.isfinite(predicted).all():
            return dict(row, status="Invalid", reason="The fitted expression exceeded its finite numerical domain.",
                        convergence=fitted.convergence)
        points = np.maximum(1., predicted)
        metrics = {"mae": float(np.mean(abs(y[holdout] - points))), "rounds": len(holdout)}
        row.update(parameters=fitted.parameters, expression=fitted.expression, convergence=fitted.convergence)
        identities.update(train_imputation=medians.tolist(), input_recipe=recipe,
                          prepared_design=numeric_input_identity(design[train]),
                          training_response=numeric_input_identity(y[train]))
    else:
        labels = y >= threshold
        identities["training_response"] = numeric_input_identity(labels[train].astype(np.uint8))
        if method.univariate:
            probability = float(labels[train].mean())
            parameters = {"probability": probability, "eligible": len(train), "events": int(labels[train].sum())}
            points = np.full(len(holdout), probability)
            convergence = fitted_optimizer("empirical_threshold", {"objective": method.objective,
                "training_rows": len(train), "threshold": threshold, "precision": "float64"},
                {"status": "closed_form_frequency", "iterations": None}, parameters)
            expression = "Training threshold events ÷ eligible training rows"
        else:
            if np.unique(labels[train]).size < 2:
                return dict(row, reason="The tree classifier requires both threshold outcome classes in training.")
            factory = factories(seed, False)[0][method.kind]
            parameters = {}
            points = fit_predict(lambda: factory().set_params(n_jobs=1), matrix, labels, train, holdout,
                                 impute=True, receipt=parameters)
            prepare, _ = imputer(parameters["simpleimputer"], len(names))
            identities["prepared_design"] = numeric_input_identity(prepare(matrix[train]).astype(np.float32))
            convergence = parameters[next(name for name in parameters if name != "simpleimputer")]["optimization"]
            expression = "Mean of the archived tree leaf probabilities"
        flags = np.zeros(len(holdout), dtype=bool)
        metrics = dict(quality(labels[holdout], points), rounds=len(holdout))
        row.update(parameters=parameters, expression=expression, convergence={"optimization": convergence})
    return dict(row, status="Evaluated", reason="Fit on the chronological training partition. Evaluated on the frozen holdout.",
                feature_groups=list(groups), feature_contract=contract.payload(), training_inputs=identities,
                parameter_sha256=state_digest(row["parameters"]), model_objective=method.objective,
                holdout={"point_estimates": points.tolist(), "protection_flags": flags.tolist(), "metrics": metrics})


def check_extended(row, prepared, threshold):
    from .benchmark_replay import FORESTS, forest_kernel, imputer
    from .formula_lab import imputation, impute
    from .formula_reference import spline_reference

    method = METHODS[row["live_key"]]
    train, holdout, y = prepared.train, prepared.holdout, prepared.target
    state = row["parameters"]
    groups = row["feature_groups"]
    matrix, names = prepared.design(groups)
    recorded = prepared.identity(groups, matrix)
    fit_checks = []
    if method.domain == "multiplier":
        medians = imputation(matrix[train])
        design, terms, recipe = point_inputs(impute(matrix, medians), names, train, method.kind)
        if method.kind == "splines":
            expected = spline_reference(design[holdout], state)
        elif method.univariate:
            log_y = np.log(y[train])
            middle = fsum(log_y) / len(log_y)
            shape = sqrt(fsum((value - middle)**2 for value in log_y) / len(log_y))
            if not np.isclose(state["shape"], shape, atol=1e-10, rtol=1e-10):
                return False, abs(state["shape"] - shape), fit_checks
            expected = np.full(len(holdout), np.exp(middle))
        else:
            if state["variables"] != terms:
                return False, 1., fit_checks
            expected = [state["intercept"] + fsum(x*b for x, b in zip(values, state["coefficients"], strict=True))
                        for values in design[holdout]]
        if method.kind in ("huber", "polynomial"):
            from .linear_fit_references import fit_references

            fit_checks = fit_references(method.kind, design[train], y[train], row)
        expected = np.maximum(1., expected)
        recorded.update(train_imputation=medians.tolist(), input_recipe=recipe,
                        prepared_design=numeric_input_identity(design[train]),
                        training_response=numeric_input_identity(y[train]))
    else:
        labels = y[train] >= threshold
        recorded["training_response"] = numeric_input_identity(labels.astype(np.uint8))
        if method.univariate:
            if state["eligible"] != len(labels) or state["events"] != sum(labels):
                return False, 1., fit_checks
            expected = np.full(len(holdout), sum(labels) / len(labels))
        else:
            transform, width = imputer(state["simpleimputer"], len(names))
            recorded["prepared_design"] = numeric_input_identity(transform(matrix[train]).astype(np.float32))
            expected = forest_kernel(state[FORESTS[method.kind]], width)(transform(matrix[holdout]))
    actual = row["holdout"]["point_estimates"]
    delta = float(np.max(abs(actual - np.asarray(expected))))
    return bool(recorded == row["training_inputs"] and np.allclose(expected, actual, atol=1e-9, rtol=1e-9)), delta, fit_checks

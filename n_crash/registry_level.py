"""Typed Registry fitting and scalar replay for the registered local level model."""

from math import exp, fsum, isclose, log
from statistics import median

import numpy as np

from .adaptive_time import LEVEL_NOISE_FLOOR, LEVEL_PROCESS_RATIO, TIME_LIBRARY
from .formula_library import WINDOW
from .model_provenance import numeric_input_identity
from .optimizer_evidence import fitted_optimizer
from .registry_sequences import check_predictions, evaluated, released_history


METHOD = next(method for method in TIME_LIBRARY if method.kind == "kalman")
KEY = f"model:{METHOD.name}"
CONTRACT_VERSION = "registry-feature-contract-9"
FEATURE_VERSION = "formula-lab-local-level-1"
GROUPS = ("multipliers",)
OBJECTIVE = "Fixed local-level filtering with a training median and log-response variance"


def incompatibility(groups):
    if "multipliers" not in groups or not set(groups) <= {"multipliers", "calendar"}:
        return "Rolling state-space level requires Prior multipliers. Clear Round metadata."
    return None


def fit_history(rounds, threshold, check):
    from .formula_library import replay_matrix

    return replay_matrix(rounds, threshold, check)[1]


def reference_history(rounds, check):
    return released_history(rounds, check, width=WINDOW)


def input_receipt(prepared, history):
    train = prepared.train
    return dict(prepared.identity(GROUPS, history), feature_version=FEATURE_VERSION,
                preprocessing={"window": WINDOW, "transform": "natural logarithm",
                               "missing": "Retain missing history entries and skip their filter updates.",
                               "availability": "Same-session outcomes received strictly before round start."},
                training_response=numeric_input_identity(prepared.target[train]),
                training_log_response=numeric_input_identity(np.log(prepared.target[train])))


def initialization_receipt(response, parameters):
    settings = {"training_rows": len(response), "precision": "float64", "initial_level": "training median",
                "noise_floor": LEVEL_NOISE_FLOOR, "process_ratio": LEVEL_PROCESS_RATIO,
                "transformed_fit_inputs": {"multiplier_response": numeric_input_identity(response),
                                           "log_response": numeric_input_identity(np.log(response))}}
    return fitted_optimizer("state_space_level", settings, {"status": "closed_form_initialization", "iterations": None}, parameters)


def fit(row, prepared, history, check):
    from .adaptive_time import fit_time_method
    from .formula_lab import point_outputs
    from .registry_features import CONTRACTS

    contract = CONTRACTS[KEY]
    row.update(feature_groups=list(GROUPS), feature_contract=contract.payload(), model_objective=OBJECTIVE)
    train, score = prepared.train, np.asarray(prepared.holdout)
    if len(train) < contract.minimum_training_rows:
        return dict(row, reason="The frozen training partition has too few outcomes to initialize the level.")
    empty = np.empty((len(history), 0))
    response = prepared.target[train]
    check()
    model = fit_time_method(METHOD, empty[train], history[train], response)
    convergence = {"optimization": initialization_receipt(response, model.parameters)}
    supported = score[model.supports(empty[score], history[score])]
    if len(supported) < 2:
        return dict(row, reason="Fewer than two matched holdout rows have a released same-session outcome.",
                    convergence=convergence)
    try:
        _, points, _ = point_outputs(model, empty, history, supported, np.empty(0))
    except ValueError as error:
        return dict(row, status="Invalid", reason=str(error), convergence=convergence)
    by_index = dict(zip(supported, points.tolist(), strict=True))
    return evaluated(row, model.parameters, convergence, input_receipt(prepared, history),
                     [by_index.get(index) for index in score],
                     {"rounds": len(points), "mae": float(np.mean(abs(prepared.target[supported] - points)))}, model.expression)


def reference_points(history, parameters, check):
    noise = parameters["noise"]
    process_noise = noise * LEVEL_PROCESS_RATIO
    fallback = log(parameters["prior"])
    for index, prior in enumerate(history):
        if index % 256 == 0:
            check()
        if not np.isfinite(prior[-1]):
            yield None
            continue
        mean, variance = fallback, noise
        for observation in prior[np.isfinite(prior)]:
            prediction_variance = variance + process_noise
            residual_variance = prediction_variance + noise
            weight = prediction_variance / residual_variance
            mean = (1. - weight) * mean + weight * observation
            variance = noise * prediction_variance / residual_variance
        yield max(1., exp(mean))


def verify(row, prepared, history, check):
    parameters = row["parameters"]
    response = prepared.target[prepared.train]
    logs = [log(value) for value in response]
    center = fsum(logs) / len(logs)
    expected_noise = max(fsum((value - center)**2 for value in logs) / len(logs), LEVEL_NOISE_FLOOR)
    initialization = (parameters["prior"] == median(response)
                      and isclose(parameters["noise"], expected_noise, rel_tol=1e-12, abs_tol=1e-15)
                      and parameters["process_ratio"] == LEVEL_PROCESS_RATIO
                      and row["convergence"]["optimization"] == initialization_receipt(response, parameters))
    points = list(reference_points(history[prepared.holdout], parameters, check))
    exact, difference = check_predictions(row, input_receipt(prepared, history), points)
    return exact, difference, initialization

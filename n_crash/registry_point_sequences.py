"""Typed prior-multiplier contracts for the registered point sequence models."""

from bisect import bisect_left
from math import exp, fsum, isclose

import numpy as np

from . import registry_conditionals
from .formula_library import (LIBRARY, POINT_BUCKETS, POINT_HMM_MAX_PAIRS, POINT_HMM_MIN_PAIRS, POINT_HMM_OPTIONS,
                              POINT_HMM_WINDOW, TINY)
from .model_provenance import numeric_input_identity, state_digest
from .optimizer_evidence import conditional_arima_settings
from .registry_sequences import check_predictions, evaluated, released_history


CONTRACT_VERSION = "registry-feature-contract-4"
MODELS = {f"model:{method.name}": method for method in LIBRARY if method.kind in ("hmm", "arima")}
METHODS = {**MODELS, **registry_conditionals.MODELS}
OBJECTIVES = {"hmm": "Categorical pair log likelihood; predictive bucket median",
              "arima": "Bounded conditional least squares on log-multiplier innovations", **registry_conditionals.OBJECTIVES}
HISTORY_WIDTH = conditional_arima_settings(0, 1)["history_width"]


def incompatibility(groups):
    if tuple(groups) != ("multipliers",):
        return "This point sequence requires Prior multipliers alone. Use the evaluation window for calendar selection."
    return None


def fit_history(rounds, threshold, check):
    from .formula_library import replay_matrix

    return replay_matrix(rounds, threshold, check)[1][:, -HISTORY_WIDTH:]


def fit(item, row, prepared, history, seed, check):
    from .formula_lab import point_outputs
    from .formula_library import fit_method
    from .optimizer_evidence import OptimizerStopped
    from .registry_features import CONTRACTS

    key = item["key"]
    method = METHODS[key]
    row.update(feature_groups=["multipliers"], feature_contract=CONTRACTS[key].payload(),
               model_objective=OBJECTIVES[method.kind])
    train, score = map(np.asarray, (prepared.train, prepared.holdout))
    empty = np.empty((len(history), 0))
    check()
    try:
        model = fit_method(method, empty[train], history[train], prepared.target[train], seed,
                           capture_inputs=True, check_fit=check)
    except OptimizerStopped as error:
        return dict(row, reason=str(error), convergence={"optimization": error.evidence})
    except ImportError:
        if method.kind != "hmm":
            raise
        return dict(row, reason="The optional hmmlearn runtime is unavailable for the point Hidden Markov model.")
    except ValueError as error:
        return dict(row, reason=str(error))
    check()
    supported = score[model.supports(empty[score], history[score])]
    if len(supported) < 2:
        return dict(row, reason="Fewer than two matched holdout rows have the required released history.",
                    convergence=model.convergence)
    try:
        _, points, _ = point_outputs(model, empty, history, supported, np.empty(0))
    except ValueError as error:
        return dict(row, status="Invalid", reason=str(error), convergence=model.convergence)

    by_index = dict(zip(supported, points.tolist(), strict=True))
    inputs = (registry_conditionals.input_receipt(method, prepared, history) if key in registry_conditionals.MODELS
              else input_receipt(method, prepared, history))
    return evaluated(row, model.parameters, model.convergence, inputs,
                     [by_index.get(index) for index in score],
                     {"rounds": len(supported), "mae": float(np.mean(abs(prepared.target[supported] - points)))},
                     model.expression)


def input_receipt(method, prepared, history):
    groups = ("multipliers",)
    matrix, _ = prepared.design(groups)
    train, score = prepared.train, prepared.holdout
    width = POINT_HMM_WINDOW if method.kind == "hmm" else HISTORY_WIDTH
    return dict(prepared.identity(groups, matrix), training_windows=numeric_input_identity(history[train, -width:]),
                scoring_windows=numeric_input_identity(history[score, -width:]),
                training_response=numeric_input_identity(np.log(prepared.target[train])),
                fit_arrays=fit_arrays(method, history[train], prepared.target[train]))


def fit_arrays(method, history, outcomes):
    if method.kind == "hmm":
        indices = np.flatnonzero(np.isfinite(history[:, -1]))[-POINT_HMM_MAX_PAIRS:]
        edges = np.log(POINT_BUCKETS).tolist()
        pairs = [(bisect_left(edges, value), bisect_left(edges, target))
                 for value, target in zip(history[indices, -1], np.log(outcomes[indices]), strict=True)]
        symbols = np.array(pairs, dtype=np.intp).reshape(-1, 1)
        return {"source_rows": numeric_input_identity(indices), "packed_symbols": numeric_input_identity(symbols),
                "segment_lengths": numeric_input_identity(np.full(len(indices), 2, dtype=np.intp))}
    period = method.settings[-1]
    settings = conditional_arima_settings(period, 1)
    indices = np.flatnonzero(np.isfinite(history[:, -max(12, period + 4)]))[-settings["maximum_training_windows"]:]
    windows = np.column_stack((history[indices, -HISTORY_WIDTH:], np.log(outcomes[indices])))
    return {"source_rows": numeric_input_identity(indices), "conditional_windows": numeric_input_identity(windows),
            "first_finite_positions": numeric_input_identity(np.argmax(np.isfinite(windows), axis=1))}


def arima_innovation(logs, coefficients, period):
    """Evaluate a single conditional window by scalar innovation recurrence."""
    phi, theta, seasonal = (*coefficients, 0.)[:3]
    differences = [right - left for left, right in zip(logs, logs[1:])]
    previous_error = 0.
    for index, change in enumerate(differences):
        innovation = change - phi * (differences[index - 1] if index else 0.)
        if period and index >= period:
            innovation -= seasonal * differences[index - period]
            if index > period:
                innovation += phi * seasonal * differences[index - period - 1]
        previous_error = innovation - theta * previous_error
    return differences, previous_error


def reference_arima(history, coefficients, period, check):
    phi, theta, seasonal = (*coefficients, 0.)[:3]
    for index, prior in enumerate(history):
        if index % 256 == 0:
            check()
        if not np.isfinite(prior[-max(12, period + 4)]):
            yield None
            continue
        logs = prior[np.isfinite(prior)].tolist()
        differences, error = arima_innovation(logs, coefficients, period)
        correction = phi * differences[-1]
        if period:
            correction += seasonal * (differences[-period] - phi * differences[-period - 1])
        yield max(1., exp(logs[-1] + correction + theta * error))


def reference_hmm(history, state, check):
    from .fitted_replay import nullable_medians, probability_rows

    if state["buckets"] != list(POINT_BUCKETS):
        raise ValueError("The archived multiplier bucket boundaries differ from the point HMM definition.")
    initial = probability_rows([state["starting"]], 1, 2)[0].tolist()
    transition = probability_rows(state["transition"], 2, 2).T.tolist()
    emission = probability_rows(state["emission"], 2, 4).T.tolist()
    representatives = nullable_medians(state, "bucket_medians")
    edges = np.log(POINT_BUCKETS).tolist()

    def project(weights, matrix):
        return [fsum(a * b for a, b in zip(weights, column, strict=True)) for column in matrix]

    for index, prior in enumerate(history):
        if index % 256 == 0:
            check()
        values = [value for value in prior[-POINT_HMM_WINDOW:] if np.isfinite(value)]
        if not values:
            yield None
            continue
        posterior = initial
        for position, value in enumerate(values):
            prior_weights = project(posterior, transition) if position else posterior
            likelihood = emission[bisect_left(edges, value)]
            updated = [a * b for a, b in zip(prior_weights, likelihood, strict=True)]
            normalizer = max(TINY, fsum(updated))
            posterior = [value / normalizer for value in updated]
        predictive = project(project(posterior, transition), emission)
        bucket = next((j for j in range(len(predictive)) if fsum(predictive[:j + 1]) >= .5), len(predictive) - 1)
        answer = representatives[bucket]
        yield float(answer) if np.isfinite(answer) else None


def verify_arima_optimizer(row, method, history, response, fit_receipt, check):
    from .optimizer_evidence import verify_arima

    optimization = row["convergence"]["optimization"]
    period = method.settings[-1]
    parameters = row["parameters"]
    coefficients = parameters["coefficients"]
    verify_arima(optimization, period, coefficients)
    settings, stopping = optimization["settings"], optimization["stopping"]
    if (tuple(parameters["order"]) != method.settings or settings.get("transformed_fit_inputs") != fit_receipt):
        return False
    indices = np.flatnonzero(np.isfinite(history[:, -max(12, period + 4)]))[-settings["maximum_training_windows"]:]

    def cost(params):
        squared = []
        for position, i in enumerate(indices):
            if position % 256 == 0:
                check()
            logs = history[i, np.isfinite(history[i])].tolist() + [np.log(response[i])]
            _, innovation = arima_innovation(logs, params, period)
            squared.append(innovation**2)
        return .5 * fsum(squared)

    return all(isclose(cost(values), stopping[key], rel_tol=1e-11, abs_tol=1e-11)
               for values, key in ((settings["initial"], "initial_cost"), (coefficients, "final_cost")))


def verify_hmm_optimizer(row, history, response, fit_receipt):
    from .fitted_replay import verify_formula_optimizer

    diagnostics, state = row["convergence"], row["parameters"]
    verify_formula_optimizer("hmm", diagnostics, state, len(history))
    settings = diagnostics["optimization"]["settings"]
    indices = np.flatnonzero(np.isfinite(history[:, -1]))[-POINT_HMM_MAX_PAIRS:]
    edges = np.log(POINT_BUCKETS).tolist()
    bins = np.array([bisect_left(edges, value) for value in np.log(response)])
    sample = [response[bins == i] for i in range(len(edges) + 1)]
    medians = [float(np.median(values)) if len(values) else None for values in sample]
    return (all(settings["effective"].get(key) == value for key, value in POINT_HMM_OPTIONS.items())
            and POINT_HMM_MIN_PAIRS <= len(indices) == settings["subsequence_count"]
            and settings["subset_positions_sha256"] == state_digest(indices.tolist())
            and settings.get("transformed_fit_inputs") == fit_receipt
            and state["bucket_medians"] == medians)


def reference_history(rounds, check):
    return released_history(rounds, check, width=HISTORY_WIDTH)


def verify(row, prepared, history, check):
    method = MODELS[row["live_key"]]
    state = row["parameters"]
    train, score = prepared.train, prepared.holdout
    inputs = input_receipt(method, prepared, history)
    if method.kind == "hmm":
        expected = reference_hmm(history[score], state, check)
        optimizer = verify_hmm_optimizer(row, history[train], prepared.target[train], inputs["fit_arrays"])
    else:
        expected = reference_arima(history[score], state["coefficients"], method.settings[-1], check)
        optimizer = verify_arima_optimizer(row, method, history[train], prepared.target[train], inputs["fit_arrays"], check)
    exact, difference = check_predictions(row, inputs, list(expected))
    return exact, difference, bool(optimizer)

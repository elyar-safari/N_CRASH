"""Registry support for the original Formula Laboratory predictors with fixed coordinates."""

from bisect import bisect_left
from datetime import datetime
from math import cos, exp, fsum, isclose, log, pi, sin, sqrt
from statistics import median

import numpy as np

from .formula_library import COLUMNS, LIBRARY
from .istanbul import ISTANBUL
from .model_provenance import numeric_input_identity
from .registry_sequences import check_predictions, evaluated, released_history


CONTRACT = "registry-feature-contract-16"
FEATURES = "formula-lab-registered-coordinates-1"
LIKELIHOOD = "model:Shifted exponential maximum likelihood"
FOURIER = "model:Fourier analysis"
NAMES = ("Rolling variance", "Standard deviation", "Exponential regression", "Power-law regression", "Fourier analysis",
         "Haar wavelet analysis", "Autoregression", "Shifted exponential maximum likelihood")
METHODS = {f"model:{method.name}": method for method in LIBRARY if method.name in NAMES}
LOG_RESPONSE = {"exponential", "power", "ar"}


def required_groups(key):
    if key == LIKELIHOOD:
        return ()
    return ("calendar",) if key == FOURIER else ("multipliers",)


def incompatibility(key, groups):
    required = required_groups(key)
    if not set(required) <= set(groups) or not set(groups) <= {"multipliers", "calendar"}:
        return "Select the formula's registered inputs. Round metadata is unavailable for these fixed coordinates."
    return None


def objective(key):
    if key == LIKELIHOOD:
        return "Exponential maximum likelihood with a fixed shift of 1×"
    target = "log multiplier" if METHODS[key].kind in LOG_RESPONSE else "raw multiplier"
    return f"Ridge regression on the registered coordinates with a {target} response"


def production_matrix(rounds, threshold, check):
    from .formula_library import replay_matrix

    return replay_matrix(rounds, threshold, check)[0]


def reference_matrix(rounds, check):
    """Rebuild each used coordinate from strict receipt order and local civil time."""
    receipts = sorted((row.available, index) for index, row in enumerate(rounds))
    raw = released_history(rounds, check, width=8, logarithmic=False)
    matrix = np.full((len(rounds), len(COLUMNS)), np.nan)
    for index, row in enumerate(rounds):
        if index % 256 == 0:
            check()
        local = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)
        hour = 2 * pi * (local.hour * 3600 + local.minute * 60 + local.second) / 86400
        weekday = 2 * pi * local.weekday() / 7
        hs, hc, ws, wc = np.array([sin(hour), cos(hour), sin(weekday), cos(weekday)], dtype=np.float32).astype(float)
        entries = {"hour_sin": hs, "hour_cos": hc, "weekday_sin": ws, "weekday_cos": wc,
                   "hour_sin_2": 2 * hs * hc, "hour_cos_2": hc**2 - hs**2}
        end = bisect_left(receipts, (row.start, 0))
        recent = [log(rounds[prior].multiplier) for received, prior in receipts[max(0, end - 32):end]
                  if rounds[prior].session == row.session and row.start - received <= 60_000_000][-8:]
        if recent:
            entries.update(zip(("lag_1", "lag_2", "lag_3"), np.asarray(recent[-3:][::-1], dtype=np.float32)))
            entries["median_8"] = np.float32(median(recent))
        available = raw[index, np.isfinite(raw[index])]
        if len(available):
            variance = np.var(available)
            entries.update(variance_8=variance, deviation_8=np.sqrt(variance))
            logs = np.log(available)
            if len(logs) >= 4:
                entries["haar_detail_4"] = (logs[-2:].mean() - logs[-4:-2].mean()) / sqrt(2)
            if len(logs) == 8:
                entries["haar_detail_8"] = (logs[-4:].mean() - logs[-8:-4].mean()) / 2
        for name, value in entries.items():
            matrix[index, COLUMNS.index(name)] = value
    return matrix


def design(key, prepared, matrix):
    from .formula_lab import imputation, impute

    method = METHODS[key]
    train = prepared.train
    raw = matrix[:, [COLUMNS.index(name) for name in method.features]]
    medians = imputation(raw[train]) if method.features else np.empty(0)
    values = impute(raw, medians)
    coordinates = list(method.features)
    if method.kind == "exponential":
        values = np.exp(values)
        coordinates = ["exp(lag_1)"]
    inputs = dict(prepared.identity(required_groups(key), raw), feature_version=FEATURES,
                  coordinates=coordinates, train_imputation=medians.tolist(),
                  prepared_training=numeric_input_identity(values[train]),
                  prepared_holdout=numeric_input_identity(values[prepared.holdout]),
                  training_response=numeric_input_identity(prepared.target[train]))
    return coordinates, values, inputs


def fit(key, row, prepared, matrix, seed):
    from .formula_lab import point_outputs
    from .formula_library import fit_method, linear_formula
    from .registry_features import CONTRACTS

    method = METHODS[key]
    train, holdout, target = prepared.train, prepared.holdout, prepared.target
    row.update(feature_groups=list(required_groups(key)), feature_contract=CONTRACTS[key].payload(), model_objective=objective(key))
    if len(train) < 12:
        return dict(row, reason="At least 12 released development training outcomes are required.")
    names, values, inputs = design(key, prepared, matrix)
    model = (fit_method(method, values[train], None, target[train], seed) if key == LIKELIHOOD else
             linear_formula(values[train], target[train], names, method.kind))
    try:
        _, points, _ = point_outputs(model, values, np.empty((len(matrix), 0)), np.asarray(holdout), np.zeros(len(names)))
    except ValueError as error:
        return dict(row, status="Invalid", reason=str(error), convergence=model.convergence)
    return evaluated(row, model.parameters, model.convergence, inputs, points.tolist(),
                     {"rounds": len(points), "mae": float(np.mean(abs(target[holdout] - points)))}, model.expression)


def verify(row, prepared, matrix):
    from .optimizer_evidence import fitted_optimizer
    from .registry_calendar import verify_ridge

    key = row["live_key"]
    method, state = METHODS[key], row["parameters"]
    names, values, inputs = design(key, prepared, matrix)
    target = prepared.target[prepared.train]
    if key == LIKELIHOOD:
        scale = fsum(value - 1. for value in target) / len(target)
        evidence = fitted_optimizer("point_distribution", {"family": "exponential", "location": 0., "input_shift": 1.,
                                    "precision": target.dtype.name, "training_rows": len(target)},
                                    {"status": "analytical_fixed_location_mle", "iterations": None}, state)
        frozen = (state["shift"] == 1. and isclose(scale, state["scale"], rel_tol=1e-12, abs_tol=1e-12)
                  and row["convergence"]["optimization"] == evidence)
        expected = [1. + log(2.) * scale] * len(prepared.holdout)
    else:
        logarithmic = method.kind in LOG_RESPONSE
        response = np.log(target) if logarithmic else target
        try:
            frozen = (state["variables"] == names and state["response"] == ("log" if logarithmic else "raw")
                      and verify_ridge(row, values[prepared.train], response, method.kind))
        except (ValueError, KeyError):
            frozen = False
        scores = [state["intercept"] + fsum(a * b for a, b in zip(vector, state["coefficients"], strict=True))
                  for vector in values[prepared.holdout]]
        expected = [max(1., exp(score) if logarithmic else score) for score in scores]
    exact, difference = check_predictions(row, inputs, expected)
    return exact, difference, frozen

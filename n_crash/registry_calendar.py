"""Registry contracts and independent replay for fitted calendar smoothers."""

from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
from itertools import accumulate
from math import cos, isclose, log, pi, sin

import numpy as np

from . import registry_adaptive_bayes
from .adaptive_time import CALENDAR_CLOCK_TERMS, GAUSSIAN_PROCESS_MAX_ROWS, TIME_COLUMNS, TIME_LIBRARY
from .istanbul import ISTANBUL
from .model_provenance import numeric_input_identity
from .registry_sequences import check_predictions, evaluated


CONTRACT_VERSION = "registry-feature-contract-5"
AFFINE_CONTRACT_VERSION = "registry-feature-contract-7"
POLYNOMIAL_CONTRACT_VERSION = "registry-feature-contract-8"
FEATURE_VERSION = "formula-lab-same-clock-1"
GROUPS = ("multipliers", "calendar")
HARMONIC = "model:Harmonic regression"
POLYNOMIAL = "model:Calendar polynomial"
MODELS = {f"model:{method.name}": method for method in TIME_LIBRARY if method.kind in ("gaussian-process", "recent-fit")}
AFFINE_MODELS = {f"model:{method.name}": method for method in TIME_LIBRARY if method.kind == "adaptive-linear"}
METHODS = {**MODELS, registry_adaptive_bayes.KEY: registry_adaptive_bayes.METHOD, **AFFINE_MODELS,
           POLYNOMIAL: next(method for method in TIME_LIBRARY if method.kind == "calendar-polynomial")}
OBJECTIVES = {"gaussian-process": "Fixed-kernel Gaussian log marginal likelihood",
              "recent-fit": "Ridge squared log error with a fixed scoring-time modulation",
              "adaptive-linear": "Ridge squared log-multiplier error with unit coefficient penalty",
              "calendar-polynomial": "Ridge squared log-multiplier error on linear and polynomial clock coordinates",
              "adaptive-bayes": registry_adaptive_bayes.OBJECTIVE}
COLUMNS = tuple(dict.fromkeys(column for method in MODELS.values() for column in method.features))
ADAPTIVE_COLUMNS = (*COLUMNS, "recent_log_shift")
AFFINE_COLUMNS = tuple(dict.fromkeys((*ADAPTIVE_COLUMNS, *(column for method in AFFINE_MODELS.values()
                                                         for column in method.features), "local_clock_seconds")))


def model_groups(key):
    return ("calendar",) if key in (HARMONIC, POLYNOMIAL) else GROUPS


def incompatibility(groups, *, key=None):
    if key in (HARMONIC, POLYNOMIAL):
        if "calendar" not in groups or not set(groups) <= set(GROUPS):
            return f"{METHODS[key].name} requires Istanbul calendar. Clear Round metadata."
        return None
    if len(groups) != len(GROUPS) or set(groups) != set(GROUPS):
        return "This calendar model requires Prior multipliers and Istanbul calendar. Clear Round metadata."
    return None


def feature_columns(include_recent, include_affine):
    if include_affine:
        return AFFINE_COLUMNS
    return ADAPTIVE_COLUMNS if include_recent else COLUMNS


def fit_matrix(rounds, config, check, *, include_recent=False, include_affine=False):
    from .adaptive_time import temporal_matrix

    matrix, _, _ = temporal_matrix(rounds, config.threshold, check, window_minutes=config.window_minutes,
                                   recent_days=config.recent_days)
    columns = feature_columns(include_recent, include_affine)
    return matrix[:, [TIME_COLUMNS.index(column) for column in columns]]


def reference_matrix(rounds, settings, check, *, include_recent=False, include_affine=False):
    """Rebuild earlier-date clock features using indexed receipt prefixes."""
    minutes, recent_days = settings["window_minutes"], settings["recent_days"]
    if (type(minutes) is not int or not 1 <= minutes <= 60
            or type(recent_days) is not int or not 1 <= recent_days <= 14):
        raise ValueError("The archived same-clock configuration is outside the registered bounds.")
    width = minutes * 60
    bins = defaultdict(list)
    positions = []
    for i, row in enumerate(rounds):
        if i % 256 == 0:
            check()
        clock = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)
        second = clock.hour * 3600 + clock.minute * 60 + clock.second
        # Shift bucket edges to the midpoints between the registered clock centers.
        bucket = ((second + width // 2) % 86400) // width
        day = clock.date().toordinal()
        positions.append((day, bucket, second, clock))
        bins[day, bucket].append((row.available, i, log(row.multiplier)))
    cached = {}
    for key, items in bins.items():
        ordered = sorted(items)
        cached[key] = ([available for available, _, _ in ordered], list(accumulate(
            (value for _, _, value in ordered), initial=0.)))
    columns = feature_columns(include_recent, include_affine)
    output = np.empty((len(rounds), len(columns)), dtype=np.float64)
    if include_recent or include_affine:
        from .formula_library import WINDOW
        from .registry_sequences import released_history

        recent = released_history(rounds, check, width=WINDOW)
    for i, (row, (day, bucket, second, clock)) in enumerate(zip(rounds, positions, strict=True)):
        if i % 256 == 0:
            check()
        means, counts = [], []
        for offset in (0, recent_days):
            total, count = 0., 0
            for lag in range(offset + 1, offset + recent_days + 1):
                timestamps, prefix = cached.get((day - lag, bucket), ((), (0.,)))
                eligible = bisect_left(timestamps, row.start)
                total += prefix[eligible]
                count += eligible
            means.append(total / count if count else np.nan)
            counts.append(count)
        hour_angle = 2 * pi * second / 86400
        week_angle = 2 * pi * (clock.weekday() + second / 86400) / 7
        # Formula Laboratory stores the inherited day harmonics in float32.
        result = {"hour_sin": np.float32(sin(hour_angle)), "hour_cos": np.float32(cos(hour_angle)),
                  "weekly_sin": sin(week_angle), "weekly_cos": cos(week_angle),
                  "same_clock_recent_log": means[0], "same_clock_date_shift": means[0] - means[1]}
        if include_recent or include_affine:
            released = recent[i, np.isfinite(recent[i])]
            result["recent_log_shift"] = released[-8:].mean() - released.mean() if len(released) >= 8 else np.nan
        if include_affine:
            # The fixed second harmonic uses the rounded base coordinates promoted to float64.
            sine, cosine = (np.float64(result[name]) for name in ("hour_sin", "hour_cos"))
            elapsed = ((row.start - rounds[i - 1].start) / 1e6 if i and
                       rounds[i - 1].available < row.start else np.nan)
            result.update(hour_sin_2=2 * sine * cosine, hour_cos_2=cosine**2 - sine**2,
                          same_clock_older_log=means[1], same_clock_recent_count=counts[0],
                          elapsed_round_seconds=elapsed, local_year=clock.year, local_month=clock.month,
                          local_day=clock.day, local_weekday=clock.weekday(), local_hour=clock.hour,
                          local_minute=clock.minute, local_second=clock.second, iso_week=clock.isocalendar().week,
                          unix_seconds=row.start / 1e6, local_clock_seconds=second)
        output[i] = [result[column] for column in columns]
    return output


def input_receipt(prepared, method, raw, filled, medians, clock, *, polynomial_basis=None):
    train, score = prepared.train, prepared.holdout
    result = prepared.identity(model_groups(f"model:{method.name}"), raw)
    result.update(feature_version=FEATURE_VERSION, columns=list(method.features), calendar_inputs=clock,
                  median_fill=medians.tolist(), imputed_training_design=numeric_input_identity(filled[train]),
                  imputed_scoring_design=numeric_input_identity(filled[score]),
                  training_response=numeric_input_identity(prepared.target[train] if method.kind == "adaptive-bayes"
                                                         else np.log(prepared.target[train])))
    if polynomial_basis is not None:
        result["polynomial_basis"] = {"columns": [*method.features, *CALENDAR_CLOCK_TERMS],
                                      "training_design": numeric_input_identity(polynomial_basis[train]),
                                      "scoring_design": numeric_input_identity(polynomial_basis[score])}
    return result


def selected(method, matrix):
    return matrix[:, [AFFINE_COLUMNS.index(name) for name in method.features]]


def fit(item, row, prepared, matrix, clock, check):
    from .adaptive_time import calendar_polynomial_design, fit_calendar_polynomial, smoothed
    from .formula_lab import imputation, impute, point_outputs
    from .formula_library import linear_formula
    from .registry_features import CONTRACTS

    key = item["key"]
    method = METHODS[key]
    row.update(feature_groups=list(model_groups(key)), feature_contract=CONTRACTS[key].payload(),
               model_objective=OBJECTIVES[method.kind])
    train, score = prepared.train, prepared.holdout
    if len(train) < CONTRACTS[key].minimum_training_rows:
        return dict(row, reason="The frozen training partition has too few rows for this calendar fit.")
    raw = selected(method, matrix)
    medians = imputation(raw[train])
    values = impute(raw, medians)
    responses = prepared.target[train]
    check()
    names = list(method.features)
    basis = None
    if method.kind == "adaptive-bayes":
        model = linear_formula(values[train], responses, names, "bayes")
    elif method.kind == "adaptive-linear":
        model = linear_formula(values[train], responses, names, "ar")
    elif method.kind == "calendar-polynomial":
        model = fit_calendar_polynomial(method, values[train], responses)
        basis = calendar_polynomial_design(values)
    else:
        model = smoothed(method.kind, values[train], responses, tuple(range(len(names))), names)
    check()
    try:
        raw_outputs, points, _ = point_outputs(model, values, np.empty((len(values), 0)), score, medians)
        inputs = input_receipt(prepared, method, raw, values, medians, clock, polynomial_basis=basis)
        result = evaluated(row, model.parameters, model.convergence, inputs, points.tolist(),
                           {"rounds": len(points), "mae": float(np.mean(abs(prepared.target[score] - points)))},
                           model.expression)
        if method.kind == "adaptive-bayes":
            registry_adaptive_bayes.archive_holdout(result, values[score], prepared.target[score], raw_outputs)
    except ValueError as error:
        return dict(row, status="Invalid", reason=str(error), convergence=model.convergence)
    return result


def verify_gaussian(row, training, targets):
    from scipy.linalg import cholesky
    from scipy.spatial.distance import cdist

    from .optimizer_evidence import verify_calendar_optimizer

    state = row["parameters"]
    optimization = row["convergence"]["optimization"]
    verify_calendar_optimizer(optimization, "gaussian-process", state, len(training))
    settings, stopping = optimization["settings"], optimization["stopping"]
    subset = np.linspace(0, len(training) - 1, min(GAUSSIAN_PROCESS_MAX_ROWS, len(training)), dtype=int)
    centers = training[subset]
    response = targets[subset]
    mean, scale = float(np.mean(response)), float(np.std(response))
    normalized = (response - mean) / (scale or 1.)
    expected = {"design": numeric_input_identity(centers), "response": numeric_input_identity(normalized)}
    if (settings.get("transformed_fit_inputs") != expected or not np.array_equal(state["centers"], centers)
            or state["target_log_mean"] != mean or state["target_log_scale"] != scale
            or not settings["normalize_y"] or settings["alpha"] != 1e-10):
        return False
    covariance = np.exp(-cdist(centers, centers, "sqeuclidean") / 2)
    covariance.flat[::len(centers) + 1] += .8 + settings["alpha"]
    weights = np.asarray(state["weights"], dtype=float)
    factor = cholesky(covariance, lower=True)
    likelihood = float(-.5 * (normalized @ weights) - np.log(np.diag(factor)).sum() - len(centers) * log(2 * pi) / 2)
    return (np.allclose(covariance @ weights, normalized, atol=1e-10, rtol=1e-10)
            and isclose(stopping["log_marginal_likelihood"], likelihood, abs_tol=1e-10, rel_tol=1e-10))


def verify_ridge(row, training, targets, kind):
    from .formula_library import TINY
    from .optimizer_evidence import verify_linear_formula

    state, diagnostics = row["parameters"], row["convergence"]
    optimization = diagnostics["optimization"]
    verify_linear_formula(optimization, kind, diagnostics, state, len(training))
    settings = optimization["settings"]
    center = np.median(training, axis=0)
    scale = np.std(training, axis=0)
    scale[scale < TINY] = 1.
    normalized = (training - center) / scale
    expected = {"design": numeric_input_identity(normalized), "response": numeric_input_identity(targets)}
    if settings.get("transformed_fit_inputs") != expected or settings["effective"]["alpha"] != 1.:
        return False
    mean = normalized.mean(axis=0)
    centered = normalized - mean
    centered_response = targets - targets.mean()
    slopes = np.linalg.solve(centered.T @ centered + np.eye(centered.shape[1]), centered.T @ centered_response)
    coefficients = slopes / scale
    intercept = targets.mean() - mean @ slopes - coefficients @ center
    return (np.allclose(coefficients, state["coefficients"], atol=1e-10, rtol=1e-10)
            and isclose(intercept, state["intercept"], abs_tol=1e-10, rel_tol=1e-10))


def verify(row, prepared, matrix, clock, check):
    from .fitted_replay import state_kernel
    from .formula_lab import imputation, impute

    method = METHODS[row["live_key"]]
    raw = selected(method, matrix)
    train, score = prepared.train, prepared.holdout
    medians = imputation(raw[train])
    values = impute(raw, medians)
    basis = None
    if method.kind == "calendar-polynomial":
        fraction = values[:, 0] / 86400
        basis = np.column_stack((*values.T, np.square(fraction), np.power(fraction, 3)))
    inputs = input_receipt(prepared, method, raw, values, medians, clock, polynomial_basis=basis)
    scorer, _ = state_kernel(method, row["parameters"], method.features)
    estimates = []
    for begin in range(0, len(score), 256):
        check()
        estimates.extend(np.maximum(1., scorer(values[score[begin:begin + 256]], None)))
    exact, difference = check_predictions(row, inputs, estimates)
    if method.kind == "adaptive-bayes":
        posterior, uncertainty, sensitivity = registry_adaptive_bayes.verify(
            row, values[train], prepared.target[train], values[score], prepared.target[score])
        return exact, difference, {"optimizer inputs and independently reconstructed posterior": posterior,
                                   "holdout predictive deviations, intervals and calibration": uncertainty,
                                   "conditional prior sensitivity": sensitivity}
    training, response = (values if basis is None else basis)[train], np.log(prepared.target[train])
    verified = (verify_gaussian(row, training, response) if method.kind == "gaussian-process"
                else verify_ridge(row, training, response, method.kind))
    return exact, difference, {"optimizer evidence and transformed training inputs": bool(verified)}

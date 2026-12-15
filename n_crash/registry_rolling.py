"""Typed windows and independent replay for fixed Formula Laboratory aggregations."""

from math import exp, fsum, isfinite, log
from statistics import median

import numpy as np

from .formula_library import (DIRECT_EXPONENTIAL_DECAY, DIRECT_WINDOW, LIBRARY, ROLLING_BLOCKS, ROLLING_HALF_LIFE, ROLLING_TRIM,
                              TREND_CLIP, TREND_STEP, TREND_WINDOW)
from .registry_sequences import check_predictions, evaluated, released_history


MEDIAN_CONTRACT = "registry-feature-contract-11"
TAIL_MEAN_CONTRACT = "registry-feature-contract-12"
GEOMETRIC_BLOCK_CONTRACT = "registry-feature-contract-13"
DAMPED_TREND_CONTRACT = "registry-feature-contract-14"
DIRECT_CONTRACT = "registry-feature-contract-15"
MEDIAN_FEATURES = "formula-lab-median-windows-1"
TAIL_MEAN_FEATURES = "formula-lab-tail-mean-windows-1"
GEOMETRIC_BLOCK_FEATURES = "formula-lab-geometric-block-windows-1"
DAMPED_TREND_FEATURES = "formula-lab-damped-trend-windows-1"
DIRECT_FEATURES = "formula-lab-direct-windows-1"
GROUPS = ("multipliers",)
ROLLING = "model:Rolling median"
WEIGHTED = "model:Exponentially weighted median"
TRIMMED = "model:Trimmed moving average"
WINSORIZED = "model:Winsorized moving average"
GEOMETRIC = "model:Exponentially weighted geometric mean"
BLOCK_MEDIAN = "model:Median of block medians"
DAMPED_TREND = "model:Damped log trend"
ARITHMETIC = "model:Arithmetic mean"
DIRECT_OPERATIONS = {ARITHMETIC: "arithmetic", "model:Geometric mean": "geometric", "model:Harmonic mean": "harmonic",
                     "model:Weighted moving average": "linear-weighted", "model:Exponential moving average": "decay-weighted"}
MEDIAN_MODELS = (ROLLING, WEIGHTED)
TAIL_MEAN_MODELS = (TRIMMED, WINSORIZED)
GEOMETRIC_BLOCK_MODELS = (GEOMETRIC, BLOCK_MEDIAN)
OBJECTIVES = {ROLLING: "Median of released raw multipliers", WEIGHTED: "Recency-weighted median of released multipliers",
              TRIMMED: "Mean after discarding both tails of released multipliers",
              WINSORIZED: "Mean after capping both tails of released multipliers",
              GEOMETRIC: "Recency-weighted geometric mean of released multipliers",
              BLOCK_MEDIAN: "Median of within-block medians of released multipliers",
              DAMPED_TREND: "Recent log level with a bounded half-step trend adjustment",
              **{key: f"{key.removeprefix('model:')} of released raw multipliers" for key in DIRECT_OPERATIONS}}
MODELS = {f"model:{method.name}": method for method in LIBRARY if f"model:{method.name}" in OBJECTIVES}
CONTRACT_VERSIONS = {
    **dict.fromkeys(MEDIAN_MODELS, (MEDIAN_CONTRACT, MEDIAN_FEATURES)),
    **dict.fromkeys(TAIL_MEAN_MODELS, (TAIL_MEAN_CONTRACT, TAIL_MEAN_FEATURES)),
    **dict.fromkeys(GEOMETRIC_BLOCK_MODELS, (GEOMETRIC_BLOCK_CONTRACT, GEOMETRIC_BLOCK_FEATURES)),
    DAMPED_TREND: (DAMPED_TREND_CONTRACT, DAMPED_TREND_FEATURES),
    **dict.fromkeys(DIRECT_OPERATIONS, (DIRECT_CONTRACT, DIRECT_FEATURES)),
}


def incompatibility(key, groups):
    if "multipliers" not in groups or not set(groups) <= {"multipliers", "calendar"}:
        if key in GEOMETRIC_BLOCK_MODELS or key == DAMPED_TREND or key in DIRECT_OPERATIONS:
            return "This formula requires Prior multipliers. Clear Round metadata."
        model = "median" if key in MEDIAN_MODELS else "moving average"
        return f"This {model} model requires Prior multipliers. Clear Round metadata."
    return None


def settings(key):
    if key == ROLLING:
        return {"operation": "median", "window": DIRECT_WINDOW, "min_history": 1, "transform": "raw multiplier"}
    if key in DIRECT_OPERATIONS:
        fixed = {"operation": DIRECT_OPERATIONS[key], "window": DIRECT_WINDOW,
                 "min_history": 1, "transform": "raw multiplier"}
        if fixed["operation"] == "decay-weighted":
            fixed["decay"] = DIRECT_EXPONENTIAL_DECAY
        return fixed
    operation, window, minimum, _ = MODELS[key].settings
    base = {"operation": operation, "window": window, "min_history": minimum, "transform": "natural logarithm"}
    if key in (WEIGHTED, GEOMETRIC):
        return dict(base, half_life=ROLLING_HALF_LIFE)
    if key == BLOCK_MEDIAN:
        return dict(base, blocks=ROLLING_BLOCKS,
                    block_partition="Consecutive blocks with any extra observations in the earliest blocks.")
    if key == DAMPED_TREND:
        return dict(base, level_window=TREND_WINDOW, slope_step=TREND_STEP, slope_clip=TREND_CLIP)
    if key == TRIMMED:
        return dict(base, tail_fraction=ROLLING_TRIM, tail_count_rounding="floor")
    return dict(base, tail_fraction=ROLLING_TRIM, quantile_interpolation="linear")


def fit_inputs(rounds, threshold, check):
    from .formula_library import replay_matrix

    raw = np.full((len(rounds), DIRECT_WINDOW), np.nan)
    matrix, logs, _ = replay_matrix(rounds, threshold, check, raw_history=raw)
    return matrix, logs, raw


def reference_history(rounds, check):
    width = max(settings(key)["window"] for key in MODELS)
    return released_history(rounds, check, width=width, logarithmic=False)


def input_receipt(key, prepared, windows, parameters):
    _, feature_version = CONTRACT_VERSIONS[key]
    return dict(prepared.identity(GROUPS, windows), feature_version=feature_version,
                preprocessing={**parameters, "missing": "Exclude missing entries without imputation.",
                               "availability": "Same-session outcomes received strictly before round start."},
                fits_training_response=False)


def fit(key, row, prepared, inputs, check):
    from .formula_lab import point_outputs
    from .formula_library import fit_method
    from .registry_features import CONTRACTS

    row.update(feature_groups=list(GROUPS), feature_contract=CONTRACTS[key].payload(), model_objective=OBJECTIVES[key])
    parameters = settings(key)
    matrix, logs, raw = inputs
    direct = MODELS[key].kind == "direct"
    windows = raw if direct else logs[:, -parameters["window"]:]
    train, score = prepared.train, np.asarray(prepared.holdout)
    check()
    model = fit_method(MODELS[key], matrix[train], logs[train], prepared.target[train], seed=0)
    if any(value != parameters[name] for name, value in model.parameters.items()):
        raise ValueError("Formula Laboratory returned a different fixed window configuration.")
    provenance = {"status": "fixed_configuration_no_fit", "iterations": None}
    receipt = input_receipt(key, prepared, windows, parameters)
    supported = score[model.supports(matrix[score], logs[score])]
    if len(supported) < 2:
        return dict(row, reason="Fewer than two matched holdout rows have the required released history.")
    try:
        _, points, _ = point_outputs(model, matrix, logs, supported, np.zeros(matrix.shape[1]))
    except ValueError as error:
        return dict(row, status="Invalid", reason=str(error))
    by_index = dict(zip(supported, points.tolist(), strict=True))
    expression = OBJECTIVES[key] if direct else model.expression
    result = evaluated(row, parameters, provenance, receipt, [by_index.get(index) for index in score],
                       {"rounds": len(points), "mae": float(np.mean(abs(prepared.target[supported] - points)))}, expression)
    return dict(result, reason="Fixed window configuration scored on the frozen holdout.")


def reference_point(parameters, window):
    present = [float(value) for value in window if isfinite(value)]
    if len(present) < parameters["min_history"]:
        return None
    operation = parameters["operation"]
    if operation == "median":
        return median(present)
    if parameters["transform"] == "raw multiplier":
        return reference_direct(parameters, present)
    if operation == "damped-trend":
        return reference_trend(parameters, present)
    if operation == "blocks":
        block_count = parameters["blocks"]
        width, surplus = divmod(len(present), block_count)
        block_medians = []
        start = 0
        for index in range(block_count):
            stop = start + width + (index < surplus)
            block_medians.append(median(exp(value) for value in present[start:stop]))
            start = stop
        return median(block_medians)
    if operation in ("trimmed", "winsorized"):
        ordered = sorted(map(exp, present))
        fraction = parameters["tail_fraction"]
        if operation == "trimmed":
            count = int(fraction * len(ordered))
            retained = ordered[count:len(ordered) - count]
            return fsum(retained) / len(retained)
        lower = reference_quantile(ordered, fraction)
        upper = reference_quantile(ordered, 1 - fraction)
        return fsum(min(upper, max(lower, value)) for value in ordered) / len(ordered)
    weights = [2. ** (-(len(present) - index - 1) / parameters["half_life"]) for index in range(len(present))]
    if operation == "decay-geometric":
        return exp(fsum(value * weight for value, weight in zip(present, weights, strict=True)) / fsum(weights))
    midpoint = fsum(weights) / 2
    ordered = sorted(zip(present, weights, strict=True))
    cumulative = 0.
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= midpoint:
            return max(1., exp(value))


def reference_quantile(ordered, probability):
    position = (len(ordered) - 1) * probability
    index = int(position)
    lower, upper = ordered[index], ordered[min(index + 1, len(ordered) - 1)]
    return lower + (upper - lower) * (position - index)


def reference_direct(parameters, multipliers):
    operation = parameters["operation"]
    count = len(multipliers)
    if operation == "arithmetic":
        return fsum(multipliers) / count
    if operation == "geometric":
        return exp(fsum(map(log, multipliers)) / count)
    if operation == "harmonic":
        return count / fsum(1. / value for value in multipliers)
    weights = (list(range(1, count + 1)) if operation == "linear-weighted" else
               [parameters["decay"] ** age for age in range(count - 1, -1, -1)])
    return fsum(value * weight for value, weight in zip(multipliers, weights, strict=True)) / fsum(weights)


def reference_trend(parameters, logs):
    count = len(logs)
    mean_log = fsum(logs) / count
    mean_index = (count - 1) / 2
    index_sum_squares = count * (count * count - 1) / 12
    slope = fsum((index - mean_index) * (value - mean_log) for index, value in enumerate(logs)) / index_sum_squares
    adjustment = parameters["slope_step"] * slope
    limit = parameters["slope_clip"]
    bounded = max(-limit, min(limit, adjustment))
    width = parameters["level_window"]
    level = fsum(logs[-width:]) / width
    return max(1., exp(level + bounded))


def verify(row, prepared, raw, check):
    key = row["live_key"]
    parameters = settings(key)
    windows = raw[:, -parameters["window"]:]
    if MODELS[key].kind != "direct":
        windows = np.log(windows)
    receipt = input_receipt(key, prepared, windows, parameters)
    frozen = (row["parameters"] == parameters and row["training_inputs"] == receipt
              and row["convergence"] == {"status": "fixed_configuration_no_fit", "iterations": None})
    points = []
    for position, index in enumerate(prepared.holdout):
        if position % 256 == 0:
            check()
        points.append(reference_point(parameters, windows[index]))
    exact, difference = check_predictions(row, receipt, points)
    return exact, difference, frozen

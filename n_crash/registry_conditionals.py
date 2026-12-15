"""Independent archived point replay for Markov chain and Streak-conditioned median."""

from bisect import bisect_left
from statistics import median

import numpy as np

from .formula_library import (LIBRARY, MARKOV_MINIMUM, POINT_BUCKETS, STREAK_PRIOR_WEIGHT, STREAK_THRESHOLD,
                              STREAK_WINDOW, point_group_receipt)
from .model_provenance import numeric_input_identity
from .registry_sequences import check_predictions


CONTRACT_VERSION = "registry-feature-contract-10"
FEATURE_VERSION = "formula-lab-conditional-history-1"
GROUPS = ("multipliers",)
MODELS = {f"model:{method.name}": method for method in LIBRARY if method.kind in ("markov", "streak-median")}
OBJECTIVES = {"markov": "Conditional multiplier medians by prior outcome bucket and smoothed transition counts",
              "streak-median": "Training-median shrinkage by trailing run below the fixed cutoff"}
LOG_BUCKETS = np.log(POINT_BUCKETS).tolist()
LOG_STREAK_THRESHOLD = np.log(STREAK_THRESHOLD)


def incompatibility(groups):
    if "multipliers" not in groups or not set(groups) <= {"multipliers", "calendar"}:
        return "This conditional point model requires Prior multipliers. Clear Round metadata."
    return None


def history_width(method):
    return 1 if method.kind == "markov" else STREAK_WINDOW


def input_receipt(method, prepared, history):
    windows = history[:, -history_width(method):]
    return dict(prepared.identity(GROUPS, windows), feature_version=FEATURE_VERSION,
                preprocessing={"window": history_width(method), "transform": "natural logarithm",
                               "availability": "Same-session outcomes received strictly before round start."},
                training_response=numeric_input_identity(prepared.target[prepared.train]))


def group_for(method, history):
    if not np.isfinite(history[-1]):
        return None
    if method.kind == "markov":
        return bisect_left(LOG_BUCKETS, history[-1])
    count = 0
    for value in reversed(history[-STREAK_WINDOW:]):
        if not np.isfinite(value) or value >= LOG_STREAK_THRESHOLD:
            break
        count += 1
    return count


def reference_state(method, history, response, check):
    positions, symbols = [], []
    samples = [[] for _ in range(4)]
    for index, prior in enumerate(history):
        if index % 256 == 0:
            check()
        symbol = group_for(method, prior)
        if symbol is not None:
            positions.append(index)
            symbols.append(symbol)
            samples[symbol].append(response[index])
    rows = np.asarray(positions, dtype=np.intp)
    groups = np.asarray(symbols, dtype=np.intp)
    if method.kind == "markov":
        target = [bisect_left(LOG_BUCKETS, value) for value in np.log(response[rows])]
        transitions = [[1] * 4 for _ in range(4)]
        for previous, current in zip(symbols, target, strict=True):
            transitions[previous][current] += 1
        state = {"buckets": list(map(int, POINT_BUCKETS)),
                 "transition": [[count / sum(bucket) for count in bucket] for bucket in transitions],
                 "conditional_medians": [float(median(sample)) if len(sample) >= MARKOV_MINIMUM else None
                                         for sample in samples]}
        optimizer = point_group_receipt(method.kind, rows, groups, response, state,
                                        next_buckets=np.asarray(target, dtype=np.intp))
    else:
        prior = float(median(response))
        counts = list(map(len, samples))
        medians = [(count * float(median(sample)) + STREAK_PRIOR_WEIGHT * prior) / (count + STREAK_PRIOR_WEIGHT)
                   if count else None for count, sample in zip(counts, samples, strict=True)]
        state = {"shrinkage_prior": prior, "group_medians": medians, "counts": counts}
        optimizer = point_group_receipt(method.kind, rows, groups, response, state)
    return state, optimizer


def verify(row, prepared, history, check):
    method = MODELS[row["live_key"]]
    train, score = prepared.train, prepared.holdout
    state, optimizer = reference_state(method, history[train], prepared.target[train], check)
    verified = row["parameters"] == state and row["convergence"]["optimization"] == optimizer
    medians = state["conditional_medians" if method.kind == "markov" else "group_medians"]
    expected = []
    for position, index in enumerate(score):
        if position % 256 == 0:
            check()
        group = group_for(method, history[index])
        expected.append(medians[group] if group is not None else None)
    exact, difference = check_predictions(row, input_receipt(method, prepared, history), expected)
    return exact, difference, verified

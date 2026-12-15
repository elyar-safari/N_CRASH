"""Typed, retrospective Registry adapters for the existing sequence estimators."""

from bisect import bisect_left
from collections import defaultdict
from math import exp, fsum, log

import numpy as np

from .adaptive_time import SWITCHING_MAX_ROWS, SWITCHING_MIN_ROWS, SWITCHING_WINDOW
from .model_provenance import numeric_input_identity, state_digest
from .optimizer_evidence import model_optimization, verify_calendar_optimizer
from .sequence_models import HMM, NEURAL_MODELS, SETTINGS


HMM_KEY = "probability:hidden-markov-model"
SWITCHING = "model:Markov switching regression"
MODELS = {HMM_KEY: HMM, **{f"probability:{name.lower().replace(' ', '-')}": name for name in NEURAL_MODELS},
          SWITCHING: "Markov switching regression"}
CONTRACT_VERSION = "registry-feature-contract-3"
OBJECTIVES = {HMM_KEY: "Categorical hidden-state log likelihood", SWITCHING: "Two-regime Gaussian log-AR(1) likelihood"}
NEURAL_OBJECTIVE = "Binary cross-entropy with logits (AdamW)"


def incompatibility(key, groups):
    if key == HMM_KEY and groups:
        return "The categorical HMM uses prior threshold outcomes. Clear the feature groups."
    if key == SWITCHING and tuple(groups) != ("multipliers",):
        return "Markov switching requires Prior multipliers alone. The calendar window selects scoring rows."
    if key not in (HMM_KEY, SWITCHING) and not groups:
        return "Choose at least one compatible feature group for the neural sequence."
    return None


def window_identity(begins, indices, previous_only):
    from .sequence_models import window_indices

    past, valid = window_indices(begins, indices, previous_only=previous_only)
    return numeric_input_identity(np.where(valid, past, -1).astype(np.int64))


def sequence_inputs(prepared, matrix, groups, labels, begins, state, kind, *, independent=False):
    from .sequence_models import transform_features

    train, score = map(np.asarray, (prepared.train, prepared.holdout))
    identify = reference_window_identity if independent else window_identity
    details = prepared.identity(groups, matrix)
    details.update(training_response=numeric_input_identity(labels[train].astype(np.int64 if kind == "hmm" else np.float32)),
                   training_windows=identify(begins, train, kind == "hmm"),
                   scoring_windows=identify(begins, score, kind == "hmm"),
                   timing=numeric_input_identity(np.array([(row.start, row.available) for row in prepared.rounds], dtype=np.int64)))
    if kind == "neural":
        prep = state["preprocessing"]
        transformed = transform_features(matrix, np.asarray(prep["center"]), np.asarray(prep["scale"]))
        details["prepared_design"] = numeric_input_identity(transformed[train])
        details["prepared_scoring"] = numeric_input_identity(transformed[:score[-1] + 1])
    return details


def fit(item, row, prepared, groups, threshold, seed, cancel):
    from .research_control import check_cancelled
    from .registry_features import CONTRACTS

    key = item["key"]
    contract = CONTRACTS[key]
    row.update(feature_groups=list(groups), feature_contract=contract.payload(),
               model_objective=OBJECTIVES.get(key, NEURAL_OBJECTIVE))
    if len(prepared.train) < contract.minimum_training_rows:
        return dict(row, reason="The frozen training partition has too few rows for this model.")
    matrix, _ = prepared.design(groups)
    check_cancelled(cancel)
    if key == SWITCHING:
        return fit_switching(row, prepared, matrix, groups, threshold, cancel)

    from .research_models import quality
    from .sequence_models import sequence_predictions, sequence_starts

    train, score = map(np.asarray, (prepared.train, prepared.holdout))
    labels = prepared.target >= threshold
    name = MODELS[key]
    predictions, unavailable, runtime = sequence_predictions(prepared.rounds, matrix, labels, train, score,
                                                              "cpu", seed, cancel, methods=(name,))
    if name not in predictions:
        return dict(row, reason=unavailable[name])
    values = predictions[name]
    if not np.isfinite(values).all() or np.any((values < 0) | (values > 1)):
        return dict(row, reason="Sequence inference produced invalid threshold probabilities.")
    state = runtime["fitted_models"][name]
    metadata = {key: runtime[key] for key in ("settings", "models", "torch_version", "hmmlearn_version") if key in runtime}
    kind = "hmm" if key == HMM_KEY else "neural"
    inputs = sequence_inputs(prepared, matrix, groups, labels, sequence_starts(prepared.rounds), state, kind)
    return evaluated(row, state, {"optimization": state["optimization"]}, inputs, values.tolist(),
                     dict(quality(labels[score], values), rounds=len(score)),
                     "Forward threshold-state filtering" if kind == "hmm" else "Sigmoid of archived causal network output",
                     sequence_settings=metadata)


def fit_switching(row, prepared, matrix, groups, threshold, cancel):
    from .adaptive_time import switching
    from .formula_lab import point_outputs
    from .formula_library import replay_matrix
    from .optimizer_evidence import OptimizerStopped
    from .research_control import check_cancelled

    check = lambda: check_cancelled(cancel)
    _, history, _ = replay_matrix(prepared.rounds, threshold, check)
    history = history[:, -SWITCHING_WINDOW:]
    train, score = map(np.asarray, (prepared.train, prepared.holdout))
    try:
        model = switching(history[train], prepared.target[train])
    except OptimizerStopped as error:
        return dict(row, reason=str(error), convergence={"optimization": error.evidence})
    except ValueError as error:
        return dict(row, reason=str(error))
    check()
    empty = np.empty((len(history), 0))
    supported = score[model.supports(empty[score], history[score])]
    if len(supported) < 2:
        return dict(row, reason="Fewer than two matched holdout rows have a released same-session lag.",
                    convergence=model.convergence)
    try:
        _, points, _ = point_outputs(model, empty, history, supported, np.empty(0))
    except ValueError as error:
        return dict(row, status="Invalid", reason=str(error), convergence=model.convergence)
    by_index = dict(zip(supported, points.tolist(), strict=True))
    inputs = switching_inputs(prepared, matrix, groups, history)
    return evaluated(row, model.parameters, model.convergence, inputs,
                     [by_index.get(index) for index in score],
                     {"rounds": len(supported), "mae": float(np.mean(abs(prepared.target[supported] - points)))}, model.expression)


def evaluated(row, parameters, convergence, inputs, values, metrics, expression, **metadata):
    return dict(row, status="Evaluated", reason="Fit on the chronological training partition and scored on the frozen holdout.",
                parameters=parameters, parameter_sha256=state_digest(parameters), expression=expression,
                convergence=convergence, training_inputs=inputs,
                holdout={"point_estimates": values, "protection_flags": [False if x is not None else None for x in values],
                         "metrics": metrics}, **metadata)


def switching_inputs(prepared, matrix, groups, history):
    return dict(prepared.identity(groups, matrix), training_windows=numeric_input_identity(history[prepared.train]),
                scoring_windows=numeric_input_identity(history[prepared.holdout]),
                training_response=numeric_input_identity(np.log(prepared.target[prepared.train])))


def reference_starts(rounds):
    boundaries = [0, *(i for i, (prior, current) in enumerate(zip(rounds, rounds[1:]), 1)
                       if current.session != prior.session or current.start - prior.crash > SETTINGS["max_gap_us"]), len(rounds)]
    return np.repeat(boundaries[:-1], np.diff(boundaries)).astype(np.intp)


def reference_window_identity(begins, indices, previous_only):
    width = SETTINGS["window"]
    windows = np.full((len(indices), width), -1, dtype=np.int64)
    for target, index in zip(windows, indices, strict=True):
        end = index + int(not previous_only)
        begin = max(begins[index], end - width)
        if begin < end:
            target[begin - end:] = range(begin, end)
    return numeric_input_identity(windows)


def reference_hmm(state, rounds, labels, score, starts, check):
    from .sequence_replay import probability_rows

    states = SETTINGS["hmm_states"]
    initial = probability_rows(state["initial"], (states,)).tolist()
    transitions = probability_rows(state["transitions"], (states, states)).T.tolist()
    emissions = probability_rows(state["emissions"], (states, 2)).T.tolist()
    for position, index in enumerate(score):
        if position % 256 == 0:
            check()
        weights = initial
        for j in range(max(starts[index], index - SETTINGS["window"]), index):
            if rounds[j].available < rounds[index].start:
                update = [w * p for w, p in zip(weights, emissions[int(labels[j])], strict=True)]
                weights = [w / fsum(update) for w in update]
            weights = [fsum(a * b for a, b in zip(weights, column, strict=True)) for column in transitions]
        yield fsum(a * b for a, b in zip(weights, emissions[1], strict=True))


def released_history(rounds, check, *, width=SWITCHING_WINDOW, logarithmic=True):
    by_session = defaultdict(list)
    for position, row in enumerate(rounds):
        by_session[row.session].append((row.available, position))
    for receipts in by_session.values():
        receipts.sort()
    history = np.full((len(rounds), width), np.nan)
    for i, row in enumerate(rounds):
        if i % 256 == 0:
            check()
        receipts = by_session[row.session]
        end = bisect_left(receipts, (row.start, 0))
        earlier = [rounds[j].multiplier for _, j in receipts[max(0, end - width):end]]
        if earlier:
            history[i, -len(earlier):] = np.log(earlier) if logarithmic else earlier
    return history


def reference_switching(state, history, check):
    from .fitted_replay import numeric_vector, probability_rows

    columns = probability_rows(state["transition"], 2, 2).T.tolist()
    intercept, slope, variance = (numeric_vector([state[f"{name}[{j}]"] for j in range(2)], 2)
                                  for name in ("const", "x1", "sigma2"))
    if min(variance) <= 0:
        raise ValueError("Archived regime variances must be positive.")
    variance = np.maximum(variance, 1e-8)

    def propagate(weights):
        return [fsum(a * b for a, b in zip(weights, column, strict=True)) for column in columns]

    for position, prior in enumerate(history):
        if position % 256 == 0:
            check()
        if not np.isfinite(prior[-1]):
            yield None
            continue
        weights = [.5, .5]
        for left, right in zip(prior, prior[1:]):
            if np.isfinite(left) and np.isfinite(right):
                scores = [-.5 * ((right - a - b * left)**2 / v + log(v))
                          for a, b, v in zip(intercept, slope, variance, strict=True)]
                update = [p * exp(value - max(scores)) for p, value in zip(propagate(weights), scores, strict=True)]
                weights = [p / fsum(update) for p in update]
        yield max(1., exp(fsum(p * (a + b * prior[-1])
                               for p, a, b in zip(propagate(weights), intercept, slope, strict=True))))


def verify_switching_optimizer(row, history, response):
    optimization = row["convergence"]["optimization"]
    verify_calendar_optimizer(optimization, "switching", row["parameters"], len(history))
    settings = optimization["settings"]
    subset = np.flatnonzero(np.isfinite(history[:, -1]))[-SWITCHING_MAX_ROWS:]
    return (len(subset) >= SWITCHING_MIN_ROWS and settings["subset_positions"] == subset.tolist()
            and settings["transformed_fit_inputs"] == {
                "design": numeric_input_identity(np.column_stack((np.ones(len(subset)), history[subset, -1]))),
                "response": numeric_input_identity(np.log(response[subset]))})


def verify_sequence_optimizer(row, prepared, matrix, starts, kind):
    state, metadata = row["parameters"], row["sequence_settings"]
    settings = metadata["settings"]
    train = np.asarray(prepared.train)
    checked = model_optimization(kind, state, settings, len(train))
    if checked["status"] != "verified" or row["convergence"]["optimization"] != state["optimization"]:
        return False
    if kind == "hmm":
        from .sequence_models import HMM_OPTIONS

        edges = np.flatnonzero((np.diff(train) != 1) | (np.diff(starts[train]) != 0)) + 1
        return (state["segment_lengths"] == np.diff(np.r_[0, edges, len(train)]).tolist()
                and all(checked["settings"].get(key) == value for key, value in HMM_OPTIONS.items()))
    columns = matrix[train].T
    observed = [values[np.isfinite(values)] for values in columns]
    centers = [values.mean() if len(values) else 0. for values in observed]
    variances = [values.var() if len(values) else 0. for values in observed]
    scales = [np.sqrt(value) if value > 1e-12 else 1. for value in variances]
    prep = state["preprocessing"]
    return (np.allclose(prep["center"], centers, rtol=1e-12, atol=1e-12)
            and np.allclose(prep["scale"], scales, rtol=1e-12, atol=1e-12))


def verify(row, prepared, threshold, check, *, cancel=None):
    from .sequence_replay import SequenceInputs, neural_kernel

    key, groups, state = row["live_key"], row["feature_groups"], row["parameters"]
    matrix, _ = prepared.design(groups)
    if key == SWITCHING:
        history = released_history(prepared.rounds, check)
        inputs = switching_inputs(prepared, matrix, groups, history)
        expected = list(reference_switching(state, history[prepared.holdout], check))
        optimizer = verify_switching_optimizer(row, history[prepared.train], prepared.target[prepared.train])
    else:
        score = np.asarray(prepared.holdout)
        labels = prepared.target >= threshold
        starts = reference_starts(prepared.rounds)
        kind = "hmm" if key == HMM_KEY else "neural"
        metadata = row["sequence_settings"]
        if metadata["settings"] != SETTINGS:
            raise ValueError("The saved Registry sequence settings differ from the registered contract.")
        inputs = sequence_inputs(prepared, matrix, groups, labels, starts, state, kind, independent=True)
        optimizer = verify_sequence_optimizer(row, prepared, matrix, starts, kind)
        if kind == "hmm":
            expected = list(reference_hmm(state, prepared.rounds, labels, score, starts, check))
        else:
            kernel = neural_kernel(MODELS[key], state, metadata, matrix.shape[1])
            sequence = SequenceInputs(tuple(prepared.rounds), matrix, score, 0, threshold, starts)
            expected = kernel(matrix, sequence, cancel=cancel).tolist()
    exact, difference = check_predictions(row, inputs, expected)
    return exact, difference, bool(optimizer)


def check_predictions(row, inputs, expected):
    holdout = row["holdout"]
    state = row["parameters"]
    actual, expected = np.asarray(holdout["point_estimates"], dtype=float), np.asarray(expected, dtype=float)
    if actual.shape != expected.shape:
        return False, 0.
    eligible = np.isfinite(expected)
    paired = eligible & np.isfinite(actual)
    difference = float(np.max(np.abs(actual[paired] - expected[paired]))) if paired.any() else 0.
    exact = (inputs == row["training_inputs"] and state_digest(state) == row["parameter_sha256"]
             and holdout["protection_flags"] == [False if available else None for available in eligible]
             and np.allclose(actual, expected, rtol=1e-11, atol=1e-11, equal_nan=True))
    return bool(exact), difference

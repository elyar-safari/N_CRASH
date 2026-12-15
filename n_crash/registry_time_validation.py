"""Typed Registry access to the existing Istanbul-time comparison methods."""

from collections import Counter

import numpy as np

from .benchmark_replay import benchmark_kernel
from .live_times import keys
from .model_provenance import numeric_input_identity, state_digest
from .registry_benchmark import dependencies, reference_design
from .registry_sequences import check_predictions
from .research_data import FEATURES, fingerprint, split_indices
from .research_models import quality
from .statistical_estimators import shrunk_rate
from .time_validation import CALENDAR, compare_time_features


CONTRACT = "registry-feature-contract-20"
FEATURE_VERSION = "istanbul-time-registry-inputs-1"
BASELINE = "time-probability:historical-frequency"
BINS = {"time-probability:hour-of-day": ("Hour of day", 0), "time-probability:minute-of-hour": ("Minute of hour", 1),
        "time-probability:day-of-week": ("Day of week", 2),
        "time-probability:time-of-day-quarter-hour": ("Time-of-day quarter hour", 4)}
CORE = {"logistic-regression": "Logistic regression", "random-forest": "Random forest", "extra-trees": "Extra trees",
        "simple-ensemble": "Simple ensemble", "weighted-ensemble": "Weighted ensemble", "stacked-ensemble": "Stacked ensemble"}
VARIANTS = {f"time-probability:{key}:{suffix}": (method, label) for key, method in CORE.items()
            for suffix, label in (("no-time", "no time"), ("istanbul-time", "Istanbul time"))}
MODELS = {BASELINE: "Historical frequency", **{key: value[0] for key, value in BINS.items()},
          **{key: f"{method} · {suffix}" for key, (method, suffix) in VARIANTS.items()}}
COMPOSITIONS = {"Simple ensemble": "Simple average", "Weighted ensemble": "Weighted average",
                "Stacked ensemble": "Stacked logistic regression"}


def required_groups(key):
    if key == BASELINE:
        return ()
    if key in BINS:
        return ("calendar",)
    return ("multipliers", "calendar") if VARIANTS[key][1] == "Istanbul time" else ("multipliers",)


def coordinates(key):
    if key not in VARIANTS:
        return ()
    use_calendar = VARIANTS[key][1] == "Istanbul time"
    return tuple(name for name in FEATURES if use_calendar or name not in CALENDAR)


def incompatibility(key, groups):
    if not set(required_groups(key)) <= set(groups) or not set(groups) <= {"multipliers", "calendar"}:
        return "Select the registered prior multipliers or Istanbul calendar inputs for this time comparison."
    return None


def partition_evidence(prepared):
    parts = split_indices(prepared.rounds)[0]
    train = parts["train"]
    ensemble = train[len(train) * 4 // 5:]
    edge = prepared.rounds[ensemble[0]].start
    prefix = [index for index in train if index < ensemble[0] and prepared.rounds[index].available < edge]
    return train, prefix, ensemble


def inputs(key, prepared, threshold, matrix):
    names = coordinates(key)
    raw = matrix[:, [tuple(FEATURES).index(name) for name in names]]
    train, prefix, ensemble = partition_evidence(prepared)
    evidence = dict(prepared.identity(required_groups(key), raw), feature_version=FEATURE_VERSION,
                    coordinates=list(names), threshold=threshold,
                    training_response=numeric_input_identity((prepared.target[train] >= threshold).astype(np.uint8)))
    if names:
        evidence.update(base_training=numeric_input_identity(raw[prefix]), calibration=numeric_input_identity(raw[ensemble]),
                        estimator_training_sha256=fingerprint(prepared.rounds[index] for index in prefix),
                        ensemble_sha256=fingerprint(prepared.rounds[index] for index in ensemble))
    return raw, evidence


def fit(key, row, prepared, threshold, matrix, bundle):
    from .registry_features import CONTRACTS

    name = MODELS[key]
    row.update(feature_groups=list(required_groups(key)), feature_contract=CONTRACTS[key].payload(),
               model_objective="Matched time comparison on the original registered features")
    if bundle["status"] != "completed" or name not in bundle["fitted_models"]:
        return dict(row, reason=bundle.get("reason", "The original time-comparison fit is not available for this cohort."))
    states = dependencies(bundle["fitted_models"], name)
    parameters = {"model": name, "states": states}
    _, evidence = inputs(key, prepared, threshold, matrix)
    trace = bundle["holdout_replay"]
    indexed = dict(zip(trace["round_ids"], trace["probabilities"][name], strict=True))
    points = np.array([indexed[prepared.rounds[index].identifier] for index in prepared.holdout])
    labels = prepared.target[prepared.holdout] >= threshold
    return dict(row, status="Evaluated", reason="The original time-comparison fit scored the selected locked holdout.",
                parameters=parameters, parameter_sha256=state_digest(parameters), training_inputs=evidence,
                convergence={"status": "frozen_time_comparison_state"},
                holdout={"point_estimates": points.tolist(), "protection_flags": [False] * len(points),
                         "metrics": dict(quality(labels, points), rounds=len(points))})


def canonical_name(label):
    name = label.split(" · ", 1)[0]
    return COMPOSITIONS.get(name, name)


def verify(row, prepared, threshold, matrix):
    key = row["live_key"]
    name = MODELS[key]
    states = row["parameters"]["states"]
    train, _, ensemble = partition_evidence(prepared)
    raw, evidence = inputs(key, prepared, threshold, matrix)
    frozen = row["parameters"]["model"] == name and row["convergence"] == {"status": "frozen_time_comparison_state"}
    if key in VARIANTS:
        canonical = {}
        for label, state in states.items():
            canonical[canonical_name(label)] = (dict(state, components=[canonical_name(dep) for dep in state["components"]])
                                                if "components" in state else state)
        anchor = canonical_name(name)
        predict = benchmark_kernel(anchor, canonical, raw.shape[1], set(), None)
        points = predict(raw[prepared.holdout], None)
        if anchor == "Weighted average":
            columns = [benchmark_kernel(component, canonical, raw.shape[1], set(), None)(raw[ensemble], None)
                       for component in canonical[anchor]["components"]]
            labels = prepared.target[ensemble] >= threshold
            weights = 1. / np.maximum(np.mean((np.column_stack(columns) - labels[:, None])**2, axis=0), 1e-6)
            frozen &= np.allclose(weights / weights.sum(), canonical[anchor]["weights"], atol=1e-10, rtol=1e-10)
        elif anchor == "Stacked logistic regression":
            stacker = canonical[anchor]
            recorded = np.asarray(stacker["frozen_training_probabilities"])
            reference = np.column_stack([benchmark_kernel(component, canonical, raw.shape[1], set(), None)(raw[ensemble], None)
                                         for component in stacker["components"]])
            labels = (prepared.target[ensemble] >= threshold).astype(np.uint8)
            frozen &= (stacker["fit_inputs"] == {"probability_matrix": numeric_input_identity(recorded),
                                               "binary_outcome": numeric_input_identity(labels)}
                       and np.allclose(recorded, reference, atol=1e-12, rtol=1e-12))
    else:
        prior = float(shrunk_rate(np.count_nonzero(prepared.target[train] >= threshold), len(train)))
        if key in BINS:
            position = BINS[key][1]
            training_keys = [keys(prepared.rounds[index].start)[position] for index in train]
            totals = Counter(training_keys)
            hits = Counter({value: 0 for value in totals})
            for value, actual in zip(training_keys, prepared.target[train], strict=True):
                hits[value] += bool(actual >= threshold)
            expected = {"counts": dict(totals), "hits": dict(hits), "prior": prior, "strength": 30}
            points = [shrunk_rate(hits[value], totals[value], prior=prior, strength=30) for value in (
                keys(prepared.rounds[index].start)[position] for index in prepared.holdout)]
        else:
            expected = {"probability": prior}
            points = [prior] * len(prepared.holdout)
        frozen &= states[name] == expected
    exact, difference = check_predictions(row, evidence, points)
    return exact, difference, frozen

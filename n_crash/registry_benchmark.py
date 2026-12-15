"""Typed access to the existing versioned benchmark compositions and negative control."""

from math import isclose

import numpy as np

from .benchmark_features import training_receipt
from .benchmark_replay import BOOSTERS, benchmark_kernel
from .feature_reference import standard_row
from .model_provenance import state_digest
from .research_data import FEATURES, fingerprint, split_indices
from .research_models import BASELINE, MINIMUM_ROUNDS, RANDOM_REFERENCE, benchmark, quality, shrunk_rate


CONTRACT = "registry-feature-contract-18"
FEATURE_VERSION = "benchmark-registered-features-1"
MODELS = {"probability:historical-frequency": BASELINE, "probability:independent-random-reference": RANDOM_REFERENCE,
          "probability:simple-average": "Simple average", "probability:weighted-average": "Weighted average",
          "probability:stacked-logistic-regression": "Stacked logistic regression", "probability:platt-calibration": "Platt calibration",
          "probability:isotonic-calibration": "Isotonic calibration", "probability:catboost": "CatBoost",
          "probability:lightgbm": "LightGBM", "probability:xgboost": "XGBoost"}


def required_groups(key):
    return () if MODELS[key] in (BASELINE, RANDOM_REFERENCE) else ("multipliers", "calendar")


def incompatibility(key, groups):
    if not set(required_groups(key)) <= set(groups) or not set(groups) <= {"multipliers", "calendar"}:
        return "Select the benchmark's registered prior multipliers and Istanbul calendar inputs. Clear Round metadata."
    return None


def fit_bundle(rounds, threshold, seed, selected, check):
    advanced = {MODELS[key] for key in selected if required_groups(key)}
    if advanced and len(rounds) < MINIMUM_ROUNDS:
        return {"status": "unavailable", "reason": f"The four-part benchmark requires at least {MINIMUM_ROUNDS} frozen rounds."}
    return benchmark(rounds, threshold, seed, optional=bool(advanced & BOOSTERS.keys()), cancel=check,
                     reference_trace=True) if advanced else None


def dependencies(states, name):
    subset = {name: states[name]}
    for child in states[name].get("components", ()):
        subset.update(dependencies(states, child))
    if source := states[name].get("source"):
        subset.update(dependencies(states, source))
    return subset


def reference_design(rounds, threshold, check):
    """Use the standalone leakage-reference feature encoder for each receipt cutoff."""
    by_receipt = sorted(rounds, key=lambda item: item.available)
    end = 0
    entropy = tuple(FEATURES).index("entropy_8")
    matrix = np.empty((len(rounds), len(FEATURES)), dtype=np.float32)
    for index, row in enumerate(rounds):
        if index % 256 == 0:
            check()
        while end < len(rounds) and by_receipt[end].available < row.start:
            end += 1
        earlier = [item for item in by_receipt[max(0, end - 32):end]
                   if item.session == row.session and row.start - item.available <= 60_000_000]
        values = standard_row(row.start, earlier, threshold)
        # The registered float32 encoder stores the negative of zero for single-class entropy.
        if values[entropy] == 0.:
            values[entropy] = -0.
        matrix[index] = values
    return matrix


def frequency(prepared, threshold, seed, random):
    partitions = split_indices(prepared.rounds)[0]
    train = partitions["train"]
    holdout = partitions["holdout"]
    threshold_events = int(np.count_nonzero(prepared.target[train] >= threshold))
    probability = float(shrunk_rate(threshold_events, len(train)))
    state = {"events": threshold_events, "eligible": len(train), "probability": probability}
    if random:
        rng = np.random.default_rng(np.random.SeedSequence([seed, 105]))
        values = (rng.random(sum(map(len, partitions.values()))) < probability).astype(float)[-len(holdout):]
        state.update(seed_sequence=[seed, 105], role="negative-control")
    else:
        values = np.full(len(holdout), probability)
    indexed = dict(zip(holdout, values, strict=True))
    return state, np.array([indexed[index] for index in prepared.holdout])


def inputs(key, prepared, threshold, matrix=None, states=None):
    groups = required_groups(key)
    values = np.empty((len(prepared.rounds), 0)) if matrix is None else matrix
    output = dict(prepared.identity(groups, values), feature_version=FEATURE_VERSION,
                  coordinates=list(FEATURES) if groups else ["training threshold outcomes"], threshold=threshold)
    if groups:
        direct = {name: value for name, value in states.items()
                  if "simpleimputer" in value or name == "Logistic regression"}
        output["training_features"] = training_receipt(prepared.rounds, values, prepared.train, threshold, direct)
    return output


def fit(key, row, prepared, threshold, seed, bundle, matrix):
    from .registry_features import CONTRACTS

    name = MODELS[key]
    row.update(feature_groups=list(required_groups(key)), feature_contract=CONTRACTS[key].payload(),
               model_objective="Retrospective threshold probability" if name != RANDOM_REFERENCE else "Seeded negative control")
    if not required_groups(key):
        parameters, points = frequency(prepared, threshold, seed, name == RANDOM_REFERENCE)
        settings = inputs(key, prepared, threshold)
        convergence = {"status": "fixed_seed_negative_control" if name == RANDOM_REFERENCE else "closed_form_frequency"}
    else:
        if bundle is None or bundle["status"] != "completed" or name not in bundle["fitted_models"]:
            reason = ((bundle or {}).get("model_failures", {}).get(name, {}).get("detail")
                      or (bundle or {}).get("reason") or "The exact benchmark backend or its fitted calibration source is unavailable.")
            return dict(row, reason=reason)
        states = dependencies(bundle["fitted_models"], name)
        parameters = {"model": name, "states": states}
        settings = inputs(key, prepared, threshold, matrix, states)
        indexed = dict(zip(bundle["holdout_replay"]["round_ids"], bundle["holdout_replay"]["probabilities"][name], strict=True))
        points = np.array([indexed[prepared.rounds[index].identifier] for index in prepared.holdout])
        convergence = {"status": "frozen_benchmark_state", "ensemble_sha256": bundle["fitted_inputs"]["ensemble_sha256"],
                       "calibration_sha256": bundle["fitted_inputs"]["calibration_sha256"]}
    return dict(row, status="Evaluated", reason="Frozen benchmark configuration evaluated on the locked holdout.",
                parameters=parameters, parameter_sha256=state_digest(parameters), training_inputs=settings,
                convergence=convergence, holdout={"point_estimates": points.tolist(), "protection_flags": [False] * len(points),
                "metrics": dict(quality(prepared.target[prepared.holdout] >= threshold, points), rounds=len(points))})


def verify(row, prepared, threshold, matrix):
    from .registry_sequences import check_predictions

    key = row["live_key"]
    name = MODELS[key]
    state = row["parameters"]
    if not required_groups(key):
        seed = state["seed_sequence"][0] if name == RANDOM_REFERENCE else 0
        expected, points = frequency(prepared, threshold, seed, name == RANDOM_REFERENCE)
        frozen = (expected == state and row["convergence"]["status"] == (
            "fixed_seed_negative_control" if name == RANDOM_REFERENCE else "closed_form_frequency"))
        evidence = inputs(key, prepared, threshold)
    else:
        from .registry_booster_reference import independently_verify

        states = state["states"]
        predict = benchmark_kernel(name, states, len(FEATURES), set(), None)
        points = predict(matrix[prepared.holdout], None)
        evidence = inputs(key, prepared, threshold, matrix, states)
        partitions = split_indices(prepared.rounds)[0]
        validation = partitions["validation"]
        boundary = prepared.rounds[validation[len(validation) // 2]].start
        chosen = [index for index in validation[:len(validation) // 2] if prepared.rounds[index].available < boundary]
        expected = {"status": "frozen_benchmark_state", "ensemble_sha256": fingerprint(prepared.rounds[index] for index in chosen),
                    "calibration_sha256": fingerprint(prepared.rounds[index] for index in partitions["calibration"])}
        frozen = state["model"] == name and row["convergence"] == expected
        frozen &= all(independently_verify(component, states[component], matrix[prepared.holdout])
                      for component in BOOSTERS if component in states)
        if name == "Weighted average":
            components = [benchmark_kernel(component, states, len(FEATURES), set(), None)(matrix[chosen], None)
                          for component in states[name]["components"]]
            labels = prepared.target[chosen] >= threshold
            weights = 1 / np.maximum(np.mean((np.column_stack(components) - labels[:, None])**2, axis=0), 1e-6)
            frozen &= np.allclose(weights / weights.sum(), states[name]["weights"], atol=1e-10, rtol=1e-10)
    exact, difference = check_predictions(row, evidence, points)
    return exact, difference, frozen


def matches_refit(saved, repeated):
    """Compare benchmark refits numerically while retaining the exact saved archive and its hashes."""
    if isinstance(saved, dict) and isinstance(repeated, dict):
        if saved.keys() != repeated.keys():
            return False
        ignored = {"parameter_sha256", "state_sha256"}
        if "format" in saved and "format" in repeated:
            ignored.update(("state", "state_base64"))
        for key, value in saved.items():
            if key == "direct_fits":
                if value.keys() != repeated[key].keys():
                    return False
            elif key == "probability_matrix" and isinstance(value, dict):
                if {k: v for k, v in value.items() if k != "values_sha256"} != {
                        k: v for k, v in repeated[key].items() if k != "values_sha256"}:
                    return False
            elif key not in ignored and not matches_refit(value, repeated[key]):
                return False
        return True
    if isinstance(saved, (tuple, list)) and isinstance(repeated, (tuple, list)):
        return len(saved) == len(repeated) and all(matches_refit(a, b) for a, b in zip(saved, repeated, strict=True))
    if isinstance(saved, float) and isinstance(repeated, float):
        return isclose(saved, repeated, abs_tol=1e-12, rel_tol=1e-12)
    return saved == repeated

"""Historical announcement models using verified clocks frozen in the dataset."""

from math import fsum

import numpy as np

from .feed_rounds import STAGE_WINDOW_US
from .formula_library import TINY
from .model_provenance import numeric_input_identity, state_digest
from .registry_sequences import check_predictions, evaluated
from .round_context import (CALENDAR, CONTEXT_FEATURES, METHODS as DEFINITIONS, MIN_CONTEXT_ROUNDS,
                            ROUND_ID, announcement_features, context_boosting_points, fit_context_method)


CONTRACT = "registry-feature-contract-19"
FEATURES = "frozen-announcement-context-1"
MODELS = {f"model:{entry[0]}": entry for entry in DEFINITIONS}


def required_groups(key):
    columns = MODELS[key][1]
    if columns == CALENDAR:
        return ("calendar",)
    if columns == ROUND_ID:
        return ("round",)
    return ("calendar", "round")


def incompatibility(key, groups):
    return (None if set(required_groups(key)) <= set(groups) else
            "Select the registered Istanbul calendar or round metadata inputs. The dataset must contain verified pre-start announcements.")


def design(prepared, clocks, check):
    matrix = np.full((len(prepared.rounds), len(CONTEXT_FEATURES)), np.nan)
    accepted = {}
    for index, row in enumerate(prepared.rounds):
        if index % 256 == 0:
            check()
        evidence = clocks.get(str(index))
        if evidence is None or not 0 < row.start - evidence[0] <= STAGE_WINDOW_US:
            continue
        values = announcement_features(row.identifier, evidence[0])
        if values is not None:
            matrix[index] = values
            accepted[str(index)] = evidence
    return matrix, state_digest(accepted)


def scope(key, prepared, matrix, receipt_sha256):
    columns = MODELS[key][1]
    coordinates = list(CONTEXT_FEATURES[columns])
    raw = matrix[:, columns]
    mask = np.isfinite(raw).all(axis=1)
    train, score = (np.asarray(positions) for positions in (prepared.train, prepared.holdout))
    train, score = train[mask[train]], score[mask[score]]
    inputs = dict(prepared.identity(required_groups(key), raw), feature_version=FEATURES, coordinates=coordinates,
                  announcement_receipts_sha256=receipt_sha256, maximum_lead_us=STAGE_WINDOW_US,
                  fitted_training=numeric_input_identity(raw[train]), scoring_design=numeric_input_identity(raw[score]),
                  training_response=numeric_input_identity(prepared.target[train]))
    return train, score, inputs


def align(indices, points, holdout):
    indexed = dict(zip(indices, points, strict=True))
    return [indexed.get(index) for index in holdout]


def fit(key, row, prepared, matrix, receipt_sha256):
    from .formula_lab import point_outputs
    from .registry_features import CONTRACTS

    row.update(feature_groups=list(required_groups(key)), feature_contract=CONTRACTS[key].payload(),
               model_objective="Conditional median using the verified announcement clock or identifier")
    train, score, inputs = scope(key, prepared, matrix, receipt_sha256)
    if len(train) < MIN_CONTEXT_ROUNDS or len(score) < 2:
        return dict(row, reason=f"Requires at least {MIN_CONTEXT_ROUNDS} training rounds and two holdout rounds with verified pre-start announcements.")
    fitted = fit_context_method(MODELS[key], matrix[train], prepared.target[train])
    try:
        _, points, _ = point_outputs(fitted, matrix, np.empty((len(matrix), 0)), score, np.zeros(matrix.shape[1]))
    except ValueError as error:
        return dict(row, status="Invalid", reason=str(error), convergence=fitted.convergence)
    return evaluated(row, fitted.parameters, fitted.convergence, inputs, align(score, points.tolist(), prepared.holdout),
                     {"rounds": len(score), "mae": float(np.mean(abs(prepared.target[score] - points)))}, fitted.expression)


def verify(row, prepared, matrix, receipt_sha256):
    from .optimizer_evidence import verify_linear_formula

    key = row["live_key"]
    _, columns, kind = MODELS[key]
    train, score, inputs = scope(key, prepared, matrix, receipt_sha256)
    state = row["parameters"]
    evidence = row["convergence"]["optimization"]
    frozen = True
    if kind == "median regression":
        values = matrix[train, columns]
        scale = np.std(values, axis=0)
        scale[scale < TINY] = 1.
        normalized = (values - np.median(values, axis=0)) / scale
        expected = {"design": numeric_input_identity(normalized), "response": numeric_input_identity(prepared.target[train])}
        try:
            verify_linear_formula(evidence, "quantile", row["convergence"], state, len(train))
            frozen = evidence["settings"]["transformed_fit_inputs"] == expected and state["variables"] == inputs["coordinates"]
        except (ValueError, KeyError):
            frozen = False
        points = [state["intercept"] + fsum(a * b for a, b in zip(cell, state["coefficients"], strict=True))
                  for cell in matrix[score, columns]]
    else:
        frozen = evidence["settings"]["training_rows"] == len(train) and list(state["features"]) == inputs["coordinates"]
        points = context_boosting_points(matrix[score, columns], state, evidence)
    expected = align(score, np.maximum(1., points).tolist(), prepared.holdout)
    exact, difference = check_predictions(row, inputs, expected)
    return exact, difference, frozen

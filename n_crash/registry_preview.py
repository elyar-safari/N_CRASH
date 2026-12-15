"""Typed retrospective replay of the independently versioned desktop previews."""

import numpy as np

from .formula_catalog import QUICK_KEYS, replay_quick_formulas
from .formula_forecast import CLOCK_DAYS, CLOCK_MIN_DATES, CLOCK_WINDOWS, HISTORY, MINIMUM, RECENT
from .formula_reference import preview_reference_rows
from .registry_sequences import check_predictions, evaluated


CONTRACT = "registry-feature-contract-17"
FEATURES = "desktop-preview-history-1"


def required_groups(key):
    return ("multipliers", "calendar") if key in ("clock", "istanbul") else ("multipliers",)


def settings(key):
    state = {"min_history": MINIMUM, "clock_zone": "Europe/Istanbul"}
    if key == "clock":
        return dict(state, earlier_dates=CLOCK_DAYS, minimum_dates=CLOCK_MIN_DATES, radii_seconds=list(CLOCK_WINDOWS))
    return dict(state, preceding_starts=HISTORY, recent_outcomes=RECENT if key in ("rolling", "geometric", "weighted") else None)


def incompatibility(key, groups):
    if not set(required_groups(key)) <= set(groups) or not set(groups) <= {"multipliers", "calendar"}:
        return "Select the preview's registered prior multiplier and clock inputs. Clear Round metadata."
    return None


def input_receipt(key, prepared):
    return dict(prepared.identity(required_groups(key), np.empty((len(prepared.rounds), 0))), feature_version=FEATURES,
                preprocessing=settings(key), fits_training_response=False,
                cutoff_rule="Source outcome receipt is strictly earlier than scored round start.")


def fit(key, row, prepared, output):
    from .registry_features import CONTRACTS

    row.update(feature_groups=list(required_groups(key)), feature_contract=CONTRACTS[key].payload(),
               model_objective="Fixed historical desktop preview")
    column = output[:, QUICK_KEYS.index(key)]
    mask = np.isfinite(column)
    if np.count_nonzero(mask) < 2:
        return dict(row, reason="Fewer than two matched holdout rows have the preview's registered history.")
    target = prepared.target[prepared.holdout]
    points = [float(value) if supported else None for value, supported in zip(column, mask, strict=True)]
    metrics = {"rounds": int(mask.sum()), "mae": float(np.mean(np.abs(target[mask] - column[mask])))}
    result = evaluated(row, settings(key), {"status": "fixed_configuration_no_fit", "iterations": None},
                       input_receipt(key, prepared), points, metrics, row["expression"])
    return dict(result, reason="Fixed preview rules evaluated against the frozen historical holdout.")


def verify(row, prepared, reference):
    key = row["live_key"]
    inputs = input_receipt(key, prepared)
    expected = reference[:, QUICK_KEYS.index(key)]
    exact, difference = check_predictions(row, inputs, expected)
    frozen = (row["parameters"] == settings(key)
              and row["convergence"] == {"status": "fixed_configuration_no_fit", "iterations": None})
    return exact, difference, frozen

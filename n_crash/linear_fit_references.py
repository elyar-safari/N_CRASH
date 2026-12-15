"""Fit diagnostics reconstructed from frozen Registry training data."""

from math import fsum, isfinite
from sys import float_info

import numpy as np

from .model_provenance import numeric_input_identity
from .numerical_references import check
from .optimizer_evidence import verify_linear_formula


METHOD = "formula-registry"
COEFFICIENT_TOLERANCE = 5e-9
HUBER_MIN_SCALE = 10 * float_info.epsilon


def huber_objective(design, target, coefficients, intercept, scale, epsilon, alpha):
    """Scalar concomitant-scale Huber objective and first derivatives."""
    width = len(coefficients)
    errors = [response - intercept - fsum(value * weight for value, weight in zip(row, coefficients, strict=True))
              for row, response in zip(design, target, strict=True)]
    cutoff = epsilon * scale
    scores = [max(-epsilon, min(epsilon, error / scale)) for error in errors]
    # This uses radius in response units. The derivative is continuous at the cutoff.
    loss = fsum(error * error / scale if abs(error) <= cutoff else epsilon * (2 * abs(error) - cutoff)
                for error in errors)
    objective = len(errors) * scale + loss + alpha * fsum(weight * weight for weight in coefficients)
    slope = [2 * (alpha * coefficients[index] - fsum(row[index] * score
                                                       for row, score in zip(design, scores, strict=True)))
             for index in range(width)]
    return float(objective), [*map(float, slope), -2 * fsum(scores), len(errors) - fsum(score * score for score in scores)]


def reference_settings(kind, row, normalized, target):
    diagnostics, state = row["convergence"], row["parameters"]
    evidence = diagnostics["optimization"]
    verify_linear_formula(evidence, kind, diagnostics, state, len(target))
    settings = evidence["settings"]
    transformed = {"design": numeric_input_identity(normalized), "response": numeric_input_identity(target)}
    expected = {"alpha": 1., "fit_intercept": True} if kind == "polynomial" else {
        "alpha": .0001, "epsilon": 1.35, "fit_intercept": True, "warm_start": False, "max_iter": 300, "tol": 1e-5,
    }
    return bool(settings["transformed_fit_inputs"] == transformed
                and all(settings["effective"].get(key) == value for key, value in expected.items()))


def ridge_references(design, target, coefficients, intercept):
    """Solve the augmented least-squares problem independently of Ridge's normal equations."""
    x_mean = design.mean(axis=0)
    y_mean = float(target.mean())
    centered = design - x_mean
    y_centered = target - y_mean
    width = design.shape[1]
    solution, _, rank, spectrum = np.linalg.lstsq(np.vstack((centered, np.eye(width))),
                                                  np.r_[y_centered, np.zeros(width)], rcond=None)
    expected_intercept = y_mean - float(x_mean @ solution)
    residual = design @ coefficients + intercept - target
    gradient = np.r_[design.T @ residual + coefficients, residual.sum()]
    reference_residual = design @ solution + expected_intercept - target
    actual_objective = float(residual @ residual + coefficients @ coefficients)
    expected_objective = float(reference_residual @ reference_residual + solution @ solution)
    if spectrum[-1] <= 0. or not all(isfinite(value) for value in (actual_objective, expected_objective)):
        return [check(METHOD, "Polynomial Ridge objective and augmented condition are finite", 0, 1)]
    finite_condition = float(spectrum[0] / spectrum[-1])
    scale = max(1., float(np.max(np.abs(target))))
    norm = float(np.max(np.abs(gradient)) / (len(target) * scale))
    maximum_error = float(np.max(np.abs(coefficients - solution) / np.maximum(1., np.abs(solution))))
    return [
        dict(check(METHOD, "Polynomial Ridge minimum of the penalized residual objective", actual_objective,
                   expected_objective, absolute=1e-10, relative=1e-10), augmented_design_condition=finite_condition),
        check(METHOD, "Polynomial Ridge effective rank of the augmented design", int(rank), width),
        check(METHOD, "Polynomial Ridge independently fitted standardized coefficients",
              maximum_error, 0., absolute=COEFFICIENT_TOLERANCE),
        check(METHOD, "Polynomial Ridge independently fitted standardized intercept",
              intercept, expected_intercept, absolute=COEFFICIENT_TOLERANCE, relative=COEFFICIENT_TOLERANCE),
        check(METHOD, "Polynomial Ridge scaled first-order residual", norm, 0., absolute=COEFFICIENT_TOLERANCE),
    ]


def huber_references(design, target, coefficients, intercept, state, effective, stopping):
    scale = state["scale"]
    if type(scale) not in (int, float) or not isfinite(scale) or scale < HUBER_MIN_SCALE:
        return [check(METHOD, "Huber fitted scale satisfies the solver lower bound", 0, 1)]
    epsilon, alpha = effective["epsilon"], effective["alpha"]
    objective, gradient = huber_objective(design, target, coefficients, intercept, scale, epsilon, alpha)
    initial, _ = huber_objective(design, target, np.zeros_like(coefficients), 0., 1., epsilon, alpha)
    projected = [*gradient[:-1], min(0., gradient[-1]) if scale == HUBER_MIN_SCALE else gradient[-1]]
    maximum = max(map(abs, projected))
    if not all(isfinite(value) for value in (objective, initial, *projected)):
        return [check(METHOD, "Huber objective and gradient are finite", 0, 1)]
    return [
        check(METHOD, "Huber fitted scale satisfies the solver lower bound", 1, 1),
        dict(check(METHOD, "Huber independently reconstructed objective does not exceed its starting value",
                   max(0., objective - initial) / max(1., initial), 0., absolute=5e-10),
             starting_objective=initial, fitted_objective=objective, projected_gradient_maximum=maximum,
             projected_gradient_per_observation=maximum / len(target), optimizer_status=stopping["status"],
             scope="Reports the actual first-order residual at the saved fit. The backend can stop by relative objective change."),
    ]


def fit_references(kind, design, target, row):
    """Verify the archived fit receipt against the exact normalized training coordinates."""
    from .formula_library import TINY

    center = np.median(design, axis=0)
    scale = np.std(design, axis=0)
    scale[scale < TINY] = 1.
    normalized = (design - center) / scale
    try:
        valid = reference_settings(kind, row, normalized, target)
        rows = [check(METHOD, f"{row['method']} frozen optimizer settings and transformed fit inputs", int(valid), 1)]
        if not valid:
            return rows
        state = row["parameters"]
        raw_coefficients = np.asarray(state["coefficients"], dtype=float)
        coefficients = raw_coefficients * scale
        intercept = float(state["intercept"] + raw_coefficients @ center)
        if kind == "polynomial":
            rows.extend(ridge_references(normalized, target, coefficients, intercept))
        else:
            optimization = row["convergence"]["optimization"]
            rows.extend(huber_references(normalized, target, coefficients, intercept, state,
                                         optimization["settings"]["effective"], optimization["stopping"]))
        return rows
    except (ArithmeticError, KeyError, TypeError, ValueError, np.linalg.LinAlgError):
        return [check(METHOD, f"{row['method']} optimizer evidence is reconstructable", 0, 1)]

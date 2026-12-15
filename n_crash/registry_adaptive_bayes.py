"""Frozen posterior and holdout predictive evidence for Adaptive Bayesian date regression."""

from math import isclose
from statistics import NormalDist

import numpy as np
from scipy.special import ndtri

from .adaptive_time import TIME_LIBRARY
from .bayesian_predictive import (LEVELS, PRIOR_FACTORS, calibration_summary, holdout_receipt, restore_posterior,
                                  same_calibration, verify_holdout)
from .model_provenance import numeric_input_identity


METHOD = next(method for method in TIME_LIBRARY if method.kind == "adaptive-bayes")
KEY = f"model:{METHOD.name}"
CONTRACT_VERSION = "registry-feature-contract-6"
OBJECTIVE = "Bayesian Ridge evidence maximization on raw multipliers"


def archive_holdout(row, values, actual, raw):
    diagnostics = row["convergence"]
    state = diagnostics["posterior"]
    posterior = restore_posterior(state, row["parameters"], METHOD.features, diagnostics)
    evidence = holdout_receipt(posterior, state["sha256"], values, actual, np.arange(len(raw)), raw)
    deviation = np.asarray(evidence["predictive_sd"])
    intervals = []
    for level in LEVELS:
        span = ndtri((1 + level) / 2) * deviation
        intervals.append({"nominal": level, "lower": (raw - span).tolist(), "upper": (raw + span).tolist()})
    evidence["predictive_intervals"] = intervals
    row["holdout"].update(raw_outputs=raw.tolist(), posterior_predictive=evidence)


def verify(row, training, targets, scoring, actual):
    from .formula_library import TINY
    from .optimizer_evidence import verify_linear_formula

    parameters, diagnostics = row["parameters"], row["convergence"]
    optimization = diagnostics["optimization"]
    verify_linear_formula(optimization, METHOD.kind, diagnostics, parameters, len(training))
    state = diagnostics["posterior"]
    posterior = restore_posterior(state, parameters, METHOD.features, diagnostics)
    center, scale = np.median(training, axis=0), np.std(training, axis=0)
    scale[scale < TINY] = 1.
    normalized = (training - center) / scale
    offset = normalized.mean(axis=0)
    y_mean = targets.mean()
    centered = normalized - offset
    query = (scoring - center) / scale
    rho, tau = posterior.noise_precision, posterior.coefficient_precision
    likelihood_precision = rho * (centered.T @ centered)
    right = rho * (centered.T @ (targets - y_mean))
    eye = np.eye(len(center))

    def conditional(factor):
        precision = likelihood_precision + factor * tau * eye
        covariance = np.linalg.solve(precision, eye)
        coefficients = np.linalg.solve(precision, right)
        mean = y_mean + (query - offset) @ coefficients
        deviation = np.sqrt(np.sum((query @ covariance) * query, axis=1) + 1 / rho)
        return covariance, coefficients, mean, deviation

    covariance, coefficients, mean, deviation = conditional(1.)
    input_identity = {"design": numeric_input_identity(normalized), "response": numeric_input_identity(targets)}
    posterior_matches = (optimization["settings"].get("transformed_fit_inputs") == input_identity
                         and np.array_equal(center, posterior.center) and np.array_equal(scale, posterior.scale)
                         and close(offset, posterior.training_mean) and close(posterior.covariance, covariance)
                         and close(posterior.coefficients, coefficients / scale)
                         and isclose(posterior.intercept, y_mean - (offset + center / scale) @ coefficients,
                                     rel_tol=1e-9, abs_tol=1e-10))

    holdout = row["holdout"]
    evidence = holdout["posterior_predictive"]
    observations = [{"actual": value} for value in actual]
    stored_calibration = verify_holdout(evidence, state["sha256"], holdout, observations)
    intervals = evidence["predictive_intervals"]
    normal = NormalDist()
    correct_bounds = len(intervals) == len(LEVELS)
    for interval, level in zip(intervals, LEVELS):
        span = normal.inv_cdf((1 + level) / 2) * deviation
        correct_bounds &= (interval["nominal"] == level and close(interval["lower"], mean - span)
                           and close(interval["upper"], mean + span))
    uncertainty_matches = (stored_calibration and close(holdout["raw_outputs"], mean)
                           and close(evidence["predictive_sd"], deviation) and correct_bounds
                           and same_calibration(evidence["calibration"], calibration_summary(actual, mean, deviation)))

    sensitivity_matches = True
    for alternative, factor in zip(evidence["conditional_prior_sensitivity"], PRIOR_FACTORS, strict=True):
        _, _, location, spread = conditional(factor)
        sensitivity_matches &= (alternative["coefficient_precision_factor"] == factor
                                and isclose(alternative["mean_absolute_location_change"], float(np.mean(abs(location - mean))),
                                            rel_tol=1e-9, abs_tol=1e-10)
                                and same_calibration(alternative["calibration"], calibration_summary(actual, location, spread)))
    return bool(posterior_matches), bool(uncertainty_matches), bool(sensitivity_matches)


def close(actual, expected):
    return np.shape(actual) == np.shape(expected) and np.allclose(actual, expected, atol=1e-10, rtol=1e-9)

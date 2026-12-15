"""Archive and reconstruct the conditional Gaussian predictive distribution of Bayesian Ridge."""

from dataclasses import dataclass
from math import isclose

import numpy as np
from scipy.special import ndtr, ndtri

from .model_provenance import state_digest


BAYESIAN_KINDS = frozenset(("bayes", "adaptive-bayes"))
VERSION = "bayesian-ridge-predictive-1"
LEVELS = (.50, .80, .90, .95)
PRIOR_FACTORS = (.5, 2.)


def fitted_posterior(model, center, scale, parameters):
    state = {"version": VERSION, "variables": list(parameters["variables"]), "median_center": center.tolist(),
             "population_scale": scale.tolist(), "standardized_training_mean": model.X_offset_.tolist(),
             "coefficient_covariance": model.sigma_.tolist(), "noise_precision": float(model.alpha_),
             "coefficient_precision": float(model.lambda_), "parameters_sha256": state_digest(parameters)}
    return {**state, "sha256": state_digest(state)}


@dataclass(frozen=True)
class Posterior:
    positions: tuple
    center: np.ndarray
    scale: np.ndarray
    training_mean: np.ndarray
    covariance: np.ndarray
    coefficients: np.ndarray
    intercept: float
    noise_precision: float
    coefficient_precision: float

    def predict(self, matrix, *, prior_factor=1.):
        values = matrix[:, self.positions]
        standardized = (values - self.center) / self.scale
        mean = self.intercept + values @ self.coefficients
        covariance = self.covariance
        if prior_factor != 1.:
            delta = (prior_factor - 1.) * self.coefficient_precision
            adjustment = np.eye(len(self.positions)) + delta * covariance
            covariance = np.linalg.solve(adjustment, covariance)
            coefficients = self.coefficients * self.scale
            difference = np.linalg.solve(adjustment, coefficients) - coefficients
            mean += (standardized - self.training_mean) @ difference
        variance = np.einsum("ij,jk,ik->i", standardized, covariance, standardized) + 1 / self.noise_precision
        if not np.isfinite(mean).all() or not np.isfinite(variance).all() or np.any(variance <= 0):
            raise ValueError("The Bayesian predictive distribution requires finite means and positive variances.")
        return mean, np.sqrt(variance)


def restore_posterior(evidence, parameters, columns, diagnostics):
    """Check the posterior receipt against the existing point and optimizer states."""
    error = "The Bayesian predictive receipt conflicts with the archived fit."
    try:
        state = {key: value for key, value in evidence.items() if key != "sha256"}
        variables = list(parameters["variables"])
        positions = tuple(columns.index(name) for name in variables)
        width = len(positions)
        rho, tau = (state[key] for key in ("noise_precision", "coefficient_precision"))
        if (state["version"] != VERSION or state_digest(state) != evidence["sha256"]
                or state["variables"] != variables or state["parameters_sha256"] != state_digest(parameters)
                or parameters["response"] != "raw" or not width or len(set(positions)) != width
                or any(type(value) not in (int, float) or not np.isfinite(value) or value <= 0
                       for value in (rho, tau))
                or rho != diagnostics["noise_precision"] or tau != diagnostics["coefficient_precision"]):
            raise ValueError(error)
        arrays = [np.array(state[key], dtype=float) for key in
                  ("median_center", "population_scale", "standardized_training_mean", "coefficient_covariance")]
        center, scale, offset, covariance = arrays
        coefficients = np.array(parameters["coefficients"], dtype=float)
        intercept = float(parameters["intercept"])
        if (any(not np.isfinite(value).all() for value in (*arrays, coefficients)) or not np.isfinite(intercept)
                or any(array.shape != (width,) for array in (center, scale, offset, coefficients))
                or np.any(scale <= 0) or covariance.shape != (width, width)
                or not np.allclose(covariance, covariance.T, rtol=1e-10, atol=1e-13)):
            raise ValueError(error)
        eigenvalues = np.linalg.eigvalsh(covariance)
        if eigenvalues[-1] <= 0 or eigenvalues[0] < -eigenvalues[-1] * 1e-10 or eigenvalues[-1] * tau > 1 + 1e-8:
            raise ValueError(error)
    except (AttributeError, KeyError, TypeError, OverflowError, np.linalg.LinAlgError) as failure:
        raise ValueError(error) from failure
    for array in (*arrays, coefficients):
        array.setflags(write=False)
    return Posterior(positions, center, scale, offset, covariance, coefficients, intercept, rho, tau)


def calibration_summary(actual, mean, deviation):
    actual, mean, deviation = (np.asarray(value, dtype=float) for value in (actual, mean, deviation))
    if (actual.ndim != 1 or not actual.size or not (actual.shape == mean.shape == deviation.shape)
            or any(not np.isfinite(value).all() for value in (actual, mean, deviation)) or np.any(deviation <= 0)):
        raise ValueError("The Bayesian holdout evidence needs aligned, finite predictions and outcomes.")
    residuals = (actual - mean) / deviation
    pit = np.histogram(ndtr(residuals), bins=np.linspace(0, 1, 11))[0]
    return {"observations": len(actual), "pit_counts": pit.tolist(),
            "mean_negative_log_likelihood": float(np.mean(.5 * (np.log(2 * np.pi) + residuals**2) + np.log(deviation))),
            "intervals": [{"nominal": level, "observed_coverage": float(np.mean(np.abs(residuals) <= limit)),
                           "mean_width": float(2 * limit * np.mean(deviation))}
                          for level, limit in zip(LEVELS, ndtri((1 + np.array(LEVELS)) / 2), strict=True)]}


def holdout_receipt(posterior, state_sha256, matrix, actual, offsets, raw):
    _, deviation = posterior.predict(matrix)
    sensitivity = []
    for factor in PRIOR_FACTORS:
        alternative, spread = posterior.predict(matrix, prior_factor=factor)
        sensitivity.append({"coefficient_precision_factor": factor,
                            "mean_absolute_location_change": float(np.mean(np.abs(alternative - raw))),
                            "calibration": calibration_summary(actual, alternative, spread)})
    return {"version": VERSION, "posterior_sha256": state_sha256, "holdout_offsets": offsets.tolist(),
            "predictive_sd": deviation.tolist(), "calibration": calibration_summary(actual, raw, deviation),
            "conditional_prior_sensitivity": sensitivity,
            "scope": "Raw Gaussian response on the frozen holdout. Prior sensitivity changes the fitted coefficient "
                     "precision with noise precision held fixed. Coverage is descriptive for this cohort."}


def verify_holdout(evidence, state_sha256, holdout, observations):
    error = "The Bayesian predictive receipt conflicts with the archived holdout."
    raw = holdout["raw_outputs"]
    offsets = [index for index, value in enumerate(raw) if value is not None]
    deviation = np.asarray(evidence["predictive_sd"], dtype=float)
    if (evidence["version"] != VERSION or evidence["posterior_sha256"] != state_sha256
            or evidence["holdout_offsets"] != offsets or not offsets or deviation.shape != (len(offsets),)
            or not np.isfinite(deviation).all() or np.any(deviation <= 0)):
        raise ValueError(error)
    variants = evidence["conditional_prior_sensitivity"]
    if [variant["coefficient_precision_factor"] for variant in variants] != list(PRIOR_FACTORS):
        raise ValueError(error)
    recorded = evidence["calibration"]
    for summary in (recorded, *(variant["calibration"] for variant in variants)):
        counts = summary["pit_counts"]
        intervals = summary["intervals"]
        coverage = [interval["observed_coverage"] for interval in intervals]
        if (summary["observations"] != len(offsets) or len(counts) != 10
                or any(type(count) is not int or count < 0 for count in counts) or sum(counts) != len(offsets)
                or not np.isfinite(summary["mean_negative_log_likelihood"])
                or [row["nominal"] for row in intervals] != list(LEVELS)
                or coverage != sorted(coverage) or not all(0 <= point <= 1 for point in coverage)
                or any(not np.isfinite(row["mean_width"]) or row["mean_width"] <= 0 for row in intervals)):
            raise ValueError(error)
    if any(not np.isfinite(variant["mean_absolute_location_change"]) or variant["mean_absolute_location_change"] < 0
           for variant in variants):
        raise ValueError(error)
    if observations is None:
        return False
    if len(observations) != len(raw):
        raise ValueError(error)
    expected = calibration_summary([observations[index]["actual"] for index in offsets],
                                   [raw[index] for index in offsets], deviation)
    if not same_calibration(recorded, expected):
        raise ValueError(error)
    return True


def same_calibration(recorded, expected):
    return (recorded["observations"] == expected["observations"] and recorded["pit_counts"] == expected["pit_counts"]
            and isclose(recorded["mean_negative_log_likelihood"], expected["mean_negative_log_likelihood"],
                        rel_tol=1e-12, abs_tol=1e-12)
            and len(recorded["intervals"]) == len(expected["intervals"])
            and all(actual["nominal"] == reference["nominal"]
                    and actual["observed_coverage"] == reference["observed_coverage"]
                    and isclose(actual["mean_width"], reference["mean_width"], rel_tol=1e-12, abs_tol=1e-12)
                    for actual, reference in zip(recorded["intervals"], expected["intervals"], strict=True)))

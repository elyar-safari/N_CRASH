"""Conditional dependence, Bayesian comparisons, and conformal research."""

import math

import numpy as np
from scipy import stats

from .research_statistics import adjusted_pvalues


CONFORMAL_LOG_TOLERANCE = 1e-12


def conditional_information(feature, outcome, strata):
    """Conditional mutual information in bits for binary x and y."""
    counts = np.bincount(strata * 4 + feature * 2 + outcome, minlength=4 * (int(strata.max()) + 1))
    joint = counts.reshape(-1, 2, 2).astype(float)
    expected = joint.sum(axis=1, keepdims=True) * joint.sum(axis=2, keepdims=True)
    total = joint.sum(axis=(1, 2), keepdims=True)
    present = joint > 0
    return float(np.sum(joint[present] * np.log2((joint * total)[present] / expected[present])) / len(outcome))


def _conditional_test(matrix, labels, threshold, seed, draws):
    valid = np.isfinite(matrix[:, :2]).all(axis=1)
    if valid.sum() < 40:
        return {"rounds": int(valid.sum()), "bits": None, "effect": None, "p": None}
    x = (matrix[valid, 0] >= math.log(threshold)).astype(int)
    y = labels[valid].astype(int)
    controls = (matrix[valid, 1] >= math.log(threshold)).astype(int) * 2 + (matrix[valid, 11] >= 0)
    score = conditional_information(x, y, controls)
    rng = np.random.default_rng(seed)
    # Restrict shuffles to the same context and contiguous time block.
    blocks = np.arange(len(y)) // 128
    groups = [np.flatnonzero((blocks == block) & (controls == group))
              for block in np.unique(blocks) for group in np.unique(controls)]
    high = y[x == 1]
    low = y[x == 0]
    effect = float(high.mean() - low.mean()) if high.size and low.size else None
    exceed = 0
    permuted = y.copy()
    for _ in range(draws):
        for indices in groups:
            permuted[indices] = rng.permutation(y[indices])
        exceed += conditional_information(x, permuted, controls) >= score - 1e-13
    return {"rounds": len(y), "bits": score, "effect": effect, "p": (1 + exceed) / (draws + 1)}


def signal_report(matrix, labels, threshold, seed, draws=199):
    rng = np.random.default_rng(seed)
    tests = {"observed": _conditional_test(matrix, labels, threshold, seed, draws)}
    for index, rows in enumerate(np.array_split(np.arange(len(labels)), 3), 1):
        tests[f"chronological_block_{index}"] = _conditional_test(matrix[rows], labels[rows], threshold, seed + index, draws)
    tests["negative_control"] = _conditional_test(
        matrix, rng.random(len(labels)) < labels.mean(), threshold, seed + 4, draws,
    )
    for name, corrected in adjusted_pvalues({name: test["p"] for name, test in tests.items()}, fdr=True).items():
        tests[name]["fdr_p"] = corrected
    return {"tests": tests, "conditional_on": "Lag two threshold and sign of the calendar sine",
            "permutation": "Label shuffle within condition and blocks of 128 eligible rows",
            "effect": "Unadjusted hit-rate difference after high versus low lag one",
            "permutations": draws}


def bayesian_gain(differences):
    """Point-null comparison with an approximate block-normal likelihood."""
    width = max(2, round(len(differences) ** (1 / 3)))
    whole = len(differences) // width
    if whole < 4:
        return {"block_length": width, "priors": [], "reason": "Too few complete blocks."}
    effects = differences[:whole * width].reshape(whole, width).mean(axis=1)
    estimate = float(effects.mean())
    error = float(effects.std(ddof=1) / math.sqrt(whole))
    if error < 1e-12:
        return {"block_length": width, "blocks": whole, "priors": [], "reason": "No measurable block variance."}
    sensitivity = []
    for prior in (.002, .01, .05):
        variance = error ** 2
        prior_variance = prior ** 2
        fraction = prior_variance / (prior_variance + variance)
        center = fraction * estimate
        sigma = math.sqrt(fraction * variance)
        log_bf = .5 * (math.log(variance / (prior_variance + variance)) + fraction * (estimate / error) ** 2)
        sensitivity.append({"prior_sd": prior, "mean": center, "credible_interval_95": [
            center - 1.959964 * sigma, center + 1.959964 * sigma,
        ], "probability_positive_given_alternative": float(stats.norm.cdf(center / sigma)),
            "log_bayes_factor_alternative_vs_null": log_bf})
    return {"observed_gain": estimate, "block_length": width, "blocks": whole, "standard_error": error,
            "priors": sensitivity}


def conformal_radius(cal_residuals, alpha):
    size = len(cal_residuals)
    rank = math.ceil((size + 1) * (1 - alpha))
    return float(np.partition(cal_residuals, rank - 1)[rank - 1]) if size and rank <= size else None


def conformal_bounds(predicted_log, radius):
    return np.maximum(0, predicted_log - radius), predicted_log + radius


def conformal_metrics(cal_residuals, predicted_log, actual_log, alpha):
    radius = conformal_radius(cal_residuals, alpha)
    if radius is None:
        return {"rounds": len(actual_log), "coverage": None, "reason": "Too few calibration rows for target coverage."}
    lower, upper = conformal_bounds(predicted_log, radius)
    received = (actual_log >= lower - CONFORMAL_LOG_TOLERANCE) & (actual_log <= upper + CONFORMAL_LOG_TOLERANCE)
    count = int(received.sum())
    total = len(actual_log)
    interval = stats.binomtest(count, total).proportion_ci(method="wilson") if total else None
    coverage = count / total if total else None
    # Report width in multiplier units when representable.
    with np.errstate(over="ignore", invalid="ignore"):
        width = float(np.mean(np.exp(upper) - np.exp(lower))) if total else None
    return {"rounds": total, "target": 1 - alpha, "coverage": coverage,
            "coverage_error": coverage - (1 - alpha) if coverage is not None else None,
            "coverage_wilson": [float(interval.low), float(interval.high)] if interval else None,
            "mean_width_multiplier": width if width is not None and math.isfinite(width) else None,
            "residual_quantile_log": radius}


def conformal_report(log_values, training, calibration, holdout, seed, *, fit=None):
    rng = np.random.default_rng(seed)
    center = float(np.median(log_values[training]))
    residuals = np.abs(log_values[calibration] - center)
    controls = rng.exponential(scale=1, size=len(log_values))
    control_center = float(np.median(controls[training]))
    control_residuals = np.abs(controls[calibration] - control_center)
    blocks = np.array_split(holdout, 2)
    sections = [
        ("holdout", log_values[holdout], center, residuals),
        ("early_holdout", log_values[blocks[0]], center, residuals),
        ("late_holdout", log_values[blocks[1]], center, residuals),
        ("independent_control", controls[holdout], control_center, control_residuals),
        ("shifted_control", controls[holdout] + 1.5, control_center, control_residuals),
    ]
    report = {name: {str(int((1 - alpha) * 100)): conformal_metrics(
        scores, np.full(len(values), point), values, alpha,
    ) for alpha in (.1, .2)} for name, values, point, scores in sections}
    if fit is not None:
        fit.update(formula_id="log-median-split-conformal", formula_version="1",
                   center_log=center, control_center_log=control_center,
                   radii_log={key: row.get("residual_quantile_log") for key, row in report["holdout"].items()},
                   control_radii_log={key: row.get("residual_quantile_log")
                                      for key, row in report["independent_control"].items()})
    return report

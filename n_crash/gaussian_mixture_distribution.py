"""Retrospective two-component Gaussian mixture on the log multiplier."""

from math import exp, log, pi, sqrt, ulp

import numpy as np
from scipy.optimize import brentq
from scipy.special import logsumexp, ndtr

from .research_control import check_cancelled


VERSION = 1
VARIANCE_FLOOR = 1e-8
WEIGHT_FLOOR = .01
ITERATION_BUDGET = 96
GAIN_TOLERANCE = 1e-8
PARAMETER_TOLERANCE = 2e-5
PROBABILITIES = (.01, .1, .5, .9, .99)
SCOPE = ("Two normal components fitted to logged multipliers with a fixed variance floor. "
         "Weights summarize an unlabeled descriptive distribution. Rounding, censoring and missing observations are unmodeled.")


def fit(values, cancel):
    check_cancelled(cancel)
    logged = np.sort(np.log(np.asarray(values, dtype=float)))
    count = len(logged)
    origin = float(logged[0])
    width = float(logged[-1]) - origin
    base = {"version": VERSION, "observations": count, "scope": SCOPE}
    if width <= 64 * ulp(max(1., float(logged[-1]))):
        return dict(base, status="constant_log_sample" if not width else "insufficient_log_resolution")
    sample = (logged - origin) / width
    mean_variance = max(VARIANCE_FLOOR, float(np.var(sample)))
    weights = np.asarray((.5, .5))
    means = np.quantile(sample, (.25, .75))
    variances = np.full(2, mean_variance)
    history = []

    def record():
        check_cancelled(cancel)
        components = np.log(weights) - .5 * (np.log(2 * pi * variances) + (sample[:, None] - means)**2 / variances)
        normalizer = logsumexp(components, axis=1)
        mean_density = float(normalizer.mean())
        history.append({"weights": weights.tolist(), "means": means.tolist(), "variances": variances.tolist(),
                        "mean_log_density": mean_density})
        return np.exp(components - normalizer[:, None])

    responsibility = record()
    status = "iteration_budget_exhausted"
    for _ in range(ITERATION_BUDGET):
        mass = responsibility.sum(axis=0)
        if np.any(mass <= 0):
            status = "component_underflow"
            break
        means = (responsibility.T @ sample) / mass
        variances = np.maximum(VARIANCE_FLOOR, (responsibility * (sample[:, None] - means)**2).sum(axis=0) / mass)
        weights = mass / count
        responsibility = record()
        before, after = history[-2:]
        gain = after["mean_log_density"] - before["mean_log_density"]
        drift = max(abs(a - b) for name in ("weights", "means", "variances")
                    for a, b in zip(before[name], after[name], strict=True))
        if gain < -1e-10:
            status = "numerical_descent"
            break
        if gain <= GAIN_TOLERANCE and drift <= PARAMETER_TOLERANCE:
            status = ("fitted" if np.min(weights) >= WEIGHT_FLOOR
                      and np.max(np.abs(np.diff(np.stack((means, variances)), axis=1))) > PARAMETER_TOLERANCE
                      else "components_unresolved")
            break
    optimization = {"method": "constrained expectation maximization", "log_minimum": origin, "log_range": width,
                    "variance_floor": VARIANCE_FLOOR, "minimum_resolved_weight": WEIGHT_FLOOR,
                    "iteration_budget": ITERATION_BUDGET, "likelihood_gain_tolerance": GAIN_TOLERANCE,
                    "parameter_tolerance": PARAMETER_TOLERANCE, "updates": len(history) - 1, "history": history}
    if status != "fitted":
        return dict(base, status=status, optimization=optimization)
    order = np.lexsort((variances, means))
    weights, means, variances = weights[order], means[order], variances[order]
    scales = np.sqrt(variances)

    def cdf(value):
        return float(ndtr((value - means) / scales) @ weights)

    bound = 12 * scales
    quantiles = [exp(origin + width * brentq(lambda x: cdf(x) - p, float(min(means - bound)), float(max(means + bound))))
                 for p in PROBABILITIES]
    quantile_coordinates = (np.log(quantiles) - origin) / width
    archive_cdf = [cdf(x) for x in quantile_coordinates]
    if any(a >= b for a, b in zip(quantiles, quantiles[1:])) or not np.all(np.abs(np.asarray(archive_cdf) - PROBABILITIES) <= 2e-9):
        return dict(base, status="insufficient_quantile_resolution", optimization=optimization)
    sample_cdf = ndtr((sample[:, None] - means) / scales) @ weights
    ordinate = np.arange(count) / count
    standardized = (quantile_coordinates[:, None] - means) / scales
    log_likelihood = count * (history[-1]["mean_log_density"] - log(width)) - float(logged.sum())
    return dict(base, status="fitted", optimization=optimization, support=[0., None],
                components=[{"weight": float(weight), "log_location": origin + width * float(mean), "log_scale": width * float(scale)}
                            for weight, mean, scale in zip(weights, means, scales, strict=True)],
                probability_below_capture_floor=cdf(-origin / width),
                quantile_probabilities=list(PROBABILITIES), quantiles=quantiles,
                quantile_cdf=archive_cdf, quantile_survival=(ndtr(-standardized) @ weights).tolist(),
                quantile_density=((np.exp(-.5 * standardized**2) / (sqrt(2 * pi) * scales) @ weights)
                                  / (width * np.asarray(quantiles))).tolist(),
                log_likelihood=log_likelihood, aic=10 - 2 * log_likelihood, bic=5 * log(count) - 2 * log_likelihood,
                ks_distance_descriptive=float(max((sample_cdf - ordinate).max(), (ordinate + 1 / count - sample_cdf).max())))

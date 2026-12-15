"""Retrospective tail diagnostics. Chronology comes from released input rows."""
from math import expm1, lgamma, log, pi

import numpy as np
from scipy.optimize import brentq
from scipy.stats import chi2, genextreme, genpareto

from .research_control import check_cancelled


METHOD = "extreme-values"
VERSION = "extreme-values-1"
RETURN_DIAGNOSTICS_VERSION = "extreme-values-levels-1"
RETURN_PERIODS = (10, 100, 1000)
HILL_PERCENTAGES = (5, 10, 20)
THRESHOLD_FACTORS = (1.25, 1.5, 2.)
MAX_MULTIPLIER = 10_000_000.
FIT_PROBABILITIES = (.1, .5, .9, .99)
MINIMUM_FIT = 20
SHAPE_RANGE = (-.95, .95)
SHAPE_TOLERANCE = 1e-11
SHAPE_ITERATIONS = 80
EULER_GAMMA = .5772156649015329


def sample_l_moments(ordered):
    """Unbiased linear combinations of sample probability-weighted moments."""
    n = len(ordered)
    j = np.arange(n, dtype=float)
    offsets = ordered - ordered[0]
    probability = j / (n - 1)
    second_probability = probability * (j - 1) / (n - 2)
    return (float(ordered.mean()), float(np.mean(offsets * (2 * probability - 1))),
            float(np.mean(offsets * (6 * second_probability - 6 * probability + 1))))


def l_skewness(shape):
    if shape == 0:
        return 2 * log(3) / log(2) - 3
    return 2 * expm1(shape * log(3)) / expm1(shape * log(2)) - 3


def gev_location_scale(first, second, shape):
    if shape == 0:
        scale = second / log(2)
        return first - EULER_GAMMA * scale, scale
    # The series avoids loss from evaluating log Gamma at 1 minus a near-zero shape.
    log_gamma = (shape * (EULER_GAMMA + shape * (pi**2 / 12 + shape * 1.2020569031595943 / 3))
                 if abs(shape) < 1e-4 else lgamma(1 - shape))
    gamma_minus_one = expm1(log_gamma)
    scale = second * shape / ((gamma_minus_one + 1) * expm1(shape * log(2)))
    return first - scale * gamma_minus_one / shape, scale


def fit_extreme(sample, family, cancel):
    check_cancelled(cancel)
    count = len(sample)
    if count < MINIMUM_FIT:
        return {"status": "insufficient_sample", "count": count, "minimum": MINIMUM_FIT}
    ordered = np.sort(sample)
    first, second, third = sample_l_moments(ordered)
    if second <= 0:
        return {"status": "constant_sample", "count": count}

    if family == "generalized_pareto":
        shape = 2 - first / second
        location, scale = 0., first * (1 - shape)
        solver = {"method": "closed_form_l_moment_match"}
        distribution = genpareto
        if not SHAPE_RANGE[0] < shape < SHAPE_RANGE[1]:
            return {"status": "shape_outside_supported_range", "count": count}
        parameters = (shape, location, scale)
    else:
        skewness = third / second

        def objective(candidate):
            check_cancelled(cancel)
            return l_skewness(candidate) - skewness

        lower, upper = SHAPE_RANGE
        if not objective(lower) < 0 < objective(upper):
            return {"status": "shape_outside_supported_range", "count": count}
        shape, result = brentq(objective, lower, upper, xtol=SHAPE_TOLERANCE,
                               maxiter=SHAPE_ITERATIONS, full_output=True, disp=False)
        if not result.converged:
            return {"status": "solver_did_not_converge", "count": count}
        location, scale = gev_location_scale(first, second, shape)
        solver = {"method": "brentq_l_skewness", "shape_bracket": list(SHAPE_RANGE),
                  "absolute_shape_tolerance": SHAPE_TOLERANCE, "max_iterations": SHAPE_ITERATIONS,
                  "iterations": result.iterations, "objective_calls": result.function_calls,
                  "residual": objective(shape)}
        distribution = genextreme
        parameters = (-shape, location, scale)

    if not scale > 0 or np.any(1 + shape * (ordered - location) / scale <= 0):
        return {"status": "observations_outside_fitted_support", "count": count}
    cdf = distribution.cdf(ordered, *parameters)
    rank = np.arange(count)
    ks = max(float(np.max(cdf - rank / count)), float(np.max((rank + 1) / count - cdf)))
    log_likelihood = float(np.sum(distribution.logpdf(ordered, *parameters)))
    if not np.isfinite(log_likelihood) or not np.isfinite(ks):
        return {"status": "numerically_unresolved_fit", "count": count}
    free_parameters = 2 if family == "generalized_pareto" else 3
    support = [location - scale / shape if family == "gev" and shape > 0 else
               (None if family == "gev" else 0.), location - scale / shape if shape < 0 else None]
    return {"status": "fitted", "count": count, "sample_l_moments": [first, second, third], "support": support,
            "parameters": {"shape": shape, "location": location, "scale": scale}, "solver": solver,
            "quantile_probabilities": list(FIT_PROBABILITIES), "quantiles": distribution.ppf(FIT_PROBABILITIES, *parameters).tolist(),
            "ks_distance_descriptive": ks, "log_likelihood_at_l_moment_fit": log_likelihood,
            "free_parameters": free_parameters}


def threshold_result(values, threshold, cancel):
    excess = values[values > threshold] - threshold
    return {"threshold": float(threshold), "strict_exceedances": len(excess),
            "ties_at_threshold": int(np.count_nonzero(values == threshold)),
            "generalized_pareto": fit_extreme(excess, "generalized_pareto", cancel)}


def return_levels(fit, exposures, *, threshold=None, rate=1.):
    rows = []
    for period in RETURN_PERIODS:
        probability = 1. / period
        row = {"period": period, "exceedance_probability": probability, "level": None,
               "beyond_sample_length": period > exposures}
        if fit["status"] != "fitted":
            row["status"] = "fit_unavailable"
        elif probability > rate:
            row["status"] = "below_threshold"
        else:
            shape, location, scale = (fit["parameters"][key] for key in ("shape", "location", "scale"))
            if threshold is None:
                level = genextreme.isf(probability, -shape, loc=location, scale=scale)
            else:
                level = threshold + genpareto.isf(probability / rate, shape, scale=scale)
            row.update(status="estimated", level=float(level))
        rows.append(row)
    return rows


def return_diagnostics(values, findings, cancel):
    peaks = findings["peaks_over_threshold"]
    blocks = findings["block_maxima"]
    means = []
    for entry in (peaks, *findings["threshold_sensitivity"]):
        check_cancelled(cancel)
        threshold = entry["threshold"]
        excess = values[values > threshold] - threshold
        fit = entry["generalized_pareto"]
        model_mean = None
        if fit["status"] == "fitted":
            params = fit["parameters"]
            model_mean = params["scale"] / (1 - params["shape"])
        means.append({"threshold": threshold, "strict_exceedances": len(excess),
                      "empirical_mean_excess": float(excess.mean()) if len(excess) else None,
                      "fitted_mean_excess": model_mean})
    rate = peaks["strict_exceedances"] / len(values)
    return {"version": RETURN_DIAGNOSTICS_VERSION, "mean_excess": means,
            "peaks_exceedance_rate": rate,
            "observed_round_return_levels": return_levels(peaks["generalized_pareto"], len(values),
                                                          threshold=peaks["threshold"], rate=rate),
            "complete_block_return_levels": return_levels(blocks["gev"], blocks["complete_blocks"]),
            "scope": "Retrospective fitted levels indexed by observed rounds or complete blocks. "
                     "They describe marginal exceedance rates. Dependence, missing rounds and rounding affect interpretation."}


def tail_study(values, threshold, block_size, *, synthetic_iid_pareto=False, cancel=None, checkpoint=None,
               include_return_diagnostics=False):
    values = np.asarray(values, dtype=float)
    sample_size = len(values)
    ordered = np.sort(values)
    sensitivity = []
    for percentile in HILL_PERCENTAGES:
        check_cancelled(cancel)
        k = sample_size * percentile // 100
        floor = ordered[-k - 1]
        top = ordered[-k:]
        shape = float(np.mean(np.log1p((top - floor) / floor)))
        sensitivity.append({"tail_percent": percentile, "upper_order_statistics": k, "order_statistic_floor": float(floor),
                            "tied_at_floor_in_top_k": int(np.count_nonzero(top == floor)), "hill_shape": shape})
    excess = values[values > threshold] - threshold
    blocks = sample_size // block_size
    remainder = sample_size % block_size
    maxima = values[:blocks * block_size].reshape(blocks, block_size).max(axis=1)
    intervals = {"status": "unavailable", "reason": "Requires a synthetic IID Pareto design with strict exceedances."}
    if synthetic_iid_pareto and len(excess):
        log_sum = float(np.log1p(excess / threshold).sum())
        if log_sum > 0:
            low, high = chi2.ppf((.025, .975), 2 * len(excess))
            intervals = {"status": "available", "model": "fixed-threshold conditional IID Pareto",
                         "conditional_exceedances": len(excess), "shape": log_sum / len(excess),
                         "shape_95": [2 * log_sum / float(high), 2 * log_sum / float(low)]}
    if checkpoint:
        checkpoint(.2)
    peaks = threshold_result(values, threshold, cancel)
    threshold_sensitivity = []
    for index, factor in enumerate(THRESHOLD_FACTORS, start=1):
        limit = threshold * factor
        if limit <= MAX_MULTIPLIER:
            threshold_sensitivity.append(threshold_result(values, limit, cancel))
        if checkpoint:
            checkpoint((index + 1) / 5)
    findings = {"study_version": VERSION, "peaks_over_threshold": peaks,
            "threshold_sensitivity": threshold_sensitivity,
            "block_maxima": {"block_size_observed_rounds": block_size, "complete_blocks": blocks,
                             "discarded_final_observations": remainder,
                             "maxima": maxima.tolist(), "gev": fit_extreme(maxima, "gev", cancel)},
            "hill_sensitivity": sensitivity, "threshold_shape_uncertainty": intervals,
            "scope": "Retrospective tail summaries over released observations. Blocks are equal counts of observed rounds. "
                     "Clock gaps and incomplete provider observation can change interpretation. Fits use uncensored L-moments. "
                     "Generalized Pareto parameters are on the excess-above-threshold scale. "
                     "Threshold sensitivity uses 1.25×, 1.5× and 2× the selected threshold within the multiplier limit. "
                     "KS distances and likelihoods describe fits to the same observations. Null support endpoints are unbounded."}
    if include_return_diagnostics:
        findings["return_diagnostics"] = return_diagnostics(values, findings, cancel)
    return findings

"""Joint likelihood for registered synthetic rounded and censored instruments."""

from collections import Counter
from hashlib import sha256
import json
from math import exp, expm1, isfinite, log, log1p, sqrt
from random import Random

import numpy as np
from scipy.optimize import brentq, minimize
from scipy.special import log_ndtr
from scipy.stats import norm, t

from .research_control import check_cancelled


METHOD = "synthetic-observation-likelihood"
JOINT_VERSION = "synthetic-instrument-joint-1"
SELECTION_METHOD = "synthetic-instrument-model-selection"
SELECTION_VERSION = "synthetic-instrument-selection-1"
DIAGNOSTIC_SELECTION_VERSION = "synthetic-instrument-selection-2"
SINGLE_GAUSSIAN = "log-gaussian"
ASSUMPTIONS = ("Registered synthetic instruments record rounded bins and both censoring tails. "
               "Each fitted distribution is descriptive and uses the declared instrument.")
VERSION = "synthetic-instrument-likelihood-1"
MODELS = ("log-student-t-5", "two-log-gaussian")
CANDIDATES = (SINGLE_GAUSSIAN, *MODELS)
SEED = 161803
COUNT = 720
LOCATION = 1.25
COMPONENTS = ((.35, -.33, .32), (.65, .58, .48))
STUDENT_SCALE = .48
BOUNDS = (-1., 3.)
TOLERANCE = 1e-10
MAX_ITERATIONS = 160
LEFT_BIN = 25
RIGHT_BIN = 160
RESOLUTION = 20


def fixture(model, seed=SEED, count=COUNT):
    rng = Random(seed)
    rows = []
    for _ in range(count):
        if model == MODELS[0]:
            value = LOCATION + STUDENT_SCALE * rng.gauss(0, 1) / sqrt(rng.gammavariate(2.5, 2) / 5)
        else:
            _, center, scale = COMPONENTS[0 if rng.random() < COMPONENTS[0][0] else 1]
            value = LOCATION + rng.gauss(center, scale)
        # Tails are recorded as censor events and every interior observation as a bin.
        code = min(RIGHT_BIN, max(LEFT_BIN - 1, int(exp(value) * RESOLUTION)))
        rows.append(code)
    return tuple(rows)


def digest(rows):
    return sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def bin_bounds(code):
    if code < LEFT_BIN:
        return None, LEFT_BIN / RESOLUTION
    if code >= RIGHT_BIN:
        return RIGHT_BIN / RESOLUTION, None
    return code / RESOLUTION, (code + 1) / RESOLUTION


def log_difference(larger, smaller):
    if not smaller < larger:
        raise ArithmeticError("The instrument bin mass is unresolved at this precision.")
    delta = smaller - larger
    value = log1p(-exp(delta)) if delta < -log(2) else log(-expm1(delta))
    return float(larger + value)


def component_mass(lower, upper, mean, scale, log_cdf, log_survival):
    lo = (log(lower) - mean) / scale if lower is not None else None
    hi = (log(upper) - mean) / scale if upper is not None else None
    if lo is None:
        return float(log_cdf(hi))
    if hi is None:
        return float(log_survival(lo))
    if lo >= 0:
        return log_difference(log_survival(lo), log_survival(hi))
    return log_difference(log_cdf(hi), log_cdf(lo))


QUANTILES = (.05, .5, .95)
SETTINGS = {
    SINGLE_GAUSSIAN: {"bounds": ((-1., 3.), (-2.8, .5)), "starts": ((1., -.6), (.6, -.1))},
    MODELS[0]: {"bounds": ((-1., 3.), (-2.8, .5)), "starts": ((1., -.6), (.6, -.1))},
    MODELS[1]: {"bounds": ((-1., 2.5), (.04, 2.7), (-2.8, .35), (-2.8, .35), (.03, .97)),
                "starts": ((.75, .9, -1., -.7, .42), (.95, .65, -.8, -1., .55), (.55, 1.4, -.4, -.4, .3))},
}
MAX_JOINT_ITERATIONS = 180
MAX_EVALUATIONS = 2000
SCORE_LIMIT = 2e-5


def instruments(seed, count):
    data = {model: fixture(model, seed, count) for model in MODELS}
    manifest = {
        "kind": "registered synthetic observation instruments", "version": JOINT_VERSION,
        "seed": seed, "sample_count_per_family": count, "bin_width": 1 / RESOLUTION,
        "left_limit": LEFT_BIN / RESOLUTION, "right_limit": RIGHT_BIN / RESOLUTION,
        "observation_fingerprints": {model: digest(rows) for model, rows in data.items()},
    }
    return manifest, data


def component_bins(edges, location, scale, family):
    z = (edges - location) / scale
    lcdf, lsf = (t.logcdf(z, 5), t.logsf(z, 5)) if family == MODELS[0] else (log_ndtr(z), log_ndtr(-z))
    use_survival = z[:-1] >= 0
    high = np.where(use_survival, lsf[:-1], lcdf[1:])
    low = np.where(use_survival, lsf[1:], lcdf[:-1])
    return np.r_[lcdf[0], high + np.log(-np.expm1(low-high)), lsf[-1]]


def log_bins(edges, parameters, model):
    if model != MODELS[1]:
        location, log_scale = parameters
        return component_bins(edges, location, exp(log_scale), model)
    mean, gap, log_left, log_right, weight = parameters
    left = component_bins(edges, mean, exp(log_left), model)
    right = component_bins(edges, mean + gap, exp(log_right), model)
    return np.logaddexp(log(weight) + left, log1p(-weight) + right)


def fitted_summary(model, parameters):
    if model == MODELS[0]:
        location, log_scale = parameters
        scale = exp(log_scale)
        return {"degrees_of_freedom": 5, "location": location, "scale": scale,
                "quantiles": [exp(location + scale * t.ppf(p, 5)) for p in QUANTILES]}
    if model == SINGLE_GAUSSIAN:
        location, log_scale = parameters
        scale = exp(log_scale)
        return {"location": location, "scale": scale,
                "quantiles": [exp(location+scale*norm.ppf(p)) for p in QUANTILES]}
    mean, gap, log_left, log_right, weight = parameters
    left, right = exp(log_left), exp(log_right)

    def cdf(x):
        return weight * norm.cdf((x-mean)/left) + (1-weight) * norm.cdf((x-mean-gap)/right)

    return {"weights": [weight, 1-weight], "locations": [mean, mean+gap], "scales": [left, right],
            "quantiles": [exp(brentq(lambda x: cdf(x)-p, -24, 24)) for p in QUANTILES]}


def mixture_diagnostics(edges, histogram, parameters):
    mean, gap, log_left, log_right, weight = parameters
    left_scale, right_scale = exp(log_left), exp(log_right)
    first = log(weight) + component_bins(edges, mean, left_scale, MODELS[1])
    second = log1p(-weight) + component_bins(edges, mean+gap, right_scale, MODELS[1])
    total = np.logaddexp(first, second)
    support = [float(histogram @ np.exp(component-total)) for component in (first, second)]
    separation = gap / sqrt((left_scale**2+right_scale**2)/2)
    log_scale_distance = abs(log_left-log_right)
    minimum = max(5., .03 * int(histogram.sum()))
    return {"effective_counts": support, "minimum_effective_count": minimum, "standardized_separation": separation,
            "log_scale_distance": log_scale_distance, "low_component_support": min(support) < minimum,
            "nearly_indistinguishable": separation < .1 and log_scale_distance < .1}


def fit_joint(model, rows, cancel=None, *, diagnostics=False):
    check_cancelled(cancel)
    if diagnostics and any(type(code) is not int or not LEFT_BIN-1 <= code <= RIGHT_BIN for code in rows):
        raise ValueError("The registered instrument accepts only declared integer observation codes.")
    counts = Counter(rows)
    base = {"sample_size": len(rows), "data_sha256": digest(rows)}
    if len(counts) < (6 if model == MODELS[1] else 3):
        return dict(base, status="insufficient_distinct_instrument_codes")
    histogram = np.asarray([counts[code] for code in range(LEFT_BIN-1, RIGHT_BIN+1)])
    edges = np.log(np.arange(LEFT_BIN, RIGHT_BIN+1) / RESOLUTION)
    fixed = SETTINGS[model]
    attempts = []

    def objective(values):
        check_cancelled(cancel)
        return float(-histogram @ log_bins(edges, values, model) / len(rows))

    for initial in fixed["starts"]:
        result = minimize(objective, initial, bounds=fixed["bounds"], method="L-BFGS-B",
                          options={"maxiter": MAX_JOINT_ITERATIONS, "maxfun": MAX_EVALUATIONS, "gtol": 1e-7,
                                   "ftol": 1e-13})
        values = result.x.tolist()
        interior = all(lo+1e-5 < value < hi-1e-5 for value,(lo,hi) in zip(values,fixed["bounds"],strict=True))
        gradient = result.jac.tolist()
        stationary = max(map(abs, gradient)) <= SCORE_LIMIT
        if diagnostics:
            stationary = stationary and all(map(isfinite, gradient))
        attempt = {"initial": list(initial), "parameters": values, "objective": result.fun,
                   "gradient": gradient, "iterations": int(result.nit), "objective_calls": int(result.nfev),
                   "backend_status": int(result.status), "converged": bool(result.success), "interior": bool(interior),
                   "eligible": bool(result.success and stationary and interior and result.nfev <= MAX_EVALUATIONS)}
        if diagnostics:
            finite = all(isfinite(x) for x in (result.fun, *values, *gradient))
            mixture = mixture_diagnostics(edges, histogram, values) if finite and model == MODELS[1] else None
            reasons = [label for label, condition in (
                ("nonfinite_result", not finite), ("backend_stopped", not result.success),
                ("parameter_boundary", not interior), ("stationarity", not stationary),
                ("objective_budget", result.nfev > MAX_EVALUATIONS),
                ("low_component_support", mixture and mixture["low_component_support"]),
                ("nearly_indistinguishable_components", mixture and mixture["nearly_indistinguishable"]),
            ) if condition]
            attempt.update(mixture_diagnostics=mixture, rejected_for=reasons, eligible=not reasons)
            if not finite:
                attempt.update(parameters=[value if isfinite(value) else None for value in values],
                               objective=float(result.fun) if isfinite(result.fun) else None,
                               gradient=[value if isfinite(value) else None for value in gradient])
        attempts.append(attempt)
    receipt = {"method": "bounded L-BFGS-B", "bounds": list(map(list, fixed["bounds"])),
               "iteration_budget": MAX_JOINT_ITERATIONS, "objective_call_budget": MAX_EVALUATIONS,
               "gradient_limit": SCORE_LIMIT, "attempts": attempts}
    candidates = [row for row in attempts if row["eligible"]]
    if not candidates:
        return dict(base, status="no_verified_interior_fit", optimization=receipt)
    best = min(candidates, key=lambda row: row["objective"])
    params = best["parameters"]
    k = len(params)
    ll = -best["objective"] * len(rows)
    return dict(base, status="fitted", parameters=params, fitted=fitted_summary(model, params),
                log_likelihood=ll, free_parameters=k, aic=2*k-2*ll, bic=k*log(len(rows))-2*ll,
                quantile_probabilities=list(QUANTILES), optimization=receipt)


def evaluate(data, *, cancel=None, callback=None):
    fits = {}
    for index, (model, rows) in enumerate(data.items(), 1):
        fits[model] = fit_joint(model, rows, cancel)
        if callback:
            callback(index/len(data))
    return {"method": METHOD, "version": JOINT_VERSION, "sample_size": sum(map(len, data.values())),
            "assumptions": ASSUMPTIONS, "findings": {"fits": fits}}


def compare_models(data, *, version=SELECTION_VERSION, cancel=None, callback=None):
    if version not in (SELECTION_VERSION, DIAGNOSTIC_SELECTION_VERSION):
        raise ValueError("The instrument selection version is unavailable.")
    cases = {}
    for index, (name, rows) in enumerate(data.items(), 1):
        models = {model: fit_joint(model, rows, cancel, diagnostics=version == DIAGNOSTIC_SELECTION_VERSION)
                  for model in CANDIDATES}
        eligible = {model: fit for model, fit in models.items() if fit["status"] == "fitted"}
        rankings = {score: sorted(eligible, key=lambda model: (eligible[model][score], model))
                    for score in ("aic", "bic")}
        for fit in models.values():
            if fit["status"] != "fitted":
                continue
            for score, ranking in rankings.items():
                fit["delta_"+score] = fit[score]-eligible[ranking[0]][score]
        cases[name] = {"models": models, "eligible_count": len(eligible), "ranking": rankings}
        if callback:
            callback(index/len(data))
    return {"method": SELECTION_METHOD, "version": version, "sample_size": sum(map(len, data.values())),
            "assumptions": ASSUMPTIONS, "findings": {"registered_candidates": list(CANDIDATES), "cases": cases}}

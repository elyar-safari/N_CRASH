"""Bounded zero-location maximum-likelihood fits for additional positive distributions."""

from math import exp, isfinite, log

import numpy as np
from scipy.optimize import brentq
from scipy.special import digamma
from scipy.stats import gamma, weibull_min

from .research_control import check_cancelled


VERSION = 2
FAMILIES = ("gamma", "weibull")
SHAPE_BRACKET = (.05, 512.)
SHAPE_TOLERANCE = 1e-11
MAX_ITERATIONS = 80
PROBABILITIES = (.01, .1, .5, .9, .99)


def profile_equations(ordered, name, cancel):
    count = len(ordered)
    if name == "gamma":
        mean = float(ordered.mean())
        gap = -float(np.log(ordered / mean).mean())

        def objective(shape):
            check_cancelled(cancel)
            return log(shape) - float(digamma(shape)) - gap

        def scale_at(shape):
            return mean / shape
    else:
        maximum = ordered[-1]
        offsets = np.log(ordered / maximum)
        mean_offset = float(offsets.mean())

        def objective(shape):
            check_cancelled(cancel)
            weights = np.exp(shape * offsets)
            return 1 / shape + mean_offset - float(weights @ offsets / weights.sum())

        def scale_at(shape):
            return float(maximum) * exp(log(float(np.exp(shape * offsets).sum()) / count) / shape)
    return objective, scale_at


def distribution_study(values, cancel=None):
    ordered = np.sort(np.asarray(values, dtype=float))
    return {"version": VERSION, "fitted_distributions": {name: fit_profiled(ordered, name, cancel) for name in FAMILIES},
            "scope": "Continuous maximum likelihood at fixed zero location on released observations. "
                     "KS distances describe the fitted sample. Rounding, censoring and missing observations remain unmodeled."}


def fit_profiled(ordered, name, cancel):
    check_cancelled(cancel)
    count = len(ordered)
    if ordered[0] == ordered[-1]:
        return {"status": "constant_sample", "observations": count}
    objective, scale_at = profile_equations(ordered, name, cancel)
    lower, upper = SHAPE_BRACKET
    edges = [objective(lower), objective(upper)]
    if not edges[0] > 0. > edges[1]:
        return {"status": "shape_outside_supported_range", "observations": count, "bracket_scores": edges}
    shape, solver = brentq(objective, lower, upper, xtol=SHAPE_TOLERANCE, maxiter=MAX_ITERATIONS,
                          full_output=True, disp=False)
    if not solver.converged:
        return {"status": "solver_did_not_converge", "observations": count, "iterations": solver.iterations}
    scale = scale_at(shape)
    distribution = gamma if name == "gamma" else weibull_min
    probability = distribution.cdf(ordered, shape, loc=0., scale=scale)
    ranks = np.arange(count)
    ks = max(float((probability - ranks / count).max()), float(((ranks + 1) / count - probability).max()))
    likelihood = float(np.sum(distribution.logpdf(ordered, shape, loc=0., scale=scale)))
    if not isfinite(likelihood) or not isfinite(ks):
        return {"status": "numerically_unresolved_fit", "observations": count}
    return {"status": "fitted", "observations": count, "parameters": {"shape": shape, "location": 0., "scale": scale},
            "support": [0., None], "quantile_probabilities": list(PROBABILITIES),
            "quantiles": distribution.ppf(PROBABILITIES, shape, loc=0., scale=scale).tolist(),
            "log_likelihood": likelihood, "aic": 4 - 2 * likelihood, "bic": 2 * log(count) - 2 * likelihood,
            "ks_distance_descriptive": ks,
            "optimization": {"solver": "brentq_profile_shape", "shape_bracket": list(SHAPE_BRACKET),
                             "bracket_scores": edges, "shape_absolute_tolerance": SHAPE_TOLERANCE,
                             "iteration_budget": MAX_ITERATIONS, "iterations": solver.iterations,
                             "objective_calls": solver.function_calls, "profile_score": objective(shape)}}

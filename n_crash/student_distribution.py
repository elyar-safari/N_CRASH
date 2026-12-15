"""Bounded Student-t fit for log multipliers with a fixed tail shape."""

from math import exp, isfinite, log, ulp

import numpy as np
from scipy.optimize import minimize
from scipy.stats import t

from .research_control import check_cancelled


VERSION = 1
DEGREES = 5
BOUNDS = ((-.5, .5), (-18., 0.))
ITERATIONS = 120
CALLS = 260
LINE_SEARCH_STEPS = 20
GRADIENT_TOLERANCE = 2e-6
PROBABILITIES = (.01, .1, .5, .9, .99)
SCOPE = ("Fixed five-degree Student-t fitted to log multipliers with a change-of-variables density. "
         "The probability below 1× quantifies extrapolation outside the observed domain. "
         "Rounding, censoring and missing observations are unmodeled. The sample KS distance is descriptive.")


def fit(values, cancel):
    check_cancelled(cancel)
    logged = np.log(np.asarray(values, dtype=float))
    low, high = float(logged.min()), float(logged.max())
    width = high - low
    base = {"version": VERSION, "observations": len(logged), "degrees_of_freedom": DEGREES, "scope": SCOPE}
    if not width:
        return dict(base, status="constant_log_sample")
    if width <= 64 * ulp(max(1., high)):
        return dict(base, status="insufficient_log_resolution")
    center = (high + low) / 2
    normalized = (logged - center) / width
    starts = ((float(np.median(normalized)), log(.2)), (float(normalized.mean()), log(.5)))

    def loss(parameters):
        check_cancelled(cancel)
        location, log_scale = parameters
        dx = normalized - location
        squared = dx * dx
        terms = squared + DEGREES * exp(2 * log_scale)
        objective = log_scale + (DEGREES + 1) / 2 * np.log1p(squared / (DEGREES * exp(2 * log_scale))).mean()
        gradient = (-(DEGREES + 1) * (dx / terms).mean(), 1. - (DEGREES + 1) * (squared / terms).mean())
        return float(objective), np.asarray(gradient)

    attempts = []
    for start in starts:
        result = minimize(loss, start, method="L-BFGS-B", jac=True, bounds=BOUNDS,
                          options={"maxiter": ITERATIONS, "maxfun": CALLS, "maxls": LINE_SEARCH_STEPS,
                                   "ftol": 4e-15, "gtol": 1e-9})
        objective, gradient = loss(result.x)
        interior = all(lower < value < upper for value, (lower, upper) in zip(result.x, BOUNDS, strict=True))
        attempts.append({"initial": list(start), "final": result.x.tolist(), "objective": objective,
                         "gradient": gradient.tolist(), "iterations": result.nit, "objective_calls": result.nfev,
                         "solver_status": int(result.status), "converged": bool(result.success),
                         "interior": interior, "eligible": bool(result.success and interior and
                                                                result.nit <= ITERATIONS and result.nfev <= CALLS and
                                                                max(abs(gradient)) <= GRADIENT_TOLERANCE)})
    optimization = {"method": "L-BFGS-B with analytical gradient", "location_log_midrange": center,
                    "scale_log_range": width, "bounds": [list(pair) for pair in BOUNDS], "iteration_budget": ITERATIONS,
                    "objective_call_budget": CALLS, "line_search_steps": LINE_SEARCH_STEPS,
                    "stationary_gradient_limit": GRADIENT_TOLERANCE, "attempts": attempts}
    eligible = [index for index, row in enumerate(attempts) if row["eligible"]]
    if not eligible:
        return dict(base, status="no_verified_interior_fit", optimization=optimization)
    selected = min(eligible, key=lambda index: attempts[index]["objective"])
    optimization["selected_attempt"] = selected
    relative_location, relative_log_scale = attempts[selected]["final"]
    location = center + width * relative_location
    scale = width * exp(relative_log_scale)
    standardized = (logged - location) / scale
    likelihood = float(np.sum(t.logpdf(standardized, DEGREES) - (log(scale) + logged)))
    if not isfinite(likelihood):
        return dict(base, status="numerically_unresolved_likelihood", optimization=optimization)

    quantiles = np.exp(location + scale * t.ppf(PROBABILITIES, DEGREES))
    standardized_quantiles = (np.log(quantiles) - location) / scale
    calculated_probabilities = t.cdf(standardized_quantiles, DEGREES)
    if (not np.all(np.diff(quantiles) > 0)
            or not np.all(np.abs(calculated_probabilities - PROBABILITIES) <= 2e-9)):
        return dict(base, status="insufficient_quantile_resolution", optimization=optimization)
    cdf = t.cdf(np.sort(standardized), DEGREES)
    ranks = np.arange(len(logged)) / len(logged)
    ks = float(max((cdf - ranks).max(), (ranks + 1 / len(logged) - cdf).max()))
    return dict(base, status="fitted", support=[0., None], parameters={"log_location": location, "log_scale": scale},
                probability_below_capture_floor=float(t.cdf(-location / scale, DEGREES)),
                quantile_probabilities=list(PROBABILITIES), quantiles=quantiles.tolist(),
                quantile_cdf=calculated_probabilities.tolist(),
                quantile_survival=t.sf(standardized_quantiles, DEGREES).tolist(),
                quantile_density=(t.pdf(standardized_quantiles, DEGREES) / (quantiles * scale)).tolist(),
                log_likelihood=likelihood, aic=4 - 2 * likelihood, bic=2 * log(len(logged)) - 2 * likelihood,
                ks_distance_descriptive=ks, optimization=optimization)

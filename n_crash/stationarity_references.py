"""Independent checks of the intercept-only ADF and KPSS archive."""

from itertools import accumulate
from math import erfc, fsum, log, sqrt

import numpy as np
from scipy.linalg import qr, solve_triangular

from .numerical_references import check
from .sequence_references import numeric_row


KPSS_TABLE = ((.347, .10), (.463, .05), (.574, .025), (.739, .01))


def mackinnon_probability(score):
    """MacKinnon's N=1, intercept-only asymptotic response surface."""
    if score < -18.83:
        return 0., "lower_response_surface_limit"
    if score > 2.74:
        return 1., "upper_response_surface_limit"
    if score <= -1.61:
        z = (0.038269 * score + 1.4412) * score + 2.1659
    else:
        z = ((-0.010368 * score - .12745) * score + .93202) * score + 1.7339
    return .5 * erfc(-z / sqrt(2)), "response_surface"


def kpss_probability(score):
    if score <= KPSS_TABLE[0][0]:
        return KPSS_TABLE[0][1], "p_at_least_table_limit"
    if score >= KPSS_TABLE[-1][0]:
        return KPSS_TABLE[-1][1], "p_at_most_table_limit"
    for (left, high_p), (right, low_p) in zip(KPSS_TABLE, KPSS_TABLE[1:]):
        if score <= right:
            return high_p + (low_p - high_p) * (score - left) / (right - left), "interpolated"


def adf_reference(series, cancel):
    n = len(series)
    delta = np.diff(series)
    maximum = min(12, n // 4)

    def fit(start, lags):
        cancel()
        response = delta[start:]
        design = np.column_stack([np.ones(len(response)), series[start:-1],
                                  *(delta[start - j:len(delta) - j] for j in range(1, lags + 1))])
        q, r, pivots = qr(design, mode="economic", pivoting=True)
        diagonal = np.abs(r.diagonal())
        tolerance = np.finfo(float).eps * max(design.shape)
        if min(diagonal) <= max(diagonal) * tolerance:
            raise np.linalg.LinAlgError("Rank-deficient ADF design")
        transformed = q.T @ response
        residuals = response - q @ transformed
        rss = float(residuals @ residuals)
        if rss <= float(response @ response) * tolerance**2:
            raise np.linalg.LinAlgError("Numerically perfect ADF fit")
        return r, pivots, transformed, rss

    # All candidate regressions share the same response rows. Refit with the chosen lag.
    observations = n - 1 - maximum
    aic = [observations * log(fit(maximum, lag)[-1] / observations) + 2 * (lag + 2)
           for lag in range(maximum + 1)]
    winner, runner_up = sorted(range(maximum + 1), key=aic.__getitem__)[:2]
    r, pivots, transformed, rss = fit(winner, winner)
    coefficient = solve_triangular(r, transformed)
    level = int(np.flatnonzero(pivots == 1)[0])
    basis = np.zeros(len(coefficient))
    basis[level] = 1.
    covariance_row = solve_triangular(r.T, basis, lower=True)
    degrees_of_freedom = n - 1 - winner - len(coefficient)
    score = float(coefficient[level]) / sqrt(rss / degrees_of_freedom * (covariance_row @ covariance_row))
    p_value, limit = mackinnon_probability(score)
    return {"score": score, "lags": winner, "p": p_value, "p_limit": limit,
            "aic_candidate_maximum": maximum, "aic_runner_up_gap": aic[runner_up] - aic[winner],
            "common_sample_size": observations, "refit_sample_size": n - 1 - winner}


def kpss_reference(series, cancel):
    n = len(series)
    residuals = series - fsum(series) / n
    pilot = int(n**(2 / 9))
    energy = float(residuals @ residuals)
    products = [float(residuals[lag:] @ residuals[:-lag]) for lag in range(1, pilot + 1)]
    level = fsum([energy, *(2 * value for value in products)])
    if abs(level) <= np.finfo(float).eps * energy * (2 * pilot + 1):
        raise np.linalg.LinAlgError("Unstable KPSS pilot covariance")
    weighted = fsum(2 * lag * product for lag, product in enumerate(products, 1))
    lags = min(n - 1, int(1.1447 * abs(weighted / level)**(2 / 3) * n**(1 / 3)))
    cancel()
    # Bartlett long-run variance from the energy of zero-padded sliding sums.
    width = lags + 1
    prefix = list(accumulate(residuals.tolist(), initial=0.))
    energy = fsum((prefix[min(n, end)] - prefix[max(0, end - width)])**2 for end in range(1, n + width))
    variance = energy / (n * width)
    score = fsum(value**2 for value in prefix[1:]) / (n**2 * variance)
    p_value, limit = kpss_probability(score)
    return {"score": score, "lags": lags, "p": p_value, "p_limit": limit, "pilot_lags": pilot,
            "p_table_limits": [.01, .10]}


def stationarity_references(values, archived, cancel):
    """Compare the archived fields on the original ordered multiplier cohort."""
    cancel()
    with np.errstate(divide="ignore", invalid="ignore"):
        logged = np.log(values)
    if logged.ndim != 1 or len(logged) < 32 or not np.isfinite(logged).all():
        raise ValueError("Stationarity verification requires at least 32 finite log multipliers.")
    spread = np.ptp(logged)
    archived = archived if isinstance(archived, dict) else {}
    if not spread:
        row = check("randomness", "Archived constant series has no ADF or KPSS estimates",
                    int(archived == {"availability": "Constant series"}), 1)
        return {"status": "constant_cohort", "passed": row["passed"], "references": [row]}
    series = (logged - logged[0]) / spread
    evidence, rows = {}, []
    for name, calculate, null in (("adf", adf_reference, "Unit root"),
                                  ("kpss", kpss_reference, "Level stationarity")):
        label = name.upper()
        try:
            reference = calculate(series, cancel)
        except np.linalg.LinAlgError as error:
            return {"status": "numerically_unverified", "passed": False, "diagnostic": label,
                    "reason": str(error), "references": rows}
        evidence[name] = reference
        entry = archived.get(name)
        entry = entry if isinstance(entry, dict) else {}
        rows.append(check("randomness", f"Archived {label} null hypothesis", int(entry.get("null") == null), 1))
        rows.append(numeric_row(f"Archived {label} statistic", entry.get("score"), reference["score"],
                                absolute=2e-9, relative=2e-9))
        lags = entry.get("lags")
        rows.append(numeric_row(f"Archived {label} selected lag", lags if type(lags) is int else None,
                                reference["lags"]))
        probability = entry.get("p")
        lower, upper = (0., 1.) if name == "adf" else (.01, .10)
        if type(probability) not in (int, float) or not lower <= probability <= upper:
            probability = None
        interior = reference["p_limit"] in ("response_surface", "interpolated")
        rows.append(numeric_row(f"Archived {label} probability or limit", probability, reference["p"],
                                relative=2e-7 if interior else 0.))
    rows.append(check("randomness", "Archived KPSS reference-table note",
                      int(entry.get("p_note") == "Published reference table bounds apply"), 1))
    rows.append(check("randomness", "Archived stationarity availability", int("availability" not in archived), 1))
    return {"status": "available", **evidence, "passed": all(row["passed"] for row in rows), "references": rows}

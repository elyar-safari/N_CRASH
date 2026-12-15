"""Audit rounded and censored likelihoods for two explicit synthetic instruments."""

import argparse
from collections import Counter
import json
from math import exp, fsum, log
from pathlib import Path

import mpmath as mp
from scipy.optimize import minimize_scalar
from scipy.special import log_ndtr, logsumexp
from scipy.stats import t


from n_crash.observation_likelihood import (
    BOUNDS, COMPONENTS, COUNT, LEFT_BIN, LOCATION, MAX_ITERATIONS, MODELS, RIGHT_BIN, SEED, STUDENT_SCALE,
    TOLERANCE, VERSION, bin_bounds, component_mass, digest, fixture,
)


def log_mass(model, code, location):
    lower, upper = bin_bounds(code)
    if model == MODELS[0]:
        return component_mass(lower, upper, location, STUDENT_SCALE,
                              lambda z: t.logcdf(z, 5), lambda z: t.logsf(z, 5))
    return float(logsumexp([log(weight) + component_mass(
        lower, upper, location + center, scale, log_ndtr, lambda z: log_ndtr(-z)
    ) for weight, center, scale in COMPONENTS]))


def reference_mass(model, code, location):
    """Integrate the instrument region using high-precision tail representations."""
    lower, upper = bin_bounds(code)

    def normal_tail(z):
        return mp.erfc(z / mp.sqrt(2)) / 2

    def student_tail(z):
        half_tail = mp.betainc(mp.mpf("2.5"), mp.mpf("0.5"), 0, 5 / (5 + z*z), regularized=True) / 2
        return half_tail if z >= 0 else 1 - half_tail

    def mass(tail, center, scale):
        left = mp.log(mp.mpf(str(lower))) if lower is not None else -mp.inf
        right = mp.log(mp.mpf(str(upper))) if upper is not None else mp.inf
        lo, hi = (left - center) / scale, (right - center) / scale
        if lo >= 0:
            return tail(lo) - tail(hi)
        return tail(-hi) - tail(-lo)

    if model == MODELS[0]:
        return mass(student_tail, location, mp.mpf(str(STUDENT_SCALE)))
    return mp.fsum(mp.mpf(str(weight)) * mass(normal_tail, location + mp.mpf(str(center)), mp.mpf(str(scale)))
                   for weight, center, scale in COMPONENTS)


def fit(model, rows):
    frequencies = sorted(Counter(rows).items())

    def objective(location):
        return -fsum(count * log_mass(model, code, location) for code, count in frequencies)

    result = minimize_scalar(objective, bounds=BOUNDS, method="bounded",
                             options={"xatol": TOLERANCE, "maxiter": MAX_ITERATIONS})
    if not result.success or not BOUNDS[0] < result.x < BOUNDS[1]:
        raise ArithmeticError("The synthetic profile did not converge to an interior solution.")
    return {"model": model, "observation_codes_sha256": digest(rows), "sample_size": len(rows),
            "censor_counts": [rows.count(LEFT_BIN - 1), rows.count(RIGHT_BIN)],
            "location": float(result.x), "free_parameters": 1, "log_likelihood": -float(result.fun),
            "aic": 2 + 2 * float(result.fun), "bic": log(len(rows)) + 2 * float(result.fun),
            "optimization": {"method": "bounded scalar", "bounds": list(BOUNDS),
                             "absolute_tolerance": TOLERANCE, "iteration_limit": MAX_ITERATIONS,
                             "iterations": result.nit, "objective_calls": result.nfev,
                             "converged": bool(result.success)}}


def verify(fitted, rows):
    model = fitted["model"]
    frequencies = sorted(Counter(rows).items())
    with mp.workdps(65):
        location = mp.mpf(fitted["location"])
        codes = range(LEFT_BIN - 1, RIGHT_BIN + 1)
        masses = {code: reference_mass(model, code, location) for code in codes}
        reference = mp.fsum(count * mp.log(masses[code]) for code, count in frequencies)
        observed_error = max(abs(mp.log(mass) - log_mass(model, code, float(location)))
                             for code, mass in masses.items())

        def likelihood(value):
            return mp.fsum(count * mp.log(reference_mass(model, code, value)) for code, count in frequencies)

        # High-precision finite differences cross-check the fitted point and curvature.
        step = mp.mpf("1e-5")
        left, right = likelihood(location - step), likelihood(location + step)
        slope = (right - left) / (2 * step)
        curvature = (right + left - 2 * reference) / step**2
        grid_max = max(likelihood(mp.mpf(value) / 4) for value in range(-4, 13))

        checks = {
            "immutable_input_identity": fitted["observation_codes_sha256"] == digest(rows),
            "normalization": abs(mp.fsum(masses.values()) - 1) < mp.mpf("1e-55"),
            "distinct_supported_censor_events": rows.count(LEFT_BIN - 1) > 0 and rows.count(RIGHT_BIN) > 0,
            "all_log_bin_probabilities": observed_error < mp.mpf("2e-12"),
            "fitted_log_likelihood": abs(reference - fitted["log_likelihood"]) < mp.mpf("2e-9"),
            "aic": abs(2 - 2 * reference - fitted["aic"]) < mp.mpf("4e-9"),
            "bic": abs(mp.log(len(rows)) - 2 * reference - fitted["bic"]) < mp.mpf("4e-9"),
            "one_fitted_parameter": fitted["free_parameters"] == 1,
            "interior_stationarity": abs(slope) < mp.mpf(".0001") and curvature < 0,
            "bounded_grid": reference >= grid_max - mp.mpf("2e-9"),
            "synthetic_location": abs(location - LOCATION) < mp.mpf(".12"),
            "optimization_limits": 0 < fitted["optimization"]["objective_calls"] <= MAX_ITERATIONS
                                   and fitted["optimization"]["converged"] is True,
        }
        return {"passed": all(checks.values()), "checks": checks, "log_bin_error": float(observed_error),
                "independent_log_likelihood": float(reference), "independent_slope": float(slope),
                "independent_curvature": float(curvature)}


def extreme_normal_checks():
    results = {}
    with mp.workdps(65):
        lower, upper = exp(40), exp(40.0001)
        for name, endpoints in (("right_censor", (lower, None)), ("narrow_right_bin", (lower, upper)),
                                ("left_censor", (None, exp(-40)))):
            a, b = endpoints
            observed = component_mass(a, b, 0., 1., log_ndtr, lambda z: log_ndtr(-z))

            def survival(value):
                return mp.erfc(mp.log(mp.mpf(str(value))) / mp.sqrt(2)) / 2

            if a is None:
                mass = survival(1 / b)
            else:
                mass = survival(a) - (survival(b) if b is not None else 0)
            expected = float(mp.log(mass))
            results[name] = {"log_probability": observed, "absolute_error": abs(observed - expected),
                             "passed": abs(observed - expected) < 2e-8}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new JSON receipt file")
    output = parser.parse_args().output
    records = {}
    for model in MODELS:
        rows = fixture(model)
        saved = fit(model, rows)
        checked = verify(saved, rows)
        forged = dict(saved, aic=saved["aic"] + 1.)
        tamper = not verify(forged, rows)["checks"]["aic"]
        records[model] = {"fit": saved, "independent": checked, "altered_aic_rejected": tamper}
    extreme = extreme_normal_checks()
    payload = {"version": VERSION, "seed": SEED, "records": records, "extreme_normal_checks": extreme}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")
    passed = all(record["independent"]["passed"] and record["altered_aic_rejected"]
                 for record in records.values())
    return int(not (passed and all(row["passed"] for row in extreme.values())))


if __name__ == "__main__":
    raise SystemExit(main())

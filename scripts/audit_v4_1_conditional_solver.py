"""Check the archived conditional ARIMA objective and gradient on an immutable synthetic fixture."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import mpmath as mp
import numpy as np

from n_crash.formula_library import arima_fit
from n_crash.optimizer_evidence import OptimizerStopped


def evaluate(points, parameters, period):
    phi, theta, seasonal = (*parameters, mp.mpf(0))[:3]
    objective = mp.mpf(0)
    gradient = [mp.mpf(0) for _ in parameters]
    for row in points:
        diffs = [b-a for a, b in zip(row, row[1:])]
        error = mp.mpf(0)
        derivative = [mp.mpf(0) for _ in parameters]
        for index, difference in enumerate(diffs):
            last = diffs[index-1] if index else 0
            delayed = diffs[index-period] if period and index >= period else 0
            delayed_last = diffs[index-period-1] if period and index > period else 0
            next_error = difference - phi*last - seasonal*delayed + phi*seasonal*delayed_last - theta*error
            terms = (-last + seasonal*delayed_last, -error, -delayed + phi*delayed_last)
            derivative = [terms[j]-theta*value for j,value in enumerate(derivative)]
            error = next_error
        objective += error*error/2
        gradient = [old+error*value for old,value in zip(gradient, derivative, strict=True)]
    return objective, gradient


def verify(history, targets, period, max_evaluations=None):
    diagnostics = {}
    try:
        options = {} if max_evaluations is None else {"max_evaluations": max_evaluations}
        arima_fit(history, targets, period, diagnostics=diagnostics, **options)
    except OptimizerStopped:
        if max_evaluations is None:
            raise
    evidence = diagnostics["optimization"]
    settings, stop = evidence["settings"], evidence["stopping"]
    coefficients = stop["final_coefficients"]
    with mp.workdps(60):
        points = [list(map(mp.mpf, [*row, float(np.log(value))])) for row,value in zip(history, targets, strict=True)]
        fitted = list(map(mp.mpf, coefficients))
        objective, gradient = evaluate(points, fitted, period)
        initial, _ = evaluate(points, list(map(mp.mpf, settings["initial"])), period)
        residuals = []
        for index in range(len(fitted)):
            unit = mp.mpf("1e-12")
            left, right = fitted.copy(), fitted.copy()
            left[index] -= unit
            right[index] += unit
            finite = (evaluate(points, right, period)[0]-evaluate(points, left, period)[0])/(2*unit)
            residuals.append(abs(finite-gradient[index]))
    assert abs(float(initial)-stop["initial_cost"]) < 1e-10
    assert abs(float(objective)-stop["final_cost"]) < 1e-10 and max(residuals) < 1e-14
    lower, upper = settings["bounds"]
    assert all(lower <= estimate <= upper for estimate in coefficients)
    scaled = max(abs(float(grad))*(estimate-lower if grad > 0 else upper-estimate)
                 for estimate,grad in zip(coefficients, gradient, strict=True))
    assert abs(scaled-stop["optimality"]) < 2e-6
    if max_evaluations is None:
        assert stop["converged"] and scaled < 2e-5
    else:
        assert stop["status"] == "evaluation_limit" and stop["evaluations"] == max_evaluations
    return {"period": period, "settings": settings, "native_status": stop["status"],
            "observed_evaluations": stop["evaluations"], "initial_objective": float(initial),
            "final_objective": float(objective), "scaled_gradient": scaled,
            "maximum_gradient_difference": float(max(residuals))}


def run(output):
    generator = np.random.default_rng(784119)
    innovations = generator.normal(0, .03, 143)
    differences = innovations.copy()
    for index in range(9, len(innovations)):
        differences[index] += .53*differences[index-1]+.14*differences[index-8]+.16*innovations[index-1]
    logs = .9+np.cumsum(differences)
    history = np.asarray([logs[i-32:i] for i in range(32, len(logs))])
    targets = np.exp(logs[32:])
    history.setflags(write=False)
    targets.setflags(write=False)
    initial = sha256(history.tobytes() + targets.tobytes()).hexdigest()
    normal = [verify(history, targets, period) for period in (0, 8)]
    limited = [verify(history, targets, period, 1) for period in (0, 8)]
    assert sha256(history.tobytes() + targets.tobytes()).hexdigest() == initial
    output.write_text(json.dumps({"inputs_sha256": initial, "training_windows": len(history),
                                  "converged": normal, "budget_limited": limited}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)

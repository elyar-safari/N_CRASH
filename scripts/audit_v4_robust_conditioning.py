"""Audit existing Ridge and Huber fits on singular and heavy-tailed synthetic designs."""

import argparse
import json
from pathlib import Path

import mpmath as mp
import numpy as np

from n_crash.formula_library import TINY, linear_formula
from n_crash.linear_fit_references import fit_references, huber_objective
from n_crash.model_provenance import numeric_input_identity
from n_crash.robust_covariance import robust_covariance, robust_reference


def check_ridge(matrix, y):
    names = ("trend", "near-copy", "constant")
    fitted = linear_formula(matrix, y, names, "polynomial")
    receipt = {"method": "polynomial", "parameters": fitted.parameters, "convergence": fitted.convergence}
    archived = fit_references("polynomial", matrix, y, receipt)
    assert all(row["passed"] for row in archived)
    center = np.median(matrix, axis=0)
    scale = np.std(matrix, axis=0)
    scale[scale < TINY] = 1.
    normalized = (matrix-center)/scale
    rank = int(np.linalg.matrix_rank(np.column_stack((np.ones(len(y)), normalized))))
    actual = np.r_[fitted.parameters["intercept"] + np.asarray(fitted.parameters["coefficients"]) @ center,
                   np.asarray(fitted.parameters["coefficients"]) * scale]
    with mp.workdps(80):
        design = mp.matrix([[1, *map(mp.mpf, row)] for row in normalized.tolist()])
        response = mp.matrix(list(map(mp.mpf, y.tolist())))
        penalty = mp.diag([0, 1, 1, 1])
        optimum = mp.lu_solve(design.T*design+penalty, design.T*response)
        deviation = max(abs(mp.mpf(value) - reference) for value, reference in zip(actual.tolist(), optimum, strict=True))
    assert deviation < mp.mpf("2e-9")
    return {"training": numeric_input_identity(matrix), "response": numeric_input_identity(y),
            "unregularized_rank": rank, "coordinates_including_intercept": 4,
            "largest_high_precision_coefficient_error": float(deviation), "optimizer_references": len(archived)}


def check_huber(matrix, y):
    fitted = linear_formula(matrix, y, ("trend",), "huber", record_solver_parameters=True)
    receipt = {"method": "Huber regression", "parameters": fitted.parameters, "convergence": fitted.convergence}
    archived = fit_references("huber", matrix, y, receipt)
    assert all(row["passed"] for row in archived)
    center, std = np.median(matrix, axis=0), np.std(matrix, axis=0)
    x = (matrix-center)/std
    coefficient = np.asarray(fitted.parameters["coefficients"])
    intercept = fitted.parameters["intercept"] + coefficient @ center
    scale = fitted.parameters["scale"]
    objective, gradient = huber_objective(x, y, coefficient*std, intercept, scale, 1.35, .0001)
    with mp.workdps(65):
        xs, ys = list(map(mp.mpf, x[:,0].tolist())), list(map(mp.mpf, y.tolist()))
        point = list(map(mp.mpf, ((coefficient*std)[0], intercept, scale)))
        eps, alpha = mp.mpf("1.35"), mp.mpf(".0001")

        def loss(a, b, s):
            residuals = [abs(u - a*t - b) for t, u in zip(xs, ys, strict=True)]
            return len(xs)*s + mp.fsum(r*r/s if r <= eps*s else eps*(2*r-eps*s) for r in residuals) + alpha*a*a

        step = mp.mpf("1e-11")
        reference_gradient = []
        for i in range(3):
            left, right = point.copy(), point.copy()
            left[i] -= step
            right[i] += step
            reference_gradient.append((loss(*right)-loss(*left))/(2*step))
        error = max(abs(actual-reference) for actual, reference in zip(gradient, reference_gradient, strict=True))
        assert error < mp.mpf("2e-8") and abs(objective-loss(*point)) < mp.mpf("2e-9")
    covariance = robust_covariance(matrix[:,0], y)
    assert covariance["independent_reference"]["passed"]
    altered = dict(covariance, influence=dict(covariance["influence"], maximum_absolute_change=3.))
    assert not robust_reference(matrix[:,0], y, altered)["passed"]
    return {"training": numeric_input_identity(matrix), "response": numeric_input_identity(y),
            "objective": objective, "scale": scale, "optimizer_references": len(archived),
            "maximum_absolute_gradient_error": float(error), "robust_covariance_reference": True,
            "forged_influence_rejected": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new receipt JSON file")
    destination = parser.parse_args().output
    x = np.linspace(-1, 1, 201)
    y = 3+2*x+.1*np.sin(13*x)
    y.flags.writeable = False
    results = {}
    for name, offset in (("near_singular", 1e-10), ("exact_singular", 0.)):
        design = np.column_stack((x, x+offset*np.sin(2*x), np.ones(len(x))))
        design.flags.writeable = False
        results[name] = check_ridge(design, y)
    robust_y = y+np.random.default_rng(86577).standard_t(2, len(x))*.18
    robust_y[[8, 147]] += [130., -110.]
    robust_y.flags.writeable = False
    design = x[:,None]
    design.flags.writeable = False
    results["heavy_tailed_huber"] = check_huber(design, robust_y)
    with destination.open("x", encoding="utf-8") as stream:
        json.dump(results, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()

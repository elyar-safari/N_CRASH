"""Independent conditioning and cancellation checks against the exact Windows project bytecode."""

import argparse
from contextlib import closing
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sqlite3
import sys
from time import sleep
from unittest.mock import patch

from hmmlearn.hmm import CategoricalHMM
import mpmath as mp
import numpy as np

from scripts.audit_v4_1_point_hmm_exact import FrozenProject, bounded_formula_check, fit_check


def number(value):
    return mp.mpf(float(value))


def spline_basis(x, knots):
    x = min(max(number(x), knots[2]), knots[-3])
    values = [mp.mpf(left <= x < right) for left, right in zip(knots, knots[1:])]
    for degree in (1, 2):
        values = [((x - knots[i]) * values[i] / (knots[i + degree] - knots[i])
                   if knots[i + degree] != knots[i] else 0)
                  + ((knots[i + degree + 1] - x) * values[i + 1] / (knots[i + degree + 1] - knots[i + 1])
                     if knots[i + degree + 1] != knots[i + 1] else 0)
                  for i in range(len(values) - 1)]
    assert abs(sum(values) - 1) < mp.mpf("1e-60")
    return values[:-1]


def spline_check():
    from n_crash.adaptive_time import smoothed

    coordinate = np.linspace(-1, 1, 28)
    queries = np.array([[-1.2, -1.2], [-1., -1.], [0., 0.], [1., 1.], [1.2, 1.2]])
    target = np.exp(.45 + .2 * coordinate + .1 * np.sin(4 * coordinate))
    results = []
    for separation in (0., 1e-11):
        design = np.column_stack((coordinate, coordinate + separation * np.cos(3 * coordinate)))
        design.flags.writeable = queries.flags.writeable = target.flags.writeable = False
        fingerprint = sha256(design.tobytes() + target.tobytes() + queries.tobytes()).hexdigest()
        fitted = smoothed("splines", design, target, [0, 1], ["calendar1", "calendar2"])
        state, optimizer = fitted.parameters, fitted.convergence["optimization"]
        assert optimizer["settings"]["ridge"]["alpha"] == 10.
        knots = [list(map(number, column)) for column in state["knots"]]

        def matrix(values):
            return mp.matrix([sum((spline_basis(value, k) for value, k in zip(row, knots, strict=True)), [])
                              for row in values])

        training = matrix(design)
        scoring = matrix(queries)
        response = mp.matrix([mp.log(number(y)) for y in target])
        means = mp.matrix([mp.fsum(training[:, col]) / training.rows for col in range(training.cols)])
        y_mean = mp.fsum(response) / len(response)
        centered = training - mp.ones(training.rows, 1) * means.T
        normal = centered.T * centered + 10 * mp.eye(training.cols)
        weights = mp.lu_solve(normal, centered.T * (response - y_mean * mp.ones(len(response), 1)))
        intercept = y_mean - mp.fdot(means, weights)
        frozen = mp.matrix([number(state["intercept"]), *map(number, state["coefficients"])])
        augmented = mp.ones(training.rows, 1)
        augmented = mp.matrix([[augmented[row, 0], *training[row, :]] for row in range(training.rows)])

        def objective(parameters):
            residual = augmented * parameters - response
            return (mp.fdot(residual, residual) + 10 * mp.fdot(parameters[1:], parameters[1:])) / 2

        analytical = augmented.T * (augmented * frozen - response) + mp.matrix([0, *(10 * value for value in frozen[1:])])
        precision = gradient_error(objective, frozen, analytical)
        expected = [mp.exp(intercept + mp.fdot(scoring[row, :], weights)) for row in range(scoring.rows)]
        predicted, flags = fitted.predict(queries, None)
        coefficients = max(abs(a - b) for a, b in zip(frozen, (intercept, *weights), strict=True))
        prediction = max(abs(a - number(b)) for a, b in zip(expected, predicted, strict=True))
        stationarity = max(map(abs, analytical))
        assert coefficients < mp.mpf("1e-12") and prediction < mp.mpf("1e-12") and not flags.any()
        assert stationarity < mp.mpf("1e-11") and precision < mp.mpf("1e-40")
        assert sha256(design.tobytes() + target.tobytes() + queries.tobytes()).hexdigest() == fingerprint
        results.append({"coordinate_perturbation": separation, "training_rows": len(target), "scoring_rows": len(queries),
                        "objective": float(objective(frozen)), "coefficient_error": float(coefficients),
                        "prediction_error": float(prediction), "stationarity": float(stationarity),
                        "analytical_numerical_gradient_error": float(precision), "fixture_sha256": fingerprint,
                        "native_status": optimizer["stopping"]["status"]})
    return results


def gradient_error(objective, fitted, analytical):
    errors = []
    step = mp.mpf("1e-16")
    for index, value in enumerate(analytical):
        minus, plus = fitted.copy(), fitted.copy()
        minus[index] -= step
        plus[index] += step
        errors.append(abs((objective(plus) - objective(minus)) / (2 * step) - value))
    return max(errors)


def bayes_check():
    from n_crash.bayesian_predictive import restore_posterior
    from n_crash.formula_library import linear_formula

    x = np.linspace(-1, 1, 41)
    target = 3.5 + .4 * x + .12 * np.cos(9 * x)
    queries = np.array([[-1.1, -1.1, 2.], [.3, .3, 2.], [1.2, 1.2, 2.]])
    names = ["date1", "date2", "constant"]
    results = []
    for separation in (0., 1e-12):
        design = np.column_stack((x, x + separation * np.sin(x), np.full_like(x, 2.)))
        design.flags.writeable = target.flags.writeable = queries.flags.writeable = False
        fingerprint = sha256(design.tobytes() + target.tobytes() + queries.tobytes()).hexdigest()
        fitted = linear_formula(design, target, names, "bayes")
        state = fitted.convergence["posterior"]
        posterior = restore_posterior(state, fitted.parameters, names, fitted.convergence)
        offset = mp.matrix([mp.fsum(map(number, column)) / len(target) for column in design.T])
        median = [sorted(map(number, column))[len(target) // 2] for column in design.T]
        spread = [mp.sqrt(mp.fsum((number(value) - mean)**2 for value in column) / len(target)) or mp.mpf(1)
                  for column, mean in zip(design.T, offset, strict=True)]
        assert all(abs(a - number(b)) < mp.mpf("1e-14") for a, b in zip(spread, state["population_scale"], strict=True))
        centered = mp.matrix([[(number(value) - offset[j]) / spread[j] for j, value in enumerate(row)] for row in design])
        ym = mp.fsum(map(number, target)) / len(target)
        response = mp.matrix([number(y) - ym for y in target])
        rho, tau = number(state["noise_precision"]), number(state["coefficient_precision"])
        rhs = rho * centered.T * response
        precision = rho * centered.T * centered + tau * mp.eye(3)
        eigenvalues = mp.eigsy(precision, eigvals_only=True)
        assert min(eigenvalues) > 0
        fitted_beta = mp.matrix([number(value) * scale for value, scale in zip(posterior.coefficients, spread, strict=True)])
        analytical = precision * fitted_beta - rhs

        def objective(weights):
            residual = centered * weights - response
            return (rho * mp.fdot(residual, residual) + tau * mp.fdot(weights, weights)) / 2

        derivative = gradient_error(objective, fitted_beta, analytical)
        maximum = mp.mpf(0)
        for factor in (.5, 1., 2.):
            conditional = rho * centered.T * centered + number(factor) * tau * mp.eye(3)
            covariance = conditional**-1
            weights = mp.lu_solve(conditional, rhs)
            locations, scales = posterior.predict(queries, prior_factor=factor)
            for query, observed, scale in zip(queries, locations, scales, strict=True):
                shifted = mp.matrix([(number(value) - offset[j]) / spread[j] for j, value in enumerate(query)])
                scaled = mp.matrix([(number(value) - median[j]) / spread[j] for j, value in enumerate(query)])
                expected_mean = ym + mp.fdot(shifted, weights)
                expected_sd = mp.sqrt(mp.fdot(scaled, covariance * scaled) + 1 / rho)
                maximum = max(maximum, abs(expected_mean - number(observed)), abs(expected_sd - number(scale)))
        stationarity = max(map(abs, analytical))
        assert maximum < mp.mpf("1e-9") and stationarity < mp.mpf("1e-9") and derivative < mp.mpf("1e-40")
        assert sha256(design.tobytes() + target.tobytes() + queries.tobytes()).hexdigest() == fingerprint
        results.append({"coordinate_perturbation": separation, "training_rows": len(target), "prior_factors": [.5, 1., 2.],
                        "condition_number": float(max(eigenvalues) / min(eigenvalues)),
                        "conditional_objective": float(objective(fitted_beta)), "stationarity": float(stationarity),
                        "predictive_mean_or_sd_error": float(maximum), "analytical_numerical_gradient_error": float(derivative),
                        "fixture_sha256": fingerprint})
    return results


def worker_checks(source, destination):
    from n_crash import experiments, registry_eval
    from n_crash.registry_history import groups, open_study
    from n_crash.v4_reports import export
    from n_crash.v4_verification import verify

    fingerprint = digest(source)
    assert not destination.exists()
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as old, closing(sqlite3.connect(destination)) as copy:
        old.backup(copy)
    dataset = next(row["dataset"] for row in experiments.jobs(destination) if row["method"] == registry_eval.METHOD)
    config = registry_eval.Configuration((("model:Hidden Markov model", "1"),),
                                         evaluation_version=registry_eval.POINT_SEQUENCE_VERSION,
                                         feature_groups=("multipliers",))
    job = experiments.create(destination, "Disposable HMM cancellation", registry_eval.METHOD, dataset=dataset, config=config)
    experiments.request(destination, job, "queued")
    original = CategoricalHMM._do_mstep
    completed = []

    def cancel(model, statistics):
        original(model, statistics)
        completed.append(model.monitor_.iter + 1)
        if len(completed) == 1:
            experiments.request(destination, job, "cancelling")
            sleep(.45)

    with patch.object(CategoricalHMM, "_do_mstep", cancel):
        assert experiments.run_one(destination) == job
    record = experiments.read(destination, job)
    assert record["experiment"]["state"] == "cancelled" and record["result"] is None and completed == [1]
    normal = experiments.create(destination, "Verified point HMM", registry_eval.METHOD, dataset=dataset, config=config)
    experiments.request(destination, normal, "queued")
    assert experiments.run_one(destination) == normal
    proof = verify(destination, normal)
    reopened, archived_proof = open_study(destination, normal)
    assert proof["passed"] and archived_proof["passed"] and proof["result_sha256"] == reopened["result_sha256"]
    candidate, = groups(reopened)["multiplier"]["candidates"]
    assert candidate["status"] == "Evaluated" and candidate["convergence"]["optimization"]["stopping"]["tolerance_met"]
    export_file = destination.with_suffix(".report.json")
    export(destination, normal, export_file)
    report = json.loads(export_file.read_bytes())
    assert report["verification"]["passed"] and open_study(destination, normal)[0]["result_sha256"] == proof["result_sha256"]
    assert digest(source) == fingerprint
    return {"source_archive_sha256": fingerprint, "state": "cancelled", "completed_em_iterations": completed,
            "result_archived": False, "native_iteration_inner_interrupt": False,
            "successful_job": {"configuration_version": config.evaluation_version,
                               "feature_contract_version": candidate["feature_contract"]["version"],
                               "result_sha256": proof["result_sha256"], "export_sha256": digest(export_file),
                               "passed_references": sum(row["passed"] for row in proof["references"]),
                               "archived_verification_reopened": True}}


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity", type=Path)
    parser.add_argument("fixture_archive", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    receipt = json.loads(options.identity.read_bytes())
    binary = Path(receipt["executable"])
    assert digest(binary) == receipt["executable_sha256"]
    assert not any(name == "n_crash" or name.startswith("n_crash.") for name in sys.modules)
    sys.meta_path.insert(0, FrozenProject(binary))
    with mp.workdps(70):
        results = {"calendar_spline": spline_check(), "bayesian_conditioning": bayes_check()}
    results.update(precision_digits=70, executable_sha256=digest(binary), prior_point_hmm_controls=fit_check(),
                   prior_bounded_formula_controls=bounded_formula_check(), worker_cancellation=worker_checks(
                       options.fixture_archive, options.output.with_suffix(".sqlite3")))
    options.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()

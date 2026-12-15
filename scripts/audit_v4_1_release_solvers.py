"""Independently check exact packaged spline and Native discovery on synthetic inputs."""

import argparse
from bisect import bisect_right
from copy import deepcopy
from dataclasses import asdict
from hashlib import file_digest
import json
from pathlib import Path
import sys
from threading import Event

import mpmath as mp
import numpy as np

from scripts.audit_v4_1_point_hmm_exact import FrozenProject


def assert_rejected(operation, reason, exception=ValueError):
    try:
        operation()
    except exception as error:
        assert reason in str(error), str(error)
    else:
        raise AssertionError(f"Expected rejection: {reason}")


def within(value, tolerance):
    assert value <= mp.mpf(tolerance), (str(value), tolerance)
    return float(value)


def spline_coefficients(x, y):
    """Solve the knot second derivatives using continuity and not-a-knot conditions."""
    widths = [right - left for left, right in zip(x, x[1:])]
    n = len(x)
    system = mp.matrix(n)
    target = mp.matrix(n, 1)
    system[0, 0], system[0, 1], system[0, 2] = -widths[1], widths[0] + widths[1], -widths[0]
    system[n - 1, n - 3], system[n - 1, n - 2], system[n - 1, n - 1] = (
        -widths[-1], widths[-2] + widths[-1], -widths[-2]
    )
    for index in range(1, n - 1):
        left, right = widths[index - 1], widths[index]
        system[index, index - 1], system[index, index], system[index, index + 1] = left, 2 * (left + right), right
        target[index] = 6 * ((y[index + 1] - y[index]) / right - (y[index] - y[index - 1]) / left)
    second = mp.lu_solve(system, target)
    return [((second[i + 1] - second[i]) / (6 * width), second[i] / 2,
             (y[i + 1] - y[i]) / width - width * (2 * second[i] + second[i + 1]) / 6, y[i])
            for i, width in enumerate(widths)]


def spline_values(x, coefficients, point):
    index = min(bisect_right(x, point) - 1, len(coefficients) - 1)
    delta = point - x[index]
    a, b, c, d = coefficients[index]
    return ((a * delta + b) * delta + c) * delta + d, (3 * a * delta + 2 * b) * delta + c


def spline_fixture(expression, exact, bounds):
    from n_crash.formula_builder import Formula, spline_preview

    receipt = spline_preview(Formula("Independent spline fixture", expression), *bounds)
    knots = tuple(map(mp.mpf, receipt["knots"]))
    grid = tuple(map(mp.mpf, receipt["x"]))
    assert len(knots) == 17 and len(grid) == 401 and not any(receipt["guarded"])
    assert knots[0] == grid[0] == bounds[0] and knots[-1] == grid[-1] == bounds[1]
    assert np.array_equal(receipt["knots"], np.linspace(*bounds, 17))
    assert np.array_equal(receipt["x"], np.linspace(*bounds, 401))
    coefficients = spline_coefficients(knots, tuple(exact(x) for x in knots))
    native_coefficients = zip(*receipt["coefficients"], strict=True)
    coefficient_error = max(abs(value - observed) for native, reference in zip(native_coefficients, coefficients, strict=True)
                            for observed, value in zip(native, reference, strict=True))
    independent = [spline_values(knots, coefficients, point) for point in grid]
    values, derivatives = zip(*independent, strict=True)
    value_error = max(abs(reference - actual) for reference, actual in zip(values, receipt["values"], strict=True))
    derivative_error = max(abs(reference - actual) for reference, actual in zip(derivatives, receipt["derivative"], strict=True))
    sampled_error = max(abs(predicted - exact(point)) for point, predicted in zip(grid, values, strict=True))
    for knot in knots:
        assert abs(spline_values(knots, coefficients, knot)[0] - exact(knot)) < mp.mpf("1e-75")
    return {"expression": expression, "bounds": bounds, "knots": len(knots), "grid_points": len(grid),
            "coefficient_max_abs_error": within(coefficient_error, "3e-12"),
            "value_max_abs_error": within(value_error, "2e-14"),
            "derivative_max_abs_error": within(derivative_error, "2e-13"),
            "maximum_sampled_approximation_error": float(sampled_error),
            "sampled_error_summary_abs_error": within(abs(sampled_error - receipt["maximum_sampled_error"]), "2e-14")}


def spline_checks():
    from n_crash.formula_builder import Formula, spline_preview

    cubic = spline_fixture("x*x*x - 2*x + 1", lambda x: x**3 - 2*x + 1, (-1.5, 1.5))
    wave = spline_fixture("sin(x) + x/2", lambda x: mp.sin(x) + x/2, (-1.3, 1.7))
    assert cubic["maximum_sampled_approximation_error"] < 1e-75
    assert 0 < wave["maximum_sampled_approximation_error"] < 1e-4
    assert_rejected(lambda: spline_preview(Formula("Invalid knot", "log(x)"), -1, 1), "unguarded values at every knot")
    assert_rejected(lambda: spline_preview(Formula("Interior pole", "1/(x - 0.005)"), 0, 2), "undefined or guarded value")
    assert_rejected(lambda: spline_preview(Formula("Reversed bounds", "x"), 2, 1), "ordered bounds")
    return {"controls": [cubic, wave], "knot_domain_rejected": True, "interior_pole_rejected": True,
            "reversed_bounds_rejected": True, "coefficient_tolerance": 3e-12, "value_tolerance": 2e-14,
            "derivative_tolerance": 2e-13}


def native_discovery():
    from n_crash.automatic_discovery import Configuration, candidate, execute, prepare
    from n_crash.discovery_archive import independent_review
    from n_crash.model_provenance import state_digest
    from n_crash.research_control import ResearchCancelled

    config = Configuration(fixture="polynomial", candidates=24)
    _, columns, partitions, _, input_identity = prepare(None, None, config, lambda: None)
    for design, response in partitions:
        design.flags.writeable = response.flags.writeable = False
    snapshot = tuple((x.tobytes(), y.tobytes()) for x, y in partitions)
    variable = ("var", "x")
    square = ("mul", variable, variable)
    cube = ("mul", variable, square)
    result = execute(None, None, config)
    result["configuration"] = asdict(config)
    findings = result["calculation"]["findings"]
    assert findings["inputs"] == input_identity and findings["status"] == "completed"
    assert findings["stop"] == "candidate_space_exhausted"
    item = next(item for item in findings["candidates"] if tuple(item["basis_trees"]) == (variable, square, cube))
    archive = {"experiment": {"dataset": None}, "result": result, "result_sha256": state_digest(result)}
    assert independent_review(None, archive, asdict(config), None)["passed"]
    direct = objective_checks(item, partitions, (1, 2, 3))
    inexact = candidate((variable, square), partitions, columns)
    truncated = objective_checks(inexact, partitions, (1, 2))
    assert direct["residual_sum_squares"] < 1e-25 and truncated["residual_sum_squares"] > 1

    # Two columns become identical at the rank cutoff. Both controls use the actual packaged SVD.
    original_design, original_response = partitions[0]
    narrow = np.column_stack((original_design[:, 0], original_design[:, 0] + 1e-16 * original_design[:, 0]**2))
    narrow.flags.writeable = False
    rank_error = "rank deficient"
    assert_rejected(lambda: candidate((variable, variable), partitions, columns), rank_error)
    assert_rejected(lambda: candidate((variable, ("var", "z")), ((narrow, original_response), *partitions[1:]),
                                      ("x", "z")), rank_error)
    assert_rejected(lambda: candidate((("log", variable),), partitions, columns), "domain protection")

    limited = execute(None, None, Configuration(fixture="polynomial", candidates=1))
    stopping = limited["calculation"]["findings"]
    assert (stopping["attempted"], stopping["stop"]) == (1, "candidate_budget")
    stopped = Event()
    stopped.set()
    assert_rejected(lambda: execute(None, None, config, cancel=stopped), "cancelled", ResearchCancelled)
    assert_rejected(lambda: independent_review(None, archive, asdict(config), stopped), "cancelled", ResearchCancelled)

    for change in ("residual", "holdout"):
        altered = deepcopy(archive)
        bad_item = next(candidate for candidate in altered["result"]["calculation"]["findings"]["candidates"]
                        if candidate["identity"] == item["identity"])
        if change == "residual":
            bad_item["fit"]["residual_sum_squares"] += 1
        else:
            bad_item["estimates"][0] += 0.5
        altered["result_sha256"] = state_digest(altered["result"])
        assert altered["result_sha256"] != archive["result_sha256"]
        assert not independent_review(None, altered, asdict(config), None)["passed"]
    assert snapshot == tuple((x.tobytes(), y.tobytes()) for x, y in partitions)
    return {"versioned_fixture_fingerprint": result["dataset"]["fingerprint"], "archived_result_sha256": archive["result_sha256"],
            "full_basis": direct, "truncated_basis": truncated, "native_search_stop": findings["stop"],
            "candidate_budget_stop": stopping["stop"], "duplicate_rank_rejected": True, "near_rank_rejected": True,
            "guarded_basis_rejected": True, "cancel_search_checkpoint": True, "cancel_reference_checkpoint": True,
            "resealed_objective_tamper_rejected": True, "resealed_holdout_tamper_rejected": True}


def objective_checks(item, partitions, degrees):
    def rows(design):
        return [[mp.mpf(1), *(mp.mpf(float(row[0]))**degree for degree in degrees)] for row in design]

    x, y = partitions[0]
    design = mp.matrix(rows(x))
    target = mp.matrix([mp.mpf(float(value)) for value in y])
    reference = mp.lu_solve(design.T * design, design.T * target)
    saved = mp.matrix(item["coefficients"])

    def loss(beta):
        return mp.fsum(residual**2 for residual in design * beta - target)

    gradient = 2 * design.T * (design * saved - target)
    step = mp.mpf("1e-24")
    finite = []
    for index in range(len(saved)):
        delta = mp.matrix(len(saved), 1)
        delta[index] = step
        finite.append((loss(saved + delta) - loss(saved - delta)) / (2 * step))
    receipt = item["fit"]
    assert receipt["stop"] == "direct_full_rank_solution" and receipt["rank"] == len(saved)
    assert receipt["settings"]["effective_rcond"] == max(len(y), len(saved)) * np.finfo(np.float64).eps
    sse = loss(reference)
    check = {"basis_degree": list(degrees), "training_rows": len(y), "rank": receipt["rank"],
             "coefficient_max_abs_error": within(max(abs(a - b) for a, b in zip(saved, reference, strict=True)), "2e-13"),
             "residual_sum_squares": float(sse),
             "archived_objective_abs_error": within(abs(sse - receipt["residual_sum_squares"]), "8e-13"),
             "gradient_over_row_count_max_abs": within(max(map(abs, gradient)) / len(y), "2e-13"),
             "analytic_numeric_gradient_max_abs_error": within(max(abs(a - b) for a, b in zip(finite, gradient, strict=True)), "1e-51")}
    if "estimates" in item:
        holdout, actual = partitions[-1]
        estimates = mp.matrix(rows(holdout)) * reference
        errors = [abs(estimate - float(target)) for estimate, target in zip(estimates, actual, strict=True)]
        check.update(holdout_rows=len(actual), holdout_protection_count=item["protection"].count(True),
                     holdout_max_abs_delta=within(max(abs(estimate - saved) for estimate, saved
                                                      in zip(estimates, item["estimates"], strict=True)), "2e-13"),
                     holdout_mae_delta=within(abs(mp.fsum(errors) / len(errors) - item["mae"]), "2e-13"))
        assert not any(item["protection"])
    return check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identity", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    identity = json.loads(args.identity.read_bytes())
    executable = Path(identity["executable"])
    with executable.open("rb") as source:
        fingerprint = file_digest(source, "sha256").hexdigest()
    assert fingerprint == identity["executable_sha256"]
    assert not any(name == "n_crash" or name.startswith("n_crash.") for name in sys.modules)
    loader = FrozenProject(executable)
    sys.meta_path.insert(0, loader)
    mp.mp.dps = 80
    receipt = {"executable_sha256": fingerprint, "reference_decimal_digits": mp.mp.dps,
               "formula_builder_spline": spline_checks(), "native_discovery_fit": native_discovery(),
               "exact_project_modules": sorted(loader.loaded)}
    args.output.write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

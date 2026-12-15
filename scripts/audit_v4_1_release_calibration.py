"""Verify frozen benchmark calibration and stacking against independent objective references."""

from argparse import ArgumentParser
from bisect import bisect_right
from dataclasses import replace
from fractions import Fraction
from hashlib import file_digest
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import mpmath as mp
import numpy as np
from threadpoolctl import threadpool_limits

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.audit_v4_1_release_solvers import assert_rejected, within


STACK = "Stacked logistic regression"
PLATT = "Platt calibration"
ISOTONIC = "Isotonic calibration"


def sigmoid(value):
    return 1 / (1 + mp.exp(-value)) if value >= 0 else mp.exp(value) / (1 + mp.exp(value))


def logistic_reference(state, x, y, holdout, expected):
    c = mp.mpf(state["c"])
    design = mp.matrix([[mp.mpf(1), *map(mp.mpf, row)] for row in x.tolist()])
    labels = mp.matrix(y.astype(int).tolist())
    native = mp.matrix([*state["intercept"], *state["coefficients"][0]])
    diagonal = mp.diag([mp.mpf(0)] + [1 / c] * (len(native) - 1))

    def gradient(beta, probabilities):
        return design.T * (probabilities - labels) + diagonal * beta

    def objective(beta):
        logits = design * beta
        return mp.fsum(max(t, 0) + mp.log1p(mp.exp(-abs(t))) - label * t
                       for t, label in zip(logits, labels, strict=True)) + (beta.T * diagonal * beta)[0] / 2

    def probabilities(beta):
        return mp.matrix([sigmoid(value) for value in design * beta])

    direction = gradient(native, probabilities(native))
    step = mp.mpf("1e-20")
    numerical = []
    for index in range(len(native)):
        delta = mp.matrix(len(native), 1)
        delta[index] = step
        numerical.append((objective(native + delta) - objective(native - delta)) / (2 * step))

    reference = mp.matrix(len(native), 1)
    for _ in range(30):
        p = probabilities(reference)
        score = gradient(reference, p)
        if max(map(abs, score)) < mp.mpf("1e-68"):
            break
        weighted = mp.matrix([[value * p[i] * (1 - p[i]) for value in design[i, :]] for i in range(len(y))])
        reference -= mp.lu_solve(design.T * weighted + diagonal, score)
    else:
        raise AssertionError("Independent Newton reference did not converge.")

    holdout_design = mp.matrix([[mp.mpf(1), *map(mp.mpf, row)] for row in holdout.tolist()])
    replay = [sigmoid(value) for value in holdout_design * native]
    optimum = [sigmoid(value) for value in holdout_design * reference]
    settings = state["optimization"]["settings"]
    stopping = state["optimization"]["stopping"]
    assert settings["solver"] == "lbfgs" and settings["fit_intercept"] and settings["class_weight"] is None
    assert state["classes"] == [False, True] and state["iteration_limit"] == settings["max_iter"] == 200
    assert state["tolerance"] == settings["tol"] == 1e-4 and settings["C"] == state["c"]
    assert state["iterations"][0] < 200 and not stopping["convergence_warnings"]
    assert stopping["iteration_limit_reached"] is False
    return {"training_rows": len(y), "holdout_rows": len(expected), "C": float(c), "native_stop": stopping["status"],
            "iterations": state["iterations"], "reference_gradient_tolerance": 1e-68,
            "reference_vs_native_objective_gap": within(abs(objective(native) - objective(reference)), "5e-5"),
            "native_gradient_over_row_count": within(max(map(abs, direction)) / len(y), "1e-4"),
            "analytic_vs_central_gradient_abs_error": within(max(abs(a - b) for a, b in zip(numerical, direction, strict=True)), "1e-35"),
            "native_holdout_replay_max_abs_error": within(max(abs(a - b) for a, b in zip(replay, expected, strict=True)), "3e-15"),
            "reference_optimum_holdout_max_abs_delta": within(max(abs(a - b) for a, b in zip(optimum, expected, strict=True)), "8e-4")}


def pool_adjacent(x, labels):
    knots = sorted(set(x))
    counts = [x.count(knot) for knot in knots]
    successes = [sum(label for value, label in zip(x, labels, strict=True) if value == knot) for knot in knots]
    blocks = []
    for index, (count, success) in enumerate(zip(counts, successes, strict=True)):
        blocks.append((index, index + 1, count, success))
        while len(blocks) > 1 and Fraction(blocks[-2][3], blocks[-2][2]) >= Fraction(blocks[-1][3], blocks[-1][2]):
            left, right = blocks[-2:]
            blocks[-2:] = [(left[0], right[1], left[2] + right[2], left[3] + right[3])]
    fitted = [Fraction(success, count) for start, end, count, success in blocks for _ in range(start, end)]
    cumulative = Fraction(0)
    for index, (fit, count, success) in enumerate(zip(fitted, counts, successes, strict=True)):
        cumulative += success - count * fit
        assert 0 <= fit <= 1 and cumulative >= 0
        if index == len(fitted) - 1 or fit < fitted[index + 1]:
            assert cumulative == 0
    return knots, fitted, len(blocks), sum((label - fitted[bisect_right(knots, value) - 1]) ** 2
                                         for value, label in zip(x, labels, strict=True))


def isotonic_reference(state, x, y, holdout, expected):
    knots, fitted, groups, loss = pool_adjacent(x.tolist(), y.astype(int).tolist())
    kept = [i for i, fit in enumerate(fitted) if not 0 < i < len(fitted) - 1 or fitted[i - 1] != fit or fit != fitted[i + 1]]
    assert [knots[i] for i in kept] == state["inputs"]
    np.testing.assert_allclose([float(fitted[i]) for i in kept], state["outputs"], atol=2e-15, rtol=0)
    receipt = state["optimization"]
    assert receipt["settings"]["training_rows"] == len(y) and receipt["settings"]["effective"]["out_of_bounds"] == "clip"
    assert receipt["stopping"]["status"] == "pool_adjacent_violators_solution"
    assert receipt["stopping"]["knots"] == len(kept)

    def predict(value):
        if value <= knots[0]:
            return float(fitted[0])
        if value >= knots[-1]:
            return float(fitted[-1])
        index = bisect_right(knots, value) - 1
        share = (Fraction(value) - Fraction(knots[index])) / (Fraction(knots[index + 1]) - Fraction(knots[index]))
        return float((1 - share) * fitted[index] + share * fitted[index + 1])

    assert predict(knots[0] - 1) == float(fitted[0]) and predict(knots[-1] + 1) == float(fitted[-1])
    errors = [abs(predict(value) - actual) for value, actual in zip(holdout, expected, strict=True)]
    delta = max(errors)
    assert delta < 2e-15
    return {"training_rows": len(x), "tied_scores": len(x) - len(knots), "pooled_blocks": groups, "knots": len(kept),
            "exact_primal_and_complementarity": True, "least_squares": str(loss), "scope": "exact rational reference",
            "holdout_rows": len(expected), "holdout_max_abs_error": delta, "outside_range_clip_checked": True}


def run(fixture):
    from n_crash import research_models
    from n_crash.benchmark_replay import restore_benchmark
    from n_crash.formula_lab import synthetic_rounds
    from n_crash.research import save_run
    from n_crash.research_control import ResearchCancelled
    from n_crash.research_data import fingerprint, utc_text
    from n_crash.storage import initialize

    source = synthetic_rounds("known", 19, 420)
    starts = (source[0].start + i * 15_000_000 for i in range(len(source)))
    rounds = tuple(replace(row, start=start, crash=start + 2_000_000, available=start + 3_000_000,
                           session=1 + (i == 380))
                   for i, (row, start) in enumerate(zip(source, starts, strict=True)))
    cohort = fingerprint(rounds)
    logistic_training = {}

    def record_logistic(model, x, y):
        if isinstance(model, research_models.LogisticRegression):
            a, b = x.copy(), y.copy()
            a.flags.writeable = b.flags.writeable = False
            logistic_training[model.C] = a, b
        return fit_original(model, x, y)

    from sklearn.isotonic import IsotonicRegression

    calibration = []

    class ObservedIsotonic(IsotonicRegression):
        def fit(self, x, y, sample_weight=None):
            a, b = x.copy(), y.copy()
            a.flags.writeable = b.flags.writeable = False
            calibration.append((a, b))
            return super().fit(x, y, sample_weight)

    fit_original = research_models.fit_with_solver_observations
    with (patch.object(research_models, "fit_with_solver_observations", record_logistic),
          patch.object(research_models, "IsotonicRegression", ObservedIsotonic),
          threadpool_limits(limits=1)):
        result = research_models.benchmark(rounds, 2.)
    assert result["status"] == "completed" and result["audit"]["passed"]
    initialize(fixture)
    archive = save_run(fixture, {**result, "dataset": {"rounds": len(rounds), "sha256": cohort,
                       "cutoff": utc_text(rounds[-1].available)}}, {"seed": 42, "threshold": 2.}, research_models.MODEL_VERSION)
    with fixture.open("rb") as stream:
        before = file_digest(stream, "sha256").hexdigest()
    models = result["fitted_models"]
    held = result["holdout_replay"]["probabilities"]
    picked = np.asarray(held[models[PLATT]["source"]])
    from math import log

    log_odds = np.array([[log(value / (1 - value))] for value in np.clip(picked, 1e-8, 1 - 1e-8)])
    np.testing.assert_allclose(logistic_training[1.][0].ravel(),
                               [log(value / (1 - value)) for value in np.clip(calibration[0][0], 1e-8, 1 - 1e-8)],
                               rtol=1e-15, atol=2e-16)
    output = {STACK: logistic_reference(models[STACK], *logistic_training[.3],
                                       np.column_stack([held[name] for name in models[STACK]["components"]]), held[STACK]),
              PLATT: logistic_reference(models[PLATT], *logistic_training[1.], log_odds, held[PLATT]),
              ISOTONIC: isotonic_reference(models[ISOTONIC], *calibration[0], picked, held[ISOTONIC])}
    # The main fixture may select a constant benchmark baseline. Exact tie pooling and strict interior interpolation
    # also run through the archived isotonic state writer using an intentionally nonmonotone controlled response.
    x_control = np.array([0., 0., .2, .4, .4, .6, .8, 1., 1.])
    y_control = np.array([0, 0, 1, 0, 1, 0, 1, 1, 1])
    probe = np.array([-1., 0., .1, .5, .7, .85, 1., 2.])
    x_control.flags.writeable = y_control.flags.writeable = probe.flags.writeable = False
    fitted = ObservedIsotonic(out_of_bounds="clip").fit(x_control, y_control)
    with patch.object(research_models, "IsotonicRegression", ObservedIsotonic):
        state = research_models.fitted_state(fitted, training_rows=len(y_control))
    output["isotonic_tie_and_interpolation_control"] = isotonic_reference(state, x_control, y_control, probe, fitted.predict(probe))
    assert output["isotonic_tie_and_interpolation_control"]["pooled_blocks"] >= 3
    limited = {}
    for name, strength in ((STACK, .3), (PLATT, 1.)):
        x, y = logistic_training[strength]
        estimator = research_models.LogisticRegression(C=strength, max_iter=1)
        with threadpool_limits(limits=1):
            warnings = fit_original(estimator, x, y)
        fitted = research_models.fitted_state(estimator, convergence_warnings=warnings)
        stop = fitted["optimization"]["stopping"]
        assert stop["iterations"] == [1] and stop["iteration_limit_reached"]
        assert stop["status"] == "iteration_limit" and stop["convergence_warnings"]
        limited[name] = {"iterations": stop["iterations"], "status": stop["status"], "convergence_warning_recorded": True}
    output["one_iteration_controls"] = limited
    for name in (STACK, PLATT, ISOTONIC):
        restored = restore_benchmark(fixture, archive["id"], name)
        evidence = restored.replay_holdout(rounds)
        assert evidence["archive_trace_verified"]
        np.testing.assert_array_equal(evidence["probabilities"], held[name])
        output[name]["fitted_state_sha256"] = restored.state_sha256
    cancelled = Event()
    cancelled.set()
    assert_rejected(lambda: research_models.benchmark(rounds, 2., cancel=cancelled), "cancelled", ResearchCancelled)
    with fixture.open("rb") as stream:
        assert before == file_digest(stream, "sha256").hexdigest()
    assert cohort == fingerprint(rounds)
    return {"calculations": output, "immutable_fixture_sha256": before, "rounds_sha256": cohort,
            "calibration_source": models[PLATT]["source"], "archive_read_only_replay": True,
            "benchmark_cancellation_checkpoint": True}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("identity", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    identity = json.loads(args.identity.read_bytes())
    executable = Path(identity["executable"])
    with executable.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    assert digest == identity["executable_sha256"]
    assert not any(name == "n_crash" or name.startswith("n_crash.") for name in sys.modules)
    loader = FrozenProject(executable)
    sys.meta_path.insert(0, loader)
    mp.mp.dps = 80
    with TemporaryDirectory(prefix="ncrash-release-verification-") as directory:
        result = run(Path(directory) / "synthetic.sqlite3")
    receipt = {"executable_sha256": digest, "reference_decimal_digits": mp.mp.dps, **result,
               "exact_project_modules": sorted(loader.loaded)}
    args.output.write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

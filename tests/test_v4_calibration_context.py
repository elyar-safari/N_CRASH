from copy import deepcopy
from hashlib import sha256

import numpy as np
import pytest
from scipy.special import expit
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from n_crash.benchmark_replay import benchmark_kernel
from n_crash.datasets import DEVELOPMENT_END
from n_crash.formula_lab import probability_fit, probabilities
from n_crash.model_provenance import state_digest
from n_crash.optimizer_evidence import verify_probability_calibration
from n_crash.research import read_run, save_run
from n_crash.research_models import fitted_state
from n_crash.round_context import CONTEXT_FEATURES, METHODS, context_boosting_points, fit_context_method
from n_crash.storage import initialize


@pytest.mark.parametrize("case", ("lbfgs", "constant_log_points", "single_class"))
def test_frozen_calibration_reconstructs_native_or_closed_form(case):
    points = np.linspace(1., 6., 90) if case != "constant_log_points" else np.ones(90)
    targets = np.linspace(1., 4., 90) if case != "single_class" else np.ones(90)
    evidence = {}
    state = probability_fit(points, targets, 2., diagnostics=evidence)
    receipt = evidence["optimization"]
    verify_probability_calibration(receipt, list(state))
    if case == "lbfgs":
        native = LogisticRegression(C=1., solver="lbfgs").fit(np.log(points[:, None]), targets >= 2.)
        assert state == (float(native.intercept_[0]), float(native.coef_[0, 0]))
        assert receipt["stopping"]["iterations"] == native.n_iter_.tolist()
    else:
        assert receipt["stopping"]["status"] == case
        assert receipt["stopping"]["iterations"] is None
    probe = np.array([1., 2.5, 4.])
    np.testing.assert_allclose(probabilities(probe, state), expit(np.clip(state[0] + state[1] * np.log(probe), -25, 25)),
                               atol=1e-15, rtol=1e-15)
    with pytest.raises(ValueError, match="conflict"):
        verify_probability_calibration(receipt, (state[0] + .05, state[1]))


def test_isotonic_receipt_replays_independently_and_accepts_legacy_state():
    inputs = [.1, .3, .7, .9]
    model = IsotonicRegression(out_of_bounds="clip").fit(inputs, [0., 1., 0., 1.])
    state = {"source": "Empirical distribution", **fitted_state(model, training_rows=len(inputs))}
    assert state["outputs"] == [0., .5, .5, 1.]
    assert state["optimization"]["stopping"] == {
        "status": "pool_adjacent_violators_solution", "iterations": None, "knots": 4,
        "objective_history_available": False,
        "state_sha256": state_digest({"inputs": inputs, "outputs": state["outputs"]})}
    states = {"Isotonic calibration": state}
    probe = np.zeros((2, 1))
    for point, expected in ((0., 0.), (.2, .25), (.5, .5), (1., 1.)):
        states["Empirical distribution"] = {"probability": point}
        predict = benchmark_kernel("Isotonic calibration", states, 1, set(), None)
        np.testing.assert_allclose(predict(probe, None), [expected] * 2, atol=1e-15, rtol=0)
    invalid = deepcopy(state)
    invalid["outputs"][1] = .4
    with pytest.raises(ValueError, match="conflicts"):
        benchmark_kernel("Isotonic calibration", {**states, "Isotonic calibration": invalid}, 1, set(), None)
    state.pop("optimization")
    predict = benchmark_kernel("Isotonic calibration", states, 1, set(), None)
    np.testing.assert_array_equal(predict(probe, None), [1., 1.])


def test_context_trees_replay_from_immutable_archive(tmp_path):
    rng = np.random.default_rng(2026)
    matrix = rng.normal(size=(480, len(CONTEXT_FEATURES)))
    target = np.exp(1. + .3 * matrix[:, 0] + .12 * matrix[:, 2])
    method = METHODS[2]
    fit = fit_context_method(method, matrix[:420], target[:420])
    receipt = fit.convergence["optimization"]
    assert receipt["stopping"]["status"] == "fixed_round_budget"
    assert receipt["stopping"]["rounds_completed"] == 64
    assert not receipt["stopping"]["objective_history_available"]
    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    entry = {"parameters": fit.parameters, "convergence": fit.convergence}
    run = save_run(capture, {"dataset": {"sha256": state_digest("context fixtures"), "cutoff": DEVELOPMENT_END},
                             "fitted_models": {method[0]: entry}}, {}, "context-fixture-1")
    before = sha256(capture.read_bytes()).hexdigest()
    archive = read_run(capture, run["id"])["fitted_models"][method[0]]
    probe = matrix[420:].copy()
    probe[0, 0] = np.nan
    replay = context_boosting_points(probe[:, method[1]], archive["parameters"], archive["convergence"]["optimization"])
    np.testing.assert_array_equal(replay, fit.predict(probe, None)[0])
    invalid = deepcopy(archive["parameters"])
    invalid["intercept"] += .01
    with pytest.raises(ValueError, match="conflicts"):
        context_boosting_points(probe[:, method[1]], invalid, receipt)
    assert sha256(capture.read_bytes()).hexdigest() == before

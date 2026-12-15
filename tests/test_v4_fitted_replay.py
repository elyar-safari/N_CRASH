from hashlib import sha256

import numpy as np
import pytest

from n_crash.adaptive_time import TIME_COLUMNS, TIME_LIBRARY, fit_time_method, switching, temporal_matrix
from n_crash.fitted_replay import restore_candidate
from n_crash.formula_lab import (Configuration, Control, experiment, imputation, impute,
                                 point_outputs, supported_indices, synthetic_rounds)
from n_crash.formula_library import COLUMNS, LIBRARY, WINDOW, fit_method, replay_matrix
from n_crash.formula_registry import definitions
from n_crash.model_provenance import numeric_input_identity, state_digest
from n_crash.optimizer_evidence import OptimizerStopped
from n_crash.research import ADAPTIVE_VERSION, CATALOG_VERSION, save_run
from n_crash.research_data import split_indices
from n_crash.storage import initialize


@pytest.fixture(scope="module")
def inputs():
    def make(kind, seed):
        rounds = synthetic_rounds(kind, seed, 540)
        plain, history, _ = replay_matrix(rounds, 5., lambda: None)
        time, _, _ = temporal_matrix(rounds, 5., lambda: None, window_minutes=15, recent_days=4)
        return plain, time, history, np.array([row.multiplier for row in rounds])

    return {"iid": make("iid", 57), "known": make("known", 42), "regime": make("known", 57)}


def archive(path, candidate, version=CATALOG_VERSION):
    return save_run(path, {"dataset": {"sha256": state_digest("disposable fitted probes"),
                                       "cutoff": "2025-01-08T00:00:00+00:00"},
                           "candidates": [candidate]}, {}, version)


@pytest.mark.parametrize("method", (*LIBRARY, *TIME_LIBRARY), ids=lambda method: method.name)
def test_restore_registered_fit(tmp_path, method, inputs):
    if method.kind == "hmm":
        from n_crash.sequence_models import enable_optional_runtime

        enable_optional_runtime()
        pytest.importorskip("hmmlearn")
    if method.kind == "switching":
        pytest.importorskip("statsmodels.tsa.regime_switching.markov_regression")
    source = {"arima": "known", "hmm": "known", "switching": "regime"}.get(method.kind, "iid")
    plain, temporal, history, y = inputs[source]
    adaptive = method in TIME_LIBRARY
    columns = TIME_COLUMNS if adaptive else COLUMNS
    matrix = temporal if adaptive else plain
    train = np.flatnonzero(np.isfinite(history[:285, -20])) if source == "regime" else np.arange(300)
    median = imputation(matrix[train])
    fitting = impute(matrix[train], median)
    fit = (fit_time_method(method, fitting, history[train], y[train]) if adaptive else
           fit_method(method, fitting, history[train], y[train], 42))
    key = "model:" + method.name
    entry = {"id": "candidate", "live_key": key, "formula_version": definitions()[key].version,
             "parameters": fit.parameters, "parameter_sha256": state_digest(fit.parameters),
             "preprocessing": {"columns": columns, "median_fill": median.tolist()}}
    if method.kind in ("splines", "gaussian-process", "switching", "recent-fit", "distribution", "likelihood", "hmm"):
        entry["convergence"] = fit.convergence
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    run = archive(path, entry, ADAPTIVE_VERSION if adaptive else CATALOG_VERSION)
    before = sha256(path.read_bytes()).hexdigest()
    replay = restore_candidate(path, run["id"], "candidate")
    probe, past = matrix[310:333].copy(), history[310:333].copy()
    probe[0] = np.nan
    past[1] = np.nan
    past[2, :-1] = np.nan
    indices = supported_indices(fit, probe, past, np.arange(len(probe)))
    raw, floored, guards = point_outputs(fit, probe, past, indices, median)
    result = replay.evaluate(probe, past, columns=columns)
    assert result["indices"] == indices.tolist()
    assert result["guarded"] == guards.tolist()
    np.testing.assert_allclose(result["raw"], raw, rtol=1e-11, atol=1e-11)
    np.testing.assert_allclose(result["points"], floored, rtol=1e-11, atol=1e-11)
    assert replay.parameter_sha256 == entry["parameter_sha256"]
    assert sha256(path.read_bytes()).hexdigest() == before
    if "convergence" in entry:
        receipt = replay.kernel.convergence["optimization"]
        assert receipt["settings"]["training_rows"] == len(train)
        assert receipt["stopping"]["state_sha256"] == replay.parameter_sha256
        if method.kind == "splines":
            from sklearn.preprocessing import SplineTransformer

            selected = fitting[:, [columns.index(name) for name in method.features]]
            independently_fitted_basis = SplineTransformer(n_knots=4, degree=2, include_bias=False).fit_transform(selected)
            assert receipt["settings"]["transformed_fit_inputs"] == {
                "spline_input": numeric_input_identity(selected),
                "design": numeric_input_identity(independently_fitted_basis),
                "response": numeric_input_identity(np.log(y[train])),
            }
        if method.kind == "gaussian-process":
            state = fit.parameters
            column_ids = [columns.index(name) for name in method.features]
            selected = np.linspace(0, len(train) - 1, min(256, len(train)), dtype=int)
            centers = fitting[selected][:, column_ids]
            np.testing.assert_array_equal(centers, state["centers"])
            differences = centers[:, None] - centers
            kernel = np.exp(-np.sum(differences ** 2, axis=-1) / 2) + np.eye(len(selected)) * (.8 + 1e-10)
            response = np.log(y[train[selected]])
            normalized = (response - response.mean()) / response.std()
            assert receipt["settings"]["transformed_fit_inputs"] == {
                "design": numeric_input_identity(centers), "response": numeric_input_identity(normalized),
            }
            expected = np.linalg.solve(kernel, normalized)
            np.testing.assert_allclose(expected, state["weights"], atol=1e-12, rtol=1e-12)
            assert receipt["stopping"]["status"] == "fixed_kernel_cholesky"
        if method.kind == "switching":
            selected = np.flatnonzero(np.isfinite(history[train, -1]))[-400:]
            lag = history[train[selected], -1]
            assert receipt["settings"]["transformed_fit_inputs"] == {
                "design": numeric_input_identity(np.column_stack((np.ones(len(lag)), lag))),
                "response": numeric_input_identity(np.log(y[train[selected]])),
            }
            assert receipt["stopping"]["status"] == "backend_converged"
            assert receipt["stopping"]["function_evaluations"] > 0
            with pytest.warns(Warning, match="optimization failed"), pytest.raises(OptimizerStopped) as stopped:
                switching(history[train], y[train], maxiter=1)
            assert stopped.value.evidence["stopping"]["status"] == "iteration_limit"
            assert stopped.value.evidence["stopping"]["state_sha256"] is None


def test_restored_affine_probes_and_reject_unverified_state(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    parameters = {"variables": ["lag_1"], "response": "raw", "intercept": .5, "coefficients": [2.]}
    entry = {"id": "known", "live_key": "model:Logarithmic regression", "formula_version": "1",
             "parameters": parameters, "parameter_sha256": state_digest(parameters),
             "preprocessing": {"columns": ["lag_1", "other"], "median_fill": [1., 42.]}}
    run = archive(path, entry)
    fitted = restore_candidate(path, run["id"], "known")
    probes, history = [[np.nan, 400.], [-1., 600.]], np.zeros((2, WINDOW))
    assert fitted.evaluate(probes, history, columns=("lag_1", "other")) == {
        "indices": [0, 1], "raw": [2.5, -1.5], "points": [2.5, 1.], "guarded": [False, False]}
    with pytest.raises(ValueError, match="preprocessing order"):
        fitted.evaluate(probes, history, columns=("other", "lag_1"))
    with pytest.raises(ValueError, match=f"{WINDOW}-position"):
        fitted.evaluate(probes, history[:, :-1], columns=("lag_1", "other"))
    for changes, message in (({"parameter_sha256": "0" * 64}, "fail their checksum"),
                             ({"formula_version": "unrecorded"}, "no verified restorer"),
                             ({"parameters": None}, "lacks supported fitted-state provenance"),
                             ({"preprocessing": {}}, "preprocessing are incomplete")):
        altered = archive(path, {**entry, **changes})
        with pytest.raises(ValueError, match=message):
            restore_candidate(path, altered["id"], "known")


def test_reconstruct_holdout_from_formula_lab_archive(tmp_path):
    rows = synthetic_rounds("known", 19, 540)
    config = Configuration(engine="Native", candidates=34, finalists=3, seconds=60, workers=1,
                           methods=("Arithmetic mean", "Fourier analysis", "Lognormal distribution fit"))
    result = experiment(rows, config, Control(config.seconds), screen_null=False)
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    saved = save_run(path, result, vars(config), CATALOG_VERSION)
    before = sha256(path.read_bytes()).hexdigest()
    matrix, history, _ = replay_matrix(rows, config.threshold, lambda: None)
    indices = split_indices(rows)[0]["holdout"]
    candidates = {entry["method"]: entry for entry in saved["candidates"] if "holdout" in entry}
    for name in config.methods:
        candidate = candidates[name]
        fitted = restore_candidate(path, saved["id"], candidate["id"])
        values = fitted.evaluate(matrix[indices], history[indices], columns=COLUMNS)
        holdout = candidate["holdout"]
        assert values["indices"] == [i for i, point in enumerate(holdout["point_estimates"]) if point is not None]
        for value_key, holdout_key in (("raw", "raw_outputs"), ("points", "point_estimates")):
            np.testing.assert_allclose(values[value_key], [holdout[holdout_key][i] for i in values["indices"]],
                                       rtol=1e-12, atol=1e-12)
    assert sha256(path.read_bytes()).hexdigest() == before

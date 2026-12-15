from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
import warnings

import numpy as np
import pytest
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import BayesianRidge, HuberRegressor, QuantileRegressor, Ridge

from n_crash import formula_library
from n_crash.fitted_replay import restore_candidate
from n_crash.formula_lab import Configuration, Control, experiment, synthetic_rounds
from n_crash.formula_library import COLUMNS, replay_matrix
from n_crash.model_provenance import numeric_input_identity, state_digest
from n_crash.research import CATALOG_VERSION, decode_run, save_run
from n_crash.research_data import split_indices
from n_crash.storage import connect, initialize


METHODS = ("Logarithmic regression", "Bayesian regression", "Huber regression", "Quantile regression")


def fixture_experiment():
    rounds = synthetic_rounds("known", 19, 540)
    config = Configuration(engine="Native", candidates=34, finalists=10, seconds=60, workers=1, methods=METHODS)
    result = experiment(rounds, config, Control(config.seconds), screen_null=False)
    partitions = split_indices(rounds)[0]
    features, history, _ = replay_matrix(rounds, config.threshold, lambda: None)
    response = np.array([row.multiplier for row in rounds])
    return result, vars(config), partitions, features, history, response


def read_archive(path, run_id):
    with closing(connect(path, read_only=True)) as db:
        return decode_run(db.execute("SELECT * FROM research_runs WHERE id=?", (run_id,)).fetchone())


def native_reference(estimator, saved, partitions, matrix, y):
    names = saved["parameters"]["variables"]
    features = np.where(np.isnan(matrix), saved["preprocessing"]["median_fill"], matrix)
    train, holdout = partitions["train"], partitions["holdout"]
    columns = [COLUMNS.index(name) for name in names]
    training = features[train][:, columns]
    center = np.median(training, axis=0)
    scale = training.std(axis=0)
    scale[scale < 1e-12] = 1.
    normalized = (training - center) / scale
    estimator.fit(normalized, y[train])
    coefficients = estimator.coef_ / scale
    intercept = float(estimator.intercept_ - coefficients @ center)
    assert saved["parameters"] == {"intercept": intercept, "coefficients": coefficients.tolist(),
                                   "variables": names, "response": "raw"}
    return intercept + features[holdout][:, columns] @ coefficients, normalized


def save_evidence(path, before, run, candidates, **extra):
    after = sha256(path.read_bytes()).hexdigest()
    assert before == after
    evidence = {"fixture_sha256_before": before, "fixture_sha256_after": after, "run_id": run["id"],
                "candidates": {row["id"]: row["convergence"]["optimization"] for row in candidates}, **extra}
    path.with_name("formula-optimizer-evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


def test_formula_lab_optimizer_settings_and_replay(tmp_path):
    result, configuration, partitions, matrix, history, y = fixture_experiment()
    path = tmp_path / "formula.sqlite3"
    initialize(path)
    run = save_run(path, result, configuration, CATALOG_VERSION)
    source = result["candidates"]
    archived = read_archive(path, run["id"])
    selected = {row["method"]: row for row in archived["candidates"] if row["method"] in METHODS}
    assert set(selected) == set(METHODS)
    original = deepcopy(next(row for row in source if row["method"] == METHODS[1]))
    legacy = deepcopy(original)
    original["convergence"]["optimization"]["stopping"]["iterations"] = 1
    del legacy["convergence"]["optimization"]
    isolated = {"dataset": result["dataset"], "fitted_inputs": result["fitted_inputs"]}
    corrupt_run = save_run(path, dict(isolated, candidates=[original]), configuration, CATALOG_VERSION)
    legacy_run = save_run(path, dict(isolated, candidates=[legacy]), configuration, CATALOG_VERSION)
    before = sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="linear formula optimizer receipt conflicts"):
        restore_candidate(path, corrupt_run["id"], original["id"])
    restored_legacy = restore_candidate(path, legacy_run["id"], legacy["id"])
    assert restored_legacy.kernel.convergence == legacy["convergence"]

    differences = {}
    estimators = (Ridge(alpha=1.), BayesianRidge(), HuberRegressor(epsilon=1.35, max_iter=300),
                  QuantileRegressor(quantile=.5, alpha=.001, solver="highs"))
    for name, estimator in zip(METHODS, estimators, strict=True):
        row = selected[name]
        id_ = row["id"]
        optimization = row["convergence"]["optimization"]
        settings, stopping = optimization["settings"], optimization["stopping"]
        effective = estimator.get_params(deep=False)
        if name == METHODS[1]:
            effective["compute_score"] = True
        independent, normalized = native_reference(estimator, row, partitions, matrix, y)
        assert settings == {"effective": effective, "estimator": type(estimator).__name__,
                            "training_rows": len(partitions["train"]), "feature_count": len(row["parameters"]["variables"]),
                            "response": "raw", "precision": "float64", "normalization": "median_center_population_std",
                            "transformed_fit_inputs": {"design": numeric_input_identity(normalized),
                                                       "response": numeric_input_identity(y[partitions["train"]])}}
        iterations = getattr(estimator, "n_iter_", None)
        assert stopping["iterations"] == (np.asarray(iterations).tolist() if iterations is not None else None)
        assert stopping["state_sha256"] == row["parameter_sha256"]
        assert stopping["convergence_warnings"] == []
        if name == METHODS[0]:
            assert stopping["reported_solver"] == estimator.solver_ == "cholesky"
            assert stopping["status"] == "direct_solution"
        elif name == METHODS[1]:
            assert stopping["status"] == "coefficient_tolerance"
            assert stopping["reported_solver"] == "bayesian_evidence_maximization"
            assert stopping["noise_precision"] == estimator.alpha_ and stopping["coefficient_precision"] == estimator.lambda_
            with_scores = BayesianRidge(compute_score=True)
            native_reference(with_scores, row, partitions, matrix, y)
            assert stopping["objective_history"] == with_scores.scores_.tolist()
        else:
            assert stopping["reported_solver"] == ("L-BFGS-B" if name == METHODS[2] else estimator.solver)
            assert stopping["status"] == "completed_without_convergence_warning"
        assert stopping["objective_history_available"] == (name == METHODS[1])
        folds = row["expanding_replay"]
        assert len(folds) >= 2
        for fold in folds:
            fold_receipt = fold["convergence"]["optimization"]
            assert fold_receipt["settings"]["effective"] == effective
            assert fold_receipt["settings"]["training_rows"] == fold["partition"]["training_count"]
            assert fold_receipt["stopping"]["state_sha256"] == state_digest(fold["parameters"])
        replay = restore_candidate(path, run["id"], id_)
        assert replay.kernel.convergence["optimization"] == optimization
        holdout = partitions["holdout"]
        values = replay.evaluate(matrix[holdout], history[holdout], columns=COLUMNS)
        assert values["indices"] == list(range(len(holdout)))
        assert not any(values["guarded"])
        np.testing.assert_array_equal(values["raw"], row["holdout"]["raw_outputs"])
        np.testing.assert_array_equal(values["points"], row["holdout"]["point_estimates"])
        np.testing.assert_allclose(values["raw"], independent, atol=1e-12, rtol=1e-12)
        differences[id_] = float(np.max(np.abs(values["raw"] - independent)))
    save_evidence(path, before, run, selected.values(), legacy_run_id=legacy_run["id"],
                  rejected_run_id=corrupt_run["id"], independent_max_abs_delta=differences)


def test_formula_lab_optimizer_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(formula_library, "BayesianRidge", lambda **settings: BayesianRidge(max_iter=1, **settings))
    monkeypatch.setattr(formula_library, "HuberRegressor", lambda **settings: HuberRegressor(**{**settings, "max_iter": 1}))
    monkeypatch.setattr(formula_library, "QuantileRegressor",
                        lambda **settings: QuantileRegressor(**settings, solver_options={"maxiter": 0}))
    with warnings.catch_warnings(record=True) as native:
        warnings.simplefilter("always", ConvergenceWarning)
        result, configuration, _, _, _, _ = fixture_experiment()
    assert any("TOTAL NO. OF ITERATIONS REACHED LIMIT" in str(w.message) for w in native)
    assert any("Status is 1:" in str(w.message) for w in native)
    path = tmp_path / "formula.sqlite3"
    initialize(path)
    run = save_run(path, result, configuration, CATALOG_VERSION)
    before = sha256(path.read_bytes()).hexdigest()
    selected = {row["method"]: row for row in read_archive(path, run["id"])["candidates"] if row["method"] in METHODS[1:]}
    for name in METHODS[1:3]:
        row = selected[name]
        replay = restore_candidate(path, run["id"], row["id"])
        evidence = row["convergence"]["optimization"]
        assert replay.kernel.convergence["optimization"] == evidence
        assert evidence["settings"]["effective"]["max_iter"] == 1
        stopping = evidence["stopping"]
        assert stopping["iterations"] == 1 and stopping["iteration_budget_reached"]
        assert stopping["status"] == "iteration_limit"
        assert bool(stopping["convergence_warnings"]) == (name == METHODS[2])
        if name == METHODS[1]:
            assert len(stopping["objective_history"]) == 2
    quantile = selected[METHODS[3]]
    assert quantile["status"] == "Invalid" and "parameters" not in quantile
    evidence = quantile["convergence"]["optimization"]
    assert evidence["settings"]["effective"]["solver_options"] == {"maxiter": 0}
    assert evidence["stopping"]["status"] == "solver_reported_limit"
    assert evidence["stopping"]["iterations"] is None and evidence["stopping"]["state_sha256"] is None
    assert evidence["stopping"]["iteration_budget_reached"] is None
    with pytest.raises(ValueError, match="parameters are missing"):
        restore_candidate(path, run["id"], quantile["id"])
    save_evidence(path, before, run, selected.values())

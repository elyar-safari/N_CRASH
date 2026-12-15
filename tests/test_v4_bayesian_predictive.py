from copy import deepcopy
from hashlib import sha256
import json

import numpy as np
import pytest
from scipy.stats import norm
from sklearn.linear_model import BayesianRidge
from threadpoolctl import threadpool_limits

from n_crash.adaptive_time import TIME_COLUMNS, temporal_matrix
from n_crash.fitted_replay import restore_candidate
from n_crash.formula_lab import Configuration, Control, experiment, synthetic_rounds
from n_crash.formula_library import COLUMNS, replay_matrix
from n_crash.formula_registry import registry_archive_evidence
from n_crash.model_provenance import state_digest
from n_crash.research import ADAPTIVE_VERSION, FORMULA_VERSION, save_run
from n_crash.research_data import split_indices
from n_crash.storage import initialize


@pytest.mark.parametrize("adaptive", (False, True), ids=("formula-lab", "calendar"))
def test_archived_bayesian_holdout_matches_independent_predictive_distribution(tmp_path, adaptive):
    method = "Adaptive Bayesian date regression" if adaptive else "Bayesian regression"
    rounds = synthetic_rounds("known", 19, 540)
    config = Configuration(engine="Native", candidates=34, finalists=5, seconds=60, workers=1,
                           adaptive=adaptive, methods=(method,))
    result = experiment(rounds, config, Control(config.seconds), screen_null=False)
    candidate = next(row for row in result["candidates"] if row["method"] == method)
    before_state = candidate["convergence"]["posterior"]
    outcome = candidate["holdout"]["posterior_predictive"]
    if adaptive:
        columns = TIME_COLUMNS
        matrix, _, _ = temporal_matrix(rounds, config.threshold, lambda: None,
                                       window_minutes=config.window_minutes, recent_days=config.recent_days)
    else:
        columns = COLUMNS
        matrix, _, _ = replay_matrix(rounds, config.threshold, lambda: None)
    path = tmp_path / "formula.sqlite3"
    initialize(path)
    version = ADAPTIVE_VERSION if adaptive else FORMULA_VERSION
    archive = save_run(path, result, vars(config), version)

    def archive_variant(entry):
        return save_run(path, dict(result, candidates=[entry]), vars(config), version)["id"]

    legacy = deepcopy(candidate)
    del legacy["convergence"]["posterior"], legacy["holdout"]["posterior_predictive"]
    for fold in legacy["expanding_replay"]:
        del fold["convergence"]["posterior"]
    legacy_id = archive_variant(legacy)
    wrong_covariance = deepcopy(candidate)
    state = wrong_covariance["convergence"]["posterior"]
    state["coefficient_covariance"][0][0] = -1.
    state["sha256"] = state_digest({key: value for key, value in state.items() if key != "sha256"})
    bad_covariance_id = archive_variant(wrong_covariance)
    wrong_holdout = deepcopy(candidate)
    wrong_holdout["holdout"]["posterior_predictive"]["predictive_sd"][0] *= 2
    bad_holdout_id = archive_variant(wrong_holdout)
    cropped_id = save_run(path, {"dataset": result["dataset"], "candidates": [candidate]}, vars(config), version)["id"]
    sealed = dict(result["dataset"], cutoff="2026-11-28T00:00:00.000000+00:00")
    sealed_id = save_run(path, dict(result, dataset=sealed, candidates=[candidate]), vars(config), version)["id"]
    before = sha256(path.read_bytes()).hexdigest()
    fit = restore_candidate(path, archive["id"], candidate["id"])
    legacy_fit = restore_candidate(path, legacy_id, candidate["id"])

    indices, _ = split_indices(rounds)
    train, holdout = (indices[key] for key in ("train", "holdout"))
    response = np.array([row.multiplier for row in rounds])
    filled = np.where(np.isnan(matrix), candidate["preprocessing"]["median_fill"], matrix)
    selected = [columns.index(name) for name in candidate["parameters"]["variables"]]
    training = filled[train][:, selected]
    center = np.median(training, axis=0)
    scale = training.std(axis=0)
    scale[scale < 1e-12] = 1.
    normalized = (training - center) / scale
    probes = (filled[holdout][:, selected] - center) / scale
    with threadpool_limits(limits=1):
        estimator = BayesianRidge(compute_score=True).fit(normalized, response[train])
    expected_mean, expected_sd = estimator.predict(probes, return_std=True)
    restored = fit.predictive_distribution(matrix[holdout], columns=columns)
    np.testing.assert_allclose(restored["mean"], expected_mean, atol=1e-12, rtol=1e-12)
    np.testing.assert_allclose(restored["standard_deviation"], expected_sd, atol=1e-12, rtol=1e-12)
    np.testing.assert_allclose(outcome["predictive_sd"], expected_sd, atol=1e-12, rtol=1e-12)
    np.testing.assert_allclose(before_state["coefficient_covariance"], estimator.sigma_, atol=1e-12, rtol=1e-12)
    assert outcome["holdout_offsets"] == list(range(len(holdout)))
    raw = np.asarray(candidate["holdout"]["raw_outputs"])
    actual = response[holdout]
    np.testing.assert_allclose(raw, expected_mean, atol=1e-12, rtol=1e-12)
    assert np.allclose(legacy_fit.kernel.parameters["coefficients"], fit.kernel.parameters["coefficients"])
    with pytest.raises(ValueError, match="no Bayesian predictive covariance"):
        legacy_fit.predictive_distribution(matrix[holdout], columns=columns)
    with pytest.raises(ValueError, match="conflicts with the archived fit"):
        restore_candidate(path, bad_covariance_id, candidate["id"])
    with pytest.raises(ValueError, match="conflicts with the archived holdout"):
        restore_candidate(path, bad_holdout_id, candidate["id"])
    with pytest.raises(ValueError, match="preregistered evaluation"):
        registry_archive_evidence(path, sealed_id)

    centered = normalized - normalized.mean(axis=0)
    centered_response = response[train] - response[train].mean()
    for probe in outcome["conditional_prior_sensitivity"]:
        factor = probe["coefficient_precision_factor"]
        precision = estimator.alpha_ * centered.T @ centered + factor * estimator.lambda_ * np.eye(len(selected))
        covariance = np.linalg.inv(precision)
        coefficients = covariance @ (estimator.alpha_ * centered.T @ centered_response)
        alternative = response[train].mean() + (probes - normalized.mean(axis=0)) @ coefficients
        spread = np.sqrt(np.sum((probes @ covariance) * probes, axis=1) + 1 / estimator.alpha_)
        assert probe["mean_absolute_location_change"] == pytest.approx(np.abs(alternative - raw).mean(), abs=1e-12)
        for row in probe["calibration"]["intervals"]:
            half_width = norm.ppf((1 + row["nominal"]) / 2) * spread
            assert row["observed_coverage"] == float(np.mean(np.abs(actual - alternative) <= half_width))
            assert row["mean_width"] == pytest.approx(2 * half_width.mean(), abs=1e-12)
    standardized = (actual - raw) / np.asarray(outcome["predictive_sd"])
    np.testing.assert_array_equal(outcome["calibration"]["pit_counts"],
                                  np.histogram(norm.cdf(standardized), bins=np.linspace(0, 1, 11))[0])
    for row in outcome["calibration"]["intervals"]:
        assert row["observed_coverage"] == float(np.mean(np.abs(standardized) <= norm.ppf((1 + row["nominal"]) / 2)))
    registry = registry_archive_evidence(path, archive["id"])
    link = next(row for row in registry["links"] if row["candidate_id"] == candidate["id"])["posterior_predictive"]
    assert link["status"] == "holdout_verified" and link["calibration"] == outcome["calibration"]
    assert registry_archive_evidence(path, legacy_id)["links"][0]["posterior_predictive"]["status"] == "legacy_covariance_unavailable"
    assert registry_archive_evidence(path, cropped_id)["links"][0]["posterior_predictive"]["status"] == "holdout_observations_unavailable"
    assert sha256(path.read_bytes()).hexdigest() == before
    (tmp_path / "bayesian-predictive-evidence.json").write_text(json.dumps({
        "archive_id": archive["id"], "archive_sha256": before, "family": method, "posterior_sha256": before_state["sha256"],
        "holdout_observations": len(actual), "max_absolute_predictive_sd_delta": float(np.max(np.abs(
            np.asarray(restored["standard_deviation"]) - expected_sd))), "predictive_receipt": link,
    }, indent=2), encoding="utf-8")

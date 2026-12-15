from copy import deepcopy
from dataclasses import replace
from hashlib import sha256

import numpy as np

from n_crash import adaptive_time, formula_library, registry_adaptive_bayes, registry_calendar, registry_eval
from n_crash.bayesian_predictive import LEVELS, calibration_summary
from n_crash.datasets import load_dataset
from n_crash.model_provenance import numeric_input_identity, state_digest
from n_crash.registry_history import groups, open_study
from n_crash.research_data import Round, microseconds, split_indices
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture, scoring_window


def configuration(*, window=None, features=registry_calendar.GROUPS, version=registry_eval.ADAPTIVE_BAYES_VERSION):
    return registry_eval.Configuration(((registry_adaptive_bayes.KEY, "1"),), evaluation_version=version,
                                       feature_groups=features, evaluation_window=window or {}, recent_days=2)


def record(archive):
    row, = groups(archive)["multiplier"]["candidates"]
    return row


def test_adaptive_bayesian_posterior_and_intervals_replay_on_frozen_windows(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    whole_job, entire = execute(path, registry_eval.METHOD, dataset, configuration())
    row, previous = record(archive), record(entire)
    assert row["status"] == "Evaluated", row["reason"]
    assert row["feature_contract"]["version"] == registry_adaptive_bayes.CONTRACT_VERSION
    assert row["parameter_sha256"] == previous["parameter_sha256"]
    posterior = row["convergence"]["posterior"]
    assert posterior == previous["convergence"]["posterior"]
    assert posterior["parameters_sha256"] == row["parameter_sha256"]
    assert row["training_inputs"]["imputed_training_design"] == previous["training_inputs"]["imputed_training_design"]
    _, rounds = load_dataset(path, dataset["id"])
    train = split_indices(rounds)[0]["train"]
    assert row["training_inputs"]["training_response"] == numeric_input_identity([rounds[i].multiplier for i in train])
    assert row["parameters"]["response"] == "raw"
    subset = groups(archive)["multiplier"]["holdout_round_ids"]
    full = groups(entire)["multiplier"]["holdout_round_ids"]
    assert len(subset) == 10 and len(full) == 200
    assert not set(subset).intersection(rounds[i].identifier for i in train)
    slots = [full.index(identity) for identity in subset]
    holdout = row["holdout"]
    evidence = holdout["posterior_predictive"]
    full_evidence = previous["holdout"]["posterior_predictive"]
    assert evidence["posterior_sha256"] == posterior["sha256"]
    assert evidence["holdout_offsets"] == list(range(len(subset)))
    assert sum(evidence["calibration"]["pit_counts"]) == len(subset)
    assert len(evidence["conditional_prior_sensitivity"]) == 2
    assert np.all(np.asarray(evidence["predictive_sd"]) > 0)
    np.testing.assert_array_equal(evidence["predictive_sd"], np.array(full_evidence["predictive_sd"])[slots])
    np.testing.assert_allclose(holdout["raw_outputs"], np.array(previous["holdout"]["raw_outputs"])[slots], rtol=1e-12)
    for interval, previous_interval, level in zip(evidence["predictive_intervals"], full_evidence["predictive_intervals"], LEVELS, strict=True):
        assert interval["nominal"] == level
        for side in ("lower", "upper"):
            np.testing.assert_allclose(interval[side], np.asarray(previous_interval[side])[slots], rtol=1e-12)
        np.testing.assert_allclose((np.array(interval["upper"]) + interval["lower"]) / 2, holdout["raw_outputs"], rtol=1e-12)
    for identifier in (job, whole_job):
        proof = verify(path, identifier)
        assert proof["passed"], [result for result in proof["references"] if not result["passed"]]
        for phrase in ("reconstructed posterior", "predictive deviations", "prior sensitivity"):
            assert any(result["passed"] and phrase in result["check"] for result in proof["references"])
    assert open_study(path, job)[0]["result_sha256"] == archive["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_adaptive_bayesian_replay_rejects_resealed_covariance_and_uncertainty_tampering(tmp_path, monkeypatch):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected_fit(*args, **kwargs):
        raise AssertionError("The independent reference called the fitter or its calendar matrix builder.")

    monkeypatch.setattr(formula_library, "linear_formula", unexpected_fit)
    monkeypatch.setattr(adaptive_time, "temporal_matrix", unexpected_fit)

    def check(result):
        return registry_eval.references(result["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(result["passed"] for result in check(archive))
    resealed = deepcopy(archive)
    row = record(resealed)
    posterior = row["convergence"]["posterior"]
    posterior["coefficient_covariance"] = (np.asarray(posterior["coefficient_covariance"]) * .95).tolist()
    posterior["sha256"] = state_digest({k: v for k, v in posterior.items() if k != "sha256"})
    row["holdout"]["posterior_predictive"]["posterior_sha256"] = posterior["sha256"]
    assert any(not result["passed"] and "reconstructed posterior" in result["check"] for result in check(resealed))

    changed = deepcopy(archive)
    holdout = record(changed)["holdout"]
    evidence = holdout["posterior_predictive"]
    evidence["predictive_sd"][0] *= 1.5
    evidence["predictive_intervals"][-1]["lower"][0] -= .5
    actual = [observation["actual"] for observation in groups(changed)["multiplier"]["holdout_observations"]]
    evidence["calibration"] = calibration_summary(actual, holdout["raw_outputs"], evidence["predictive_sd"])
    evidence["conditional_prior_sensitivity"][0]["mean_absolute_location_change"] += .1
    failures = {result["check"] for result in check(changed) if not result["passed"]}
    assert {"Adaptive Bayesian date regression holdout predictive deviations, intervals and calibration",
            "Adaptive Bayesian date regression conditional prior sensitivity"} <= failures
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_recent_shift_reference_uses_strictly_released_same_session_outcomes():
    started = microseconds("2025-06-03T06:00:00+00:00")
    rows = [Round(f"feed-{i}", started + i * 12_000_000, started + i * 12_000_000 + 1_000_000,
                  started + i * 12_000_000 + 2_000_000, 1. + .25 * i, 1 if i < 11 else 2) for i in range(12)]
    rows[8] = replace(rows[8], available=rows[9].start)
    reference = registry_calendar.reference_matrix(rows, {"window_minutes": 15, "recent_days": 2}, lambda: None,
                                                  include_recent=True)
    production = registry_calendar.fit_matrix(rows, configuration(), lambda: None, include_recent=True)
    np.testing.assert_array_equal(reference, production)
    recent = registry_calendar.ADAPTIVE_COLUMNS.index("recent_log_shift")
    logs = np.log([row.multiplier for row in rows[:10]])
    assert reference[9, recent] == 0.
    assert reference[10, recent] == logs[-8:].mean() - logs.mean()
    assert np.isnan(reference[11, recent])


def test_adaptive_bayes_reports_incompatible_groups_and_preserves_v7(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, rejected = execute(path, registry_eval.METHOD, dataset, configuration(features=("calendar",)))
    assert record(rejected)["status"] == "Unavailable" and "requires Prior multipliers" in record(rejected)["reason"]
    _, legacy = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.CALENDAR_VERSION))
    assert record(legacy)["status"] == "Unavailable" and "original fixed input" in record(legacy)["reason"]

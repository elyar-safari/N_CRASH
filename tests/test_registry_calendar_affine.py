from copy import deepcopy
from hashlib import sha256
from math import log

import numpy as np
import pytest

from n_crash import adaptive_time, formula_library, registry_calendar, registry_eval
from n_crash.datasets import load_dataset
from n_crash.model_provenance import state_digest
from n_crash.optimizer_evidence import receipt
from n_crash.registry_history import groups, open_study
from n_crash.research_data import Round, microseconds, split_indices
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture, scoring_window


def configuration(*, window=None, days=2, minutes=15, features=registry_calendar.GROUPS,
                  version=registry_eval.AFFINE_CALENDAR_VERSION):
    return registry_eval.Configuration(tuple((key, "1") for key in registry_calendar.AFFINE_MODELS),
                                       evaluation_version=version, feature_groups=features, evaluation_window=window or {},
                                       window_minutes=minutes, recent_days=days)


def records(archive):
    return {row["method"]: row for row in groups(archive)["multiplier"]["candidates"]}


def test_harmonic_and_interaction_replay_fixed_fit_on_full_and_filtered_immutable_holdout(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    window_job, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    full_job, full = execute(path, registry_eval.METHOD, dataset, configuration())
    alternate_job, alternate = execute(path, registry_eval.METHOD, dataset, configuration(minutes=30, days=1))
    _, rounds = load_dataset(path, dataset["id"])
    subset = groups(archive)["multiplier"]["holdout_round_ids"]
    holdout = groups(full)["multiplier"]["holdout_round_ids"]
    assert len(subset) == 10 and len(holdout) == 200
    assert not set(subset).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    unfiltered, other_policy = records(full), records(alternate)
    for model, row in records(archive).items():
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_contract"]["version"] == registry_calendar.AFFINE_CONTRACT_VERSION
        assert row["parameter_sha256"] == unfiltered[model]["parameter_sha256"]
        inputs = row["training_inputs"]
        assert inputs["training_sha256"] == other_policy[model]["training_inputs"]["training_sha256"]
        assert inputs["imputed_training_design"] == unfiltered[model]["training_inputs"]["imputed_training_design"]
        assert inputs["feature_groups"] == row["feature_groups"]
        assert inputs["columns"] == row["parameters"]["variables"]
        assert inputs["imputed_training_design"]["missing_count"] == 0
        optimization = row["convergence"]["optimization"]
        assert optimization["settings"]["effective"]["alpha"] == 1.
        assert optimization["settings"]["response"] == "log"
        full_points = dict(zip(holdout, unfiltered[model]["holdout"]["point_estimates"], strict=True))
        np.testing.assert_allclose(row["holdout"]["point_estimates"], [full_points[key] for key in subset], rtol=1e-12, atol=1e-12)
        if model == "Harmonic regression":
            assert row["feature_groups"] == ["calendar"]
            assert inputs["train"]["shape"] == [608, 6]
            assert inputs["train"] == other_policy[model]["training_inputs"]["train"]
            assert row["parameter_sha256"] == other_policy[model]["parameter_sha256"]
        else:
            assert row["feature_groups"] == ["multipliers", "calendar"]
            assert inputs["train"]["shape"] == [608, 19] and inputs["train"]["missing_count"] > 0
            assert inputs["train"] != other_policy[model]["training_inputs"]["train"]
    for identifier in (window_job, full_job, alternate_job):
        proof = verify(path, identifier)
        assert proof["passed"], [row for row in proof["references"] if not row["passed"]]
        assert len([row for row in proof["references"] if "optimizer evidence" in row["check"] and row["passed"]]) == 2
    assert open_study(path, window_job)[0]["result_sha256"] == archive["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_affine_reference_rebuilds_civil_time_and_strict_earlier_receipt_coordinates():
    def observation(name, start, value, *, receipt_time=None, session=1):
        started = microseconds(start)
        available = microseconds(receipt_time) if receipt_time else started + 2_000_000
        return Round(name, started, started + 1_000_000, available, value, session)

    cutoff = "2025-12-31T09:00:20+03:00"
    rows = [observation("older", "2025-12-29T09:00:00+03:00", 2.),
            observation("recent", "2025-12-30T09:00:00+03:00", 4.),
            observation("delayed", "2025-12-30T09:00:12+03:00", 16., receipt_time=cutoff),
            observation("same day", "2025-12-31T09:00:12+03:00", 100., receipt_time=cutoff, session=2),
            observation("boundary", cutoff, 1.2, session=2),
            observation("after", "2025-12-31T09:00:30+03:00", 1.4, session=2)]
    expected = registry_calendar.reference_matrix(rows, {"window_minutes": 15, "recent_days": 1}, lambda: None,
                                                 include_affine=True)
    observed = registry_calendar.fit_matrix(rows, configuration(days=1), lambda: None, include_affine=True)
    np.testing.assert_array_equal(observed, expected)
    selected = dict(zip(registry_calendar.AFFINE_COLUMNS, expected[4], strict=True))
    after = dict(zip(registry_calendar.AFFINE_COLUMNS, expected[5], strict=True))
    assert selected["iso_week"] == 1 and selected["local_month"] == 12 and selected["local_hour"] == 9
    assert selected["unix_seconds"] == microseconds(cutoff) / 1e6
    assert np.isnan(selected["elapsed_round_seconds"]) and after["elapsed_round_seconds"] == 10
    assert selected["same_clock_recent_count"] == 1 and after["same_clock_recent_count"] == 2
    assert selected["same_clock_older_log"] == pytest.approx(log(2.))
    assert after["same_clock_recent_log"] == pytest.approx((log(4.) + log(16.)) / 2)


def test_affine_replay_detects_resealed_fit_and_prediction_tampering_without_training(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected_fit(*args, **kwargs):
        raise AssertionError("Independent affine replay called the fitted solver or its production features.")

    monkeypatch.setattr(formula_library, "linear_formula", unexpected_fit)
    monkeypatch.setattr(adaptive_time, "temporal_matrix", unexpected_fit)

    def check(result):
        return registry_eval.references(result["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(row["passed"] for row in check(archive))
    updated = deepcopy(archive)
    rows = records(updated)
    harmonic = rows["Harmonic regression"]
    harmonic["parameters"]["coefficients"][0] += .2
    harmonic["parameter_sha256"] = state_digest(harmonic["parameters"])
    optimizer = harmonic["convergence"]["optimization"]
    stopping = dict(optimizer["stopping"], state_sha256=harmonic["parameter_sha256"])
    harmonic["convergence"]["optimization"] = receipt(optimizer["kind"], optimizer["settings"], stopping)
    interaction = rows["Calendar and recent date interaction"]
    optimizer = interaction["convergence"]["optimization"]
    optimizer["settings"]["transformed_fit_inputs"]["design"]["values_sha256"] = "0" * 64
    interaction["convergence"]["optimization"] = receipt(optimizer["kind"], optimizer["settings"], optimizer["stopping"])
    interaction["holdout"]["point_estimates"][0] += .25
    failures = {row["check"] for row in check(updated) if not row["passed"]}
    assert {"Harmonic regression optimizer evidence and transformed training inputs",
            "Calendar and recent date interaction optimizer evidence and transformed training inputs",
            "Calendar and recent date interaction independent numerical reconstruction"} <= failures


def test_affine_registry_groups_follow_actual_coordinates_and_keep_v8_behavior(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, calendar_only = execute(path, registry_eval.METHOD, dataset, configuration(features=("calendar",)))
    rows = records(calendar_only)
    assert rows["Harmonic regression"]["status"] == "Evaluated"
    assert rows["Calendar and recent date interaction"]["status"] == "Unavailable"
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.ADAPTIVE_BAYES_VERSION))
    assert all(row["status"] == "Unavailable" and "original fixed input" in row["reason"] for row in records(earlier).values())

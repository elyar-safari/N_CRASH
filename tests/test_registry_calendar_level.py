from copy import deepcopy
from hashlib import sha256
from math import exp, log

import numpy as np
import pytest

from n_crash import adaptive_time, registry_calendar, registry_eval, registry_level
from n_crash.datasets import load_dataset
from n_crash.model_provenance import state_digest
from n_crash.optimizer_evidence import receipt
from n_crash.registry_history import groups, open_study
from n_crash.research_data import Round, microseconds, split_indices
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture


def configuration(*, window=None, features=registry_calendar.GROUPS, version=registry_eval.CALENDAR_LEVEL_VERSION,
                  keys=(registry_calendar.POLYNOMIAL, registry_level.KEY)):
    return registry_eval.Configuration(tuple((key, "1") for key in keys), evaluation_version=version,
                                       feature_groups=features, evaluation_window=window or {}, recent_days=2)


def scoring_window():
    return {"timestamp": "completion", "clock": "09:00:25", "tolerance_seconds": 25}


def records(archive):
    return {row["method"]: row for row in groups(archive)["multiplier"]["candidates"]}


def test_polynomial_and_level_replay_frozen_fit_on_filtered_and_full_holdout(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    window_job, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    full_job, full = execute(path, registry_eval.METHOD, dataset, configuration())
    _, rounds = load_dataset(path, dataset["id"])
    subset = groups(archive)["multiplier"]["holdout_round_ids"]
    holdout = groups(full)["multiplier"]["holdout_round_ids"]
    assert len(subset) == 8 and len(holdout) == 200
    assert not set(subset).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    unfiltered = records(full)
    for name, row in records(archive).items():
        assert row["status"] == "Evaluated", row["reason"]
        assert row["parameter_sha256"] == unfiltered[name]["parameter_sha256"]
        inputs = row["training_inputs"]
        assert inputs["train"] == unfiltered[name]["training_inputs"]["train"]
        points = np.array(row["holdout"]["point_estimates"], dtype=float)
        full_points = dict(zip(holdout, unfiltered[name]["holdout"]["point_estimates"], strict=True))
        np.testing.assert_allclose(points, [np.nan if full_points[key] is None else full_points[key] for key in subset],
                                   rtol=1e-12, atol=1e-12, equal_nan=True)
        opt = row["convergence"]["optimization"]
        if name == "Calendar polynomial":
            assert row["feature_groups"] == ["calendar"]
            assert inputs["imputed_training_design"]["shape"] == [608, 3]
            basis = inputs["polynomial_basis"]
            assert basis["columns"] == row["parameters"]["variables"]
            assert basis["training_design"]["shape"] == opt["settings"]["transformed_fit_inputs"]["design"]["shape"] == [608, 5]
            assert basis["training_design"] == unfiltered[name]["training_inputs"]["polynomial_basis"]["training_design"]
            assert row["holdout"]["metrics"]["rounds"] == 8
        else:
            assert row["feature_groups"] == ["multipliers"]
            assert inputs["preprocessing"]["window"] == 64 and inputs["train"]["shape"] == [608, 64]
            assert opt["stopping"]["status"] == "closed_form_initialization" and opt["stopping"]["iterations"] is None
            assert row["holdout"]["metrics"]["rounds"] == 6
            for estimate, flag in zip(row["holdout"]["point_estimates"], row["holdout"]["protection_flags"], strict=True):
                assert (estimate is None) == (flag is None)
    for identifier in (window_job, full_job):
        proof = verify(path, identifier)
        assert proof["passed"], [item for item in proof["references"] if not item["passed"]]
        assert any(item["passed"] and "frozen initialization" in item["check"] for item in proof["references"])
    assert open_study(path, window_job)[0]["result_sha256"] == archive["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_level_history_resets_at_sessions_and_uses_only_strictly_released_values():
    start = microseconds("2025-06-01T06:00:00+00:00")
    rows = [Round(f"feed-{i}", start + 12_000_000 * i, start + 12_000_000 * i + 1_000_000,
                  start + 12_000_000 * i + 2_000_000, 2. + i, 1 if i < 3 else 2) for i in range(5)]
    rows[0] = Round(rows[0].identifier, rows[0].start, rows[0].crash, rows[1].start, rows[0].multiplier, rows[0].session)
    reference = registry_level.reference_history(rows, lambda: None)
    np.testing.assert_array_equal(reference, registry_level.fit_history(rows, 2., lambda: None))
    assert np.isnan(reference[1]).all() and np.isnan(reference[3]).all()
    np.testing.assert_allclose(reference[2, -2:], np.log([2., 3.]))
    assert np.count_nonzero(np.isfinite(reference[4])) == 1
    params = {"prior": 2., "noise": .3, "process_ratio": .04}
    outputs = list(registry_level.reference_points(reference, params, lambda: None))
    assert outputs[0] is None and outputs[1] is None and outputs[3] is None
    gain = 1.04 / 2.04
    assert outputs[4] == pytest.approx(exp((1. - gain) * log(2.) + gain * log(5.)))


def test_independent_replay_rejects_resealed_fit_state_and_altered_preprocessing(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected_fit(*args, **kwargs):
        pytest.fail("Independent replay called a fitter or production filter.")

    for name in ("fit_calendar_polynomial", "fit_time_method", "local_level", "temporal_matrix"):
        monkeypatch.setattr(adaptive_time, name, unexpected_fit)

    def check(result):
        return registry_eval.references(result["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(item["passed"] for item in check(archive))
    tampered = deepcopy(archive)
    rows = records(tampered)
    polynomial = rows["Calendar polynomial"]
    polynomial["training_inputs"]["polynomial_basis"]["training_design"]["values_sha256"] = "0" * 64
    polynomial["holdout"]["point_estimates"][0] += .25
    level = rows["Rolling state-space level"]
    level["parameters"]["noise"] *= 1.5
    level["parameter_sha256"] = state_digest(level["parameters"])
    optimizer = level["convergence"]["optimization"]
    stopping = dict(optimizer["stopping"], state_sha256=level["parameter_sha256"])
    level["convergence"]["optimization"] = receipt(optimizer["kind"], optimizer["settings"], stopping)
    failures = {item["check"] for item in check(tampered) if not item["passed"]}
    assert {"Calendar polynomial independent numerical reconstruction", "Rolling state-space level frozen initialization and fit state"} <= failures


def test_group_compatibility_keeps_v9_behavior_and_allows_calendar_only_pair_selection(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, result = execute(path, registry_eval.METHOD, dataset, configuration(features=("calendar",)))
    rows = records(result)
    assert rows["Calendar polynomial"]["status"] == "Evaluated"
    assert rows["Rolling state-space level"]["status"] == "Unavailable"
    _, result = execute(path, registry_eval.METHOD, dataset, configuration(features=("multipliers",)))
    rows = records(result)
    assert rows["Calendar polynomial"]["status"] == "Unavailable"
    assert rows["Rolling state-space level"]["status"] == "Evaluated"
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.AFFINE_CALENDAR_VERSION))
    assert all(row["status"] == "Unavailable" and "original fixed input" in row["reason"] for row in records(earlier).values())


def test_constant_immutable_training_uses_level_noise_floor(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, constant_multiplier=2.5)
    before = sha256(capture.read_bytes()).hexdigest()
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration(keys=(registry_level.KEY,)))
    row = records(archive)["Rolling state-space level"]
    assert row["parameters"]["noise"] == adaptive_time.LEVEL_NOISE_FLOOR
    outputs = [value for value in row["holdout"]["point_estimates"] if value is not None]
    np.testing.assert_allclose(outputs, 2.5, rtol=1e-12, atol=1e-12)
    assert verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == before

from copy import deepcopy
from hashlib import sha256

import numpy as np

from n_crash import formula_library, registry_eval, registry_rolling
from n_crash.datasets import load_dataset
from n_crash.model_provenance import state_digest
from n_crash.registry_history import groups, open_study
from n_crash.research_data import split_indices
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture
from tests.test_registry_medians import scoring_window as early_window
from tests.test_registry_tail_means import candidates, scoring_window


def configuration(*, window=None, features=("multipliers",), threshold=2., version=registry_eval.GEOMETRIC_BLOCK_VERSION,
                  models=registry_rolling.GEOMETRIC_BLOCK_MODELS):
    return registry_eval.Configuration(tuple((key, "1") for key in models), threshold=threshold,
                                       evaluation_version=version, feature_groups=features, evaluation_window=window or {})


def test_geometric_and_block_models_replay_immutable_holdout_windows(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    original_sha256 = sha256(capture.read_bytes()).hexdigest()
    window_job, window = execute(path, registry_eval.METHOD, dataset,
                                 configuration(window=scoring_window(), features=("multipliers", "calendar")))
    full_job, full = execute(path, registry_eval.METHOD, dataset, configuration(threshold=3.7))
    _, rounds = load_dataset(path, dataset["id"])
    selected = groups(window)["multiplier"]["holdout_round_ids"]
    holdout = groups(full)["multiplier"]["holdout_round_ids"]
    assert len(selected) == 26 and len(holdout) == 200
    assert not set(selected).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    full_candidates = candidates(full)
    for key, row in candidates(window).items():
        full_row = full_candidates[key]
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_groups"] == ["multipliers"]
        assert row["feature_contract"]["version"] == registry_rolling.GEOMETRIC_BLOCK_CONTRACT
        assert row["parameter_sha256"] == full_row["parameter_sha256"]
        settings = row["parameters"]
        assert settings["window"] == 32
        if key == registry_rolling.GEOMETRIC:
            assert settings["min_history"] == 4 and settings["half_life"] == 8
            window_count, full_count = 18, 192
        else:
            assert settings["min_history"] == 12 and settings["blocks"] == 4
            window_count, full_count = 2, 176
        inputs = row["training_inputs"]
        assert inputs["fits_training_response"] is False
        assert inputs["train"] == full_row["training_inputs"]["train"]
        assert inputs["train"]["shape"] == [608, 32] and inputs["holdout"]["shape"] == [26, 32]
        by_round = dict(zip(holdout, full_row["holdout"]["point_estimates"], strict=True))
        points = [by_round[round_id] for round_id in selected]
        assert row["holdout"]["point_estimates"] == points
        assert row["holdout"]["protection_flags"] == [False if value is not None else None for value in points]
        assert row["holdout"]["metrics"]["rounds"] == window_count
        assert full_row["holdout"]["metrics"]["rounds"] == full_count
    for job in (window_job, full_job):
        proof = verify(path, job)
        assert proof["passed"], [item for item in proof["references"] if not item["passed"]]
        assert len([item for item in proof["references"] if "frozen settings and released windows" in item["check"]]) == 2
    assert open_study(path, window_job)[0]["result_sha256"] == window["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == original_sha256


def test_half_life_and_unequal_block_partition_have_known_outputs():
    geometric = registry_rolling.settings(registry_rolling.GEOMETRIC)
    older = np.log([4.] + [1.] * 8)
    newer = older[::-1]
    low = registry_rolling.reference_point(geometric, older)
    high = registry_rolling.reference_point(geometric, newer)
    np.testing.assert_allclose(high, low**2)
    np.testing.assert_allclose(high, formula_library.rolling_point("decay-geometric", newer))
    assert registry_rolling.reference_point(geometric, [np.nan, 0., 0., 0.]) is None

    blocks = registry_rolling.settings(registry_rolling.BLOCK_MEDIAN)
    values = np.log(np.arange(1., 14.))
    assert registry_rolling.reference_point(blocks, values[:11]) is None
    np.testing.assert_allclose(registry_rolling.reference_point(blocks, values[:12]), 6.5)
    np.testing.assert_allclose(registry_rolling.reference_point(blocks, [np.nan, *values]), 7.5)
    np.testing.assert_allclose(formula_library.rolling_point("blocks", values), 7.5)


def test_independent_replay_detects_changed_half_life_partition_or_holdout(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def fail_if_called(*args, **kwargs):
        raise AssertionError("Independent replay called the production feature builder or rolling predictor.")

    for name in ("fit_method", "replay_matrix", "rolling_point", "rolling_predictions"):
        monkeypatch.setattr(formula_library, name, fail_if_called)

    def checks(study):
        return registry_eval.references(study["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(check["passed"] for check in checks(archive))
    changed = deepcopy(archive)
    geometric, block = (candidates(changed)[key] for key in registry_rolling.GEOMETRIC_BLOCK_MODELS)
    geometric["parameters"]["half_life"] = 7
    block["parameters"]["block_partition"] = "Largest blocks last."
    for row in (geometric, block):
        row["parameter_sha256"] = state_digest(row["parameters"])
    block["training_inputs"]["holdout"]["values_sha256"] = "0" * 64
    points = block["holdout"]["point_estimates"]
    points[next(i for i, point in enumerate(points) if point is not None)] += .2
    failures = {check["check"] for check in checks(changed) if not check["passed"]}
    assert {"Exponentially weighted geometric mean frozen settings and released windows",
            "Median of block medians frozen settings and released windows",
            "Median of block medians independent numerical reconstruction"} <= failures


def test_typed_groups_and_prior_rolling_contracts_replay_in_mixed_study(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    for options in ({"features": ("calendar",)}, {"features": ("multipliers", "round")}):
        _, rejected = execute(path, registry_eval.METHOD, dataset, configuration(**options))
        assert all(row["status"] == "Unavailable" and "requires Prior multipliers" in row["reason"]
                   for row in candidates(rejected).values())
    _, previous = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.TAIL_MEANS_VERSION))
    assert all(row["status"] == "Unavailable" for row in candidates(previous).values())
    baseline = (registry_rolling.TRIMMED, registry_rolling.ROLLING)
    old_job, old = execute(path, registry_eval.METHOD, dataset,
                           configuration(models=baseline, version=registry_eval.TAIL_MEANS_VERSION))
    job, mixed = execute(path, registry_eval.METHOD, dataset,
                         configuration(models=(*registry_rolling.GEOMETRIC_BLOCK_MODELS, *baseline)))
    assert all(row["status"] == "Evaluated" for row in candidates(mixed).values())
    for key in baseline:
        assert candidates(old)[key] == candidates(mixed)[key]
    assert verify(path, old_job)["passed"] and verify(path, job)["passed"]


def test_early_constant_fixture_geometric_support_precedes_block_support(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, constant_multiplier=2.)
    original_sha256 = sha256(capture.read_bytes()).hexdigest()
    job, study = execute(path, registry_eval.METHOD, dataset, configuration(window=early_window()))
    geometric, block = (candidates(study)[key] for key in registry_rolling.GEOMETRIC_BLOCK_MODELS)
    points = geometric["holdout"]["point_estimates"]
    assert [point is None for point in points] == ([True] * 4 + [False] * 4) * 2
    np.testing.assert_allclose([point for point in points if point is not None], [2.] * 8)
    assert block["status"] == "Unavailable" and "required released history" in block["reason"]
    assert verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == original_sha256

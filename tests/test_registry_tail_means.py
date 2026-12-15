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


def scoring_window():
    return {"timestamp": "completion", "clock": "09:01:19", "tolerance_seconds": 80}


def configuration(*, window=None, features=("multipliers",), threshold=2., version=registry_eval.TAIL_MEANS_VERSION,
                  models=registry_rolling.TAIL_MEAN_MODELS):
    return registry_eval.Configuration(tuple((key, "1") for key in models), threshold=threshold,
                                       evaluation_version=version, feature_groups=features, evaluation_window=window or {})


def candidates(archive):
    return {row["live_key"]: row for row in groups(archive)["multiplier"]["candidates"]}


def test_tail_means_recreate_fixed_settings_and_holdout_on_immutable_fixtures(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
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
        raw = full_candidates[key]
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_groups"] == ["multipliers"]
        assert row["feature_contract"]["version"] == registry_rolling.TAIL_MEAN_CONTRACT
        assert row["parameter_sha256"] == raw["parameter_sha256"]
        assert row["parameters"]["tail_fraction"] == .1
        assert row["parameters"]["window"] == 32 and row["parameters"]["min_history"] == 8
        rule = {"tail_count_rounding": "floor"} if key == registry_rolling.TRIMMED else {"quantile_interpolation": "linear"}
        assert all(row["parameters"][name] == value for name, value in rule.items())
        inputs = row["training_inputs"]
        assert inputs["fits_training_response"] is False and inputs["train"] == raw["training_inputs"]["train"]
        assert inputs["train"]["shape"] == [608, 32] and inputs["holdout"]["shape"] == [26, 32]
        full_points = dict(zip(holdout, raw["holdout"]["point_estimates"], strict=True))
        points = [full_points[round_id] for round_id in selected]
        assert row["holdout"]["point_estimates"] == points
        assert row["holdout"]["protection_flags"] == [False if value is not None else None for value in points]
        assert row["holdout"]["metrics"]["rounds"] == 10 and raw["holdout"]["metrics"]["rounds"] == 184
    for job in (window_job, full_job):
        proof = verify(path, job)
        assert proof["passed"], [item for item in proof["references"] if not item["passed"]]
        assert len([item for item in proof["references"] if "frozen settings and released windows" in item["check"]]) == 2
    assert open_study(path, window_job)[0]["result_sha256"] == window["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_tail_mean_reference_differs_at_trim_step_and_interpolates_winsor_bounds():
    values = [1, 1, 2, 3, 4, 5, 6, 7, 8, 50]
    trimmed, winsorized = map(registry_rolling.settings, registry_rolling.TAIL_MEAN_MODELS)
    assert registry_rolling.reference_point(trimmed, np.log(values[:7])) is None
    assert registry_rolling.reference_point(winsorized, np.log(values[:7])) is None
    nine = [1, 1, 2, 3, 4, 5, 6, 8, 50]
    np.testing.assert_allclose(registry_rolling.reference_point(trimmed, np.log(nine)), sum(nine) / 9)
    np.testing.assert_allclose(registry_rolling.reference_point(trimmed, np.log(values)), 4.5)
    np.testing.assert_allclose(registry_rolling.reference_point(winsorized, np.log(values)), 4.92)
    for key, expected in ((registry_rolling.TRIMMED, 4.5), (registry_rolling.WINSORIZED, 4.92)):
        operation = registry_rolling.settings(key)["operation"]
        np.testing.assert_allclose(formula_library.rolling_point(operation, np.log(values)), expected)


def test_tail_mean_replay_detects_resealed_configuration_windows_and_outputs(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected(*args, **kwargs):
        raise AssertionError("Independent replay called the production rolling predictor or feature builder.")

    for name in ("fit_method", "replay_matrix", "rolling_point", "rolling_predictions"):
        monkeypatch.setattr(formula_library, name, unexpected)

    def checks(study):
        return registry_eval.references(study["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(item["passed"] for item in checks(archive))
    changed = deepcopy(archive)
    trimmed, winsorized = (candidates(changed)[key] for key in registry_rolling.TAIL_MEAN_MODELS)
    trimmed["parameters"]["tail_fraction"] = .15
    trimmed["parameter_sha256"] = state_digest(trimmed["parameters"])
    winsorized["training_inputs"]["holdout"]["values_sha256"] = "0" * 64
    points = winsorized["holdout"]["point_estimates"]
    points[next(i for i, point in enumerate(points) if point is not None)] += .2
    failures = {item["check"] for item in checks(changed) if not item["passed"]}
    assert {"Trimmed moving average frozen settings and released windows",
            "Winsorized moving average frozen settings and released windows",
            "Winsorized moving average independent numerical reconstruction"} <= failures


def test_tail_mean_contract_compatibility_and_median_archive_replay(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    for feature_groups in (("calendar",), ("multipliers", "round")):
        _, rejected = execute(path, registry_eval.METHOD, dataset, configuration(features=feature_groups))
        assert all(row["status"] == "Unavailable" and "requires Prior multipliers" in row["reason"]
                   for row in candidates(rejected).values())
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.MEDIAN_VERSION))
    assert all(row["status"] == "Unavailable" and "original fixed input" in row["reason"] for row in candidates(earlier).values())
    old_job, old = execute(path, registry_eval.METHOD, dataset,
                           configuration(models=registry_rolling.MEDIAN_MODELS, version=registry_eval.MEDIAN_VERSION))
    job, mixed = execute(path, registry_eval.METHOD, dataset,
                         configuration(models=(*registry_rolling.MEDIAN_MODELS, *registry_rolling.TAIL_MEAN_MODELS)))
    assert all(row["status"] == "Evaluated" for row in candidates(mixed).values())
    for key in registry_rolling.MEDIAN_MODELS:
        assert candidates(old)[key] == candidates(mixed)[key]
    assert verify(path, old_job)["passed"] and verify(path, job)["passed"]


def test_tail_means_leave_early_constant_fixture_unscored(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, constant_multiplier=2.)
    before = sha256(capture.read_bytes()).hexdigest()
    models = (*registry_rolling.TAIL_MEAN_MODELS, registry_rolling.ROLLING)
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=early_window(), models=models))
    rows = candidates(archive)
    for key in registry_rolling.TAIL_MEAN_MODELS:
        assert rows[key]["status"] == "Unavailable" and "required released history" in rows[key]["reason"]
    assert rows[registry_rolling.ROLLING]["holdout"]["metrics"]["rounds"] == 14
    assert verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == before

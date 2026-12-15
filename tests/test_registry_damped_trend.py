from copy import deepcopy
from hashlib import sha256
from math import exp, fsum, log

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


TREND = registry_rolling.DAMPED_TREND


def trend_multiplier(index):
    bucket, position = divmod(index, 20)
    levels = (.7 * position, .7 * (19 - position), .16 * position, 1.)
    return exp(levels[bucket])


def configuration(*, window=None, features=("multipliers",), threshold=2., version=registry_eval.DAMPED_TREND_VERSION,
                  models=(TREND,)):
    return registry_eval.Configuration(tuple((key, "1") for key in models), threshold=threshold,
                                       evaluation_version=version, feature_groups=features, evaluation_window=window or {})


def test_damped_trend_replays_immutable_holdout_with_both_clip_limits(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, multiplier_at=trend_multiplier)
    original_sha256 = sha256(capture.read_bytes()).hexdigest()
    window_job, window = execute(path, registry_eval.METHOD, dataset,
                                 configuration(window=scoring_window(), features=("multipliers", "calendar")))
    full_job, full = execute(path, registry_eval.METHOD, dataset, configuration(threshold=3.7))
    _, rounds = load_dataset(path, dataset["id"])
    selected = groups(window)["multiplier"]["holdout_round_ids"]
    holdout = groups(full)["multiplier"]["holdout_round_ids"]
    assert len(selected) == 26 and len(holdout) == 200
    assert not set(selected).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    row, full_row = candidates(window)[TREND], candidates(full)[TREND]
    assert row["status"] == "Evaluated", row["reason"]
    assert row["feature_contract"]["version"] == registry_rolling.DAMPED_TREND_CONTRACT
    assert row["feature_groups"] == ["multipliers"]
    assert row["parameters"] == {"operation": "damped-trend", "window": 16, "min_history": 8,
                                 "transform": "natural logarithm", "level_window": 4,
                                 "slope_step": .5, "slope_clip": .25}
    assert row["parameter_sha256"] == full_row["parameter_sha256"]
    inputs = row["training_inputs"]
    assert inputs["fits_training_response"] is False and inputs["train"] == full_row["training_inputs"]["train"]
    assert inputs["train"]["shape"] == [608, 16] and inputs["holdout"]["shape"] == [26, 16]
    by_round = dict(zip(holdout, full_row["holdout"]["point_estimates"], strict=True))
    points = [by_round[round_id] for round_id in selected]
    assert row["holdout"]["point_estimates"] == points
    assert row["holdout"]["protection_flags"] == [False if point is not None else None for point in points]
    assert row["holdout"]["metrics"]["rounds"] == 10 and full_row["holdout"]["metrics"]["rounds"] == 184

    for index, expected in ((18, .25), (38, -.25), (58, .08), (78, 0.)):
        level = fsum(log(trend_multiplier(index - lag)) for lag in range(1, 5)) / 4
        adjustment = log(by_round[f"feed-{13 * 80 + index + 1}"]) - level
        np.testing.assert_allclose(adjustment, expected, rtol=0., atol=1e-12)

    for job in (window_job, full_job):
        proof = verify(path, job)
        assert proof["passed"], [item for item in proof["references"] if not item["passed"]]
        assert any(item["check"] == "Damped log trend frozen settings and released windows" for item in proof["references"])
    assert open_study(path, window_job)[0]["result_sha256"] == window["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == original_sha256


def test_damped_reference_uses_finite_history_and_preserves_point_floor():
    settings = registry_rolling.settings(TREND)
    assert registry_rolling.reference_point(settings, [np.nan, *([0.] * 7)]) is None
    assert registry_rolling.reference_point(settings, [np.nan, *([log(2.)] * 8)]) == 2.
    logs = [8.] * 12 + [0.] * 4
    assert formula_library.rolling_point("damped-trend", np.array(logs)) < 1.
    assert registry_rolling.reference_point(settings, logs) == 1.


def test_independent_replay_detects_changed_level_window_clip_and_estimate(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path, multiplier_at=trend_multiplier)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def fail_if_called(*args, **kwargs):
        raise AssertionError("Independent replay called the production feature builder or trend predictor.")

    for name in ("fit_method", "replay_matrix", "rolling_point", "rolling_predictions"):
        monkeypatch.setattr(formula_library, name, fail_if_called)

    def checks(study):
        return registry_eval.references(study["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(item["passed"] for item in checks(archive))
    changed = deepcopy(archive)
    row = candidates(changed)[TREND]
    row["parameters"].update(level_window=5, slope_clip=.4)
    row["parameter_sha256"] = state_digest(row["parameters"])
    row["training_inputs"]["holdout"]["values_sha256"] = "0" * 64
    points = row["holdout"]["point_estimates"]
    points[next(i for i, point in enumerate(points) if point is not None)] *= 1.1
    failures = {item["check"] for item in checks(changed) if not item["passed"]}
    assert {"Damped log trend frozen settings and released windows",
            "Damped log trend independent numerical reconstruction"} <= failures


def test_damped_trend_typed_groups_and_older_rolling_archives(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    for features in (("calendar",), ("multipliers", "round")):
        _, disabled = execute(path, registry_eval.METHOD, dataset, configuration(features=features))
        assert candidates(disabled)[TREND]["status"] == "Unavailable"
        assert "requires Prior multipliers" in candidates(disabled)[TREND]["reason"]
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.GEOMETRIC_BLOCK_VERSION))
    assert candidates(earlier)[TREND]["status"] == "Unavailable"
    old_models = registry_rolling.GEOMETRIC_BLOCK_MODELS
    old_job, old = execute(path, registry_eval.METHOD, dataset,
                           configuration(models=old_models, version=registry_eval.GEOMETRIC_BLOCK_VERSION))
    job, mixed = execute(path, registry_eval.METHOD, dataset, configuration(models=(TREND, *old_models)))
    assert all(row["status"] == "Evaluated" for row in candidates(mixed).values())
    for key in old_models:
        assert candidates(old)[key] == candidates(mixed)[key]
    assert verify(path, old_job)["passed"] and verify(path, job)["passed"]


def test_damped_trend_leaves_early_constant_fixture_unscored(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, constant_multiplier=2.)
    original_sha256 = sha256(capture.read_bytes()).hexdigest()
    geometric = registry_rolling.GEOMETRIC
    job, early = execute(path, registry_eval.METHOD, dataset, configuration(window=early_window(), models=(TREND, geometric)))
    row = candidates(early)[TREND]
    assert row["status"] == "Unavailable" and "required released history" in row["reason"]
    assert candidates(early)[geometric]["holdout"]["metrics"]["rounds"] == 8
    assert verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == original_sha256

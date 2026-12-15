from copy import deepcopy
from hashlib import sha256

import numpy as np

from n_crash import formula_library, registry_eval, registry_rolling
from n_crash.datasets import load_dataset
from n_crash.formula_forecast import VERSION as PREVIEW_VERSION
from n_crash.model_provenance import state_digest
from n_crash.registry_history import groups, open_study
from n_crash.research_data import Round, microseconds, split_indices
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture


def scoring_window():
    return {"timestamp": "completion", "clock": "09:00:49", "tolerance_seconds": 48}


def configuration(*, window=None, features=("multipliers",), threshold=2., version=registry_eval.MEDIAN_VERSION,
                  models=registry_rolling.MEDIAN_MODELS):
    return registry_eval.Configuration(tuple((key, "1") for key in models), threshold=threshold,
                                       evaluation_version=version, feature_groups=features, evaluation_window=window or {})


def records(archive):
    return {row["live_key"]: row for row in groups(archive)["multiplier"]["candidates"]}


def test_median_windows_and_holdout_replay_on_immutable_fixtures(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    window_job, archive = execute(path, registry_eval.METHOD, dataset,
                                  configuration(window=scoring_window(), features=("multipliers", "calendar")))
    full_job, full = execute(path, registry_eval.METHOD, dataset, configuration(threshold=3.7))
    _, rounds = load_dataset(path, dataset["id"])
    subset = groups(archive)["multiplier"]["holdout_round_ids"]
    full_ids = groups(full)["multiplier"]["holdout_round_ids"]
    assert len(subset) == 16 and len(full_ids) == 200
    assert not set(subset).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    for key, row in records(archive).items():
        full_row = records(full)[key]
        inputs = row["training_inputs"]
        width, selected, total = (8, 14, 198) if key == registry_rolling.ROLLING else (32, 8, 192)
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_contract"]["version"] == registry_rolling.MEDIAN_CONTRACT
        assert row["feature_groups"] == ["multipliers"]
        assert row["parameter_sha256"] == full_row["parameter_sha256"]
        assert row["parameters"] == registry_rolling.settings(key)
        assert inputs["fits_training_response"] is False
        assert inputs["train"] == full_row["training_inputs"]["train"]
        assert inputs["train"]["shape"] == [608, width] and inputs["holdout"]["shape"] == [16, width]
        estimates = dict(zip(full_ids, full_row["holdout"]["point_estimates"], strict=True))
        points = [estimates[key] for key in subset]
        assert row["holdout"]["point_estimates"] == points
        assert row["holdout"]["protection_flags"] == [None if point is None else False for point in points]
        assert row["holdout"]["metrics"]["rounds"] == selected and full_row["holdout"]["metrics"]["rounds"] == total
    for job in (window_job, full_job):
        proof = verify(path, job)
        assert proof["passed"], [item for item in proof["references"] if not item["passed"]]
        assert len([item for item in proof["references"] if "frozen settings and released windows" in item["check"]]) == 2
    assert open_study(path, window_job)[0]["result_sha256"] == archive["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_windows_match_exact_raw_and_log_release_order_with_session_reset():
    start = microseconds("2025-06-01T06:00:00+00:00")
    rows = []
    for index in range(43):
        stamp = start + index * 12_000_000
        delay = 24_000_000 if index == 0 else 2_000_000
        rows.append(Round(f"feed-{index}", stamp, stamp + 1_000_000, stamp + delay, 1.25 + index, 1 if index < 41 else 2))
    matrix, logs, production = registry_rolling.fit_inputs(rows, 2., lambda: None)
    raw = registry_rolling.reference_history(rows, lambda: None)
    np.testing.assert_array_equal(raw[:, -8:], production)
    np.testing.assert_array_equal(np.log(raw), logs[:, -32:])
    assert np.isnan(raw[2, -2]) and raw[2, -1] == 2.25
    assert raw[3, -3:].tolist() == [2.25, 1.25, 3.25]
    assert raw[40].tolist() == [row.multiplier for row in rows[8:40]]
    assert np.isnan(raw[41]).all() and raw[42, -1] == rows[41].multiplier
    rolling = registry_rolling.settings(registry_rolling.ROLLING)
    assert registry_rolling.reference_point(rolling, raw[40, -8:]) == 36.75
    assert matrix[40, formula_library.COLUMNS.index("rolling_median_8")] == 36.75
    weighted = registry_rolling.settings(registry_rolling.WEIGHTED)
    assert registry_rolling.reference_point(weighted, np.log(raw[3])) is None
    assert np.isclose(registry_rolling.reference_point(weighted, np.log([1., 2., 6., 3.])), 3.)


def test_independent_median_replay_detects_resealed_settings_windows_and_outputs(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected(*args, **kwargs):
        raise AssertionError("Independent replay used the Formula Laboratory predictor or causal feature builder.")

    monkeypatch.setattr(formula_library, "fit_method", unexpected)
    monkeypatch.setattr(formula_library, "rolling_predictions", unexpected)
    monkeypatch.setattr(formula_library, "replay_matrix", unexpected)

    def checks(result):
        return registry_eval.references(result["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(item["passed"] for item in checks(archive))
    changed = deepcopy(archive)
    rolling, weighted = (records(changed)[key] for key in (registry_rolling.ROLLING, registry_rolling.WEIGHTED))
    rolling["parameters"]["window"] = 7
    rolling["parameter_sha256"] = state_digest(rolling["parameters"])
    weighted["training_inputs"]["holdout"]["values_sha256"] = "0" * 64
    points = weighted["holdout"]["point_estimates"]
    points[next(i for i, value in enumerate(points) if value is not None)] += .2
    failures = {item["check"] for item in checks(changed) if not item["passed"]}
    assert {"Rolling median frozen settings and released windows", "Exponentially weighted median frozen settings and released windows",
            "Exponentially weighted median independent numerical reconstruction"} <= failures


def test_median_group_compatibility_and_earlier_archives(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, rejected = execute(path, registry_eval.METHOD, dataset, configuration(features=("calendar",)))
    assert all(row["status"] == "Unavailable" and "requires Prior multipliers" in row["reason"]
               for row in records(rejected).values())
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.CONDITIONAL_VERSION))
    assert all(row["status"] == "Unavailable" and "original fixed input" in row["reason"] for row in records(earlier).values())
    job, quick = execute(path, registry_eval.METHOD, dataset, registry_eval.Configuration((("rolling", PREVIEW_VERSION),)))
    preview = records(quick)["rolling"]
    assert preview["status"] == "Rejected" and "independent baseline" in preview["reason"]
    assert any(value is not None for value in preview["holdout"]["point_estimates"])
    assert verify(path, job)["passed"]
    mixed_models = (registry_rolling.ROLLING, "model:Markov chain")
    job, mixed = execute(path, registry_eval.METHOD, dataset, configuration(models=mixed_models))
    assert all(row["status"] == "Evaluated" for row in records(mixed).values())
    assert verify(path, job)["passed"]


def test_weighted_median_remains_unavailable_in_early_session_window(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, constant_multiplier=2.)
    before = sha256(capture.read_bytes()).hexdigest()
    window = {"timestamp": "completion", "clock": "09:00:19", "tolerance_seconds": 19}
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=window))
    rolling, weighted = (records(archive)[key] for key in (registry_rolling.ROLLING, registry_rolling.WEIGHTED))
    assert rolling["holdout"]["point_estimates"] == [None, 2., 2.] * 2
    assert weighted["status"] == "Unavailable" and "required released history" in weighted["reason"]
    assert verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == before

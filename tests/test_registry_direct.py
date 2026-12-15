from copy import deepcopy
from hashlib import sha256
from math import isclose

from n_crash import formula_library, registry_eval, registry_rolling
from n_crash.datasets import load_dataset
from n_crash.model_provenance import state_digest
from n_crash.registry_history import groups, open_study
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture
from tests.test_registry_tail_means import candidates, scoring_window


def configuration(models=tuple(registry_rolling.DIRECT_OPERATIONS), *, window=None,
                  version=registry_eval.DIRECT_VERSION, features=("multipliers",)):
    return registry_eval.Configuration(tuple((key, "1") for key in models), evaluation_version=version,
                                       feature_groups=features, evaluation_window=window or {})


def test_direct_formulas_replay_frozen_windows_and_cold_start(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    original_hash = sha256(capture.read_bytes()).hexdigest()
    full_id, full = execute(path, registry_eval.METHOD, dataset, configuration())
    identifier, windowed = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    full_rows = candidates(full)
    full_rounds = groups(full)["multiplier"]["holdout_round_ids"]
    selected = groups(windowed)["multiplier"]["holdout_round_ids"]
    assert len(full_rounds) == 200 and len(selected) == 26
    for key, row in candidates(windowed).items():
        prior = full_rows[key]
        assert row["feature_contract"]["version"] == registry_rolling.DIRECT_CONTRACT
        assert row["parameters"]["window"] == 8 and row["parameters"]["min_history"] == 1
        assert row["training_inputs"]["train"]["shape"] == [608, 8]
        assert row["training_inputs"]["train"] == prior["training_inputs"]["train"]
        assert not row["training_inputs"]["fits_training_response"]
        aligned = dict(zip(full_rounds, prior["holdout"]["point_estimates"], strict=True))
        assert row["holdout"]["point_estimates"] == [aligned[round_id] for round_id in selected]
        assert row["holdout"]["metrics"]["rounds"] == 24 and prior["holdout"]["metrics"]["rounds"] == 198
        assert aligned["feed-962"] is None
    assert verify(path, identifier)["passed"] and verify(path, full_id)["passed"]
    assert open_study(path, identifier)[0]["result_sha256"] == windowed["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == original_hash


def test_direct_reference_known_values_and_recency():
    expected = (2.5, 2., 1.6, 3., 4.7 / 1.7)
    for key, point in zip(registry_rolling.DIRECT_OPERATIONS, expected, strict=True):
        settings = registry_rolling.settings(key)
        assert registry_rolling.reference_point(settings, [float("nan")]) is None
        assert isclose(registry_rolling.reference_point(settings, [float("nan"), 2.]), 2.)
        assert isclose(registry_rolling.reference_point(settings, [1., 4.]), point)


def test_direct_replay_rejects_changed_settings_and_output_without_using_predictor(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, study = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def forbidden(*args, **kwargs):
        raise AssertionError("Independent replay called the production formula or feature builder.")

    monkeypatch.setattr(formula_library, "fit_method", forbidden)
    monkeypatch.setattr(formula_library, "replay_matrix", forbidden)

    def checks(archive):
        return registry_eval.references(archive["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(item["passed"] for item in checks(study))
    changed = deepcopy(study)
    row = candidates(changed)[registry_rolling.ARITHMETIC]
    row["parameters"]["window"] = 7
    row["parameter_sha256"] = state_digest(row["parameters"])
    row["training_inputs"]["holdout"]["values_sha256"] = "0" * 64
    points = row["holdout"]["point_estimates"]
    points[next(index for index, value in enumerate(points) if value is not None)] += .5
    failures = {item["check"] for item in checks(changed) if not item["passed"]}
    assert {"Arithmetic mean frozen settings and released windows", "Arithmetic mean independent numerical reconstruction"} <= failures


def test_direct_version_retains_the_previous_trend_contract(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    trend = registry_rolling.DAMPED_TREND
    old_id, old = execute(path, registry_eval.METHOD, dataset,
                          configuration((trend,), version=registry_eval.DAMPED_TREND_VERSION))
    mixed_id, mixed = execute(path, registry_eval.METHOD, dataset, configuration((registry_rolling.ARITHMETIC, trend)))
    assert candidates(mixed)[trend] == candidates(old)[trend]
    assert verify(path, old_id)["passed"] and verify(path, mixed_id)["passed"]

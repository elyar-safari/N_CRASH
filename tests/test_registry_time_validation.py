from copy import deepcopy
from hashlib import sha256

from n_crash import registry_eval, registry_time_validation
from n_crash.datasets import load_dataset
from n_crash.formula_registry import definitions, registry_record
from n_crash.registry_history import groups
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture
from tests.test_registry_tail_means import scoring_window


def configuration(formulas, features=("multipliers", "calendar"), *, window=True):
    registry = definitions()
    return registry_eval.Configuration(tuple((key, registry[key].version) for key in formulas), feature_groups=features,
                                       evaluation_version=registry_eval.TIME_VALIDATION_VERSION,
                                       evaluation_window=scoring_window() if window else {})


def test_all_registered_time_variants_reproduce_on_one_immutable_fixture(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    variants = tuple(registry_time_validation.MODELS)
    assert len(variants) == 17 and set(variants) <= definitions().keys()
    for key in variants:
        record = registry_record(definitions()[key])
        assert record["missing_policy"]["kind"] and record["complexity"]["units"]
        assert record["observation_requirements"]["minimum_verified_rounds"] == 240
        assert all(item["type"] and item["unit"] for item in record["input_definitions"])
        assert all(item["type"] and item["unit"] for item in record["parameter_definitions"])
        if coordinates := registry_time_validation.coordinates(key):
            assert tuple(record["features"]) == coordinates
    for keys in (variants[:9], variants[9:]):
        job, archived = execute(path, registry_eval.METHOD, dataset, configuration(keys))
        group = groups(archived)["probability"]
        assert len(group["holdout_round_ids"]) == 26
        assert {row["live_key"] for row in group["candidates"]} == set(keys)
        for row in group["candidates"]:
            assert row["status"] == "Evaluated", row["reason"]
            key = row["live_key"]
            assert row["feature_groups"] == list(registry_time_validation.required_groups(key))
            assert row["training_inputs"]["coordinates"] == list(registry_time_validation.coordinates(key))
        result = verify(path, job)
        assert result["passed"], (result["checks"], [item for item in result["references"] if not item["passed"]])
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_time_ablation_checks_frozen_partitions_and_rejects_unrequested_inputs(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    calendar = "time-probability:logistic-regression:istanbul-time"
    univariate = "time-probability:historical-frequency"
    _, blocked = execute(path, registry_eval.METHOD, dataset, configuration((calendar, univariate), ("multipliers",)))
    rows = groups(blocked)["probability"]["candidates"]
    assert [row["status"] for row in rows] == ["Unavailable", "Evaluated"]
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration((calendar, univariate)))
    changed = deepcopy(archive["result"]["calculation"])
    row = changed["findings"]["comparisons"]["probability"]["candidates"][0]
    row["training_inputs"]["ensemble_sha256"] = "0" * 64
    _, rounds = load_dataset(path, dataset["id"])
    assert any(item["check"].endswith("independent numerical reconstruction") and not item["passed"]
               for item in registry_eval.references(changed, rounds, 2., lambda: None, research=path))

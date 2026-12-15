from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec

import pytest

from n_crash import registry_benchmark, registry_context, registry_eval, registry_preview
from n_crash.datasets import load_dataset
from n_crash.formula_registry import definitions
from n_crash.registry_history import groups
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_registry_calendar import calendar_fixture
from tests.test_registry_tail_means import scoring_window


def run(path, dataset, keys, *, window=None, features=("multipliers", "calendar")):
    records = definitions()
    config = registry_eval.Configuration(tuple((key, records[key].version) for key in keys),
                                         evaluation_version=registry_eval.RETROSPECTIVE_VERSION,
                                         feature_groups=features, evaluation_window=window or {})
    return execute(path, registry_eval.METHOD, dataset, config)


def test_desktop_preview_replay_and_clock_reference_on_immutable_windows(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    job, archive = run(path, dataset, registry_preview.QUICK_KEYS, window=scoring_window())
    group = groups(archive)["multiplier"]
    assert len(group["holdout_round_ids"]) == 26
    assert all(row["status"] == "Evaluated" for row in group["candidates"])
    assert all(row["training_inputs"]["fits_training_response"] is False for row in group["candidates"])
    assert verify(path, job)["passed"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_benchmark_compositions_preserve_frozen_dependencies_and_calibration(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    keys = tuple(key for key, name in registry_benchmark.MODELS.items() if name not in registry_benchmark.BOOSTERS)
    job, archive = run(path, dataset, keys, window=scoring_window())
    rows = groups(archive)["probability"]["candidates"]
    assert len(rows) == len(keys)
    assert all(row["status"] == "Evaluated" for row in rows), [(row["method"], row["reason"]) for row in rows]
    result = verify(path, job)
    assert result["passed"], [item for item in result["references"] if not item["passed"]]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_retrospective_replay_rejects_a_changed_benchmark_calibration_identity(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = run(path, dataset, ("probability:weighted-average",), window=scoring_window())
    changed = deepcopy(archive["result"]["calculation"])
    changed["findings"]["comparisons"]["probability"]["candidates"][0]["convergence"]["calibration_sha256"] = "0" * 64
    _, rounds = load_dataset(path, dataset["id"])
    result = registry_eval.references(changed, rounds, 2., lambda: None, research=path)
    assert any(not item["passed"] and item["check"] == "Weighted average registered benchmark settings and partitions"
               for item in result)


def test_seeded_negative_control_and_frequency_remain_available_for_one_class(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path, constant_multiplier=2.)
    job, archive = run(path, dataset, ("probability:historical-frequency", "probability:independent-random-reference"),
                       features=())
    rows = groups(archive)["probability"]["candidates"]
    assert all(row["status"] == "Evaluated" for row in rows)
    assert rows[1]["parameters"]["role"] == "negative-control"
    assert verify(path, job)["passed"]


def test_announcement_models_exclude_late_local_receipts_on_immutable_fixture(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path, announcements=True)
    before = sha256(capture.read_bytes()).hexdigest()
    manifest, rounds, clocks, received = load_dataset(path, dataset["id"], include_clocks=True,
                                                     include_announcement_receipts=True)
    assert manifest["announcement_count"] > manifest["pre_start_announcement_count"] >= 900
    assert all(send[0] <= rounds[int(index)].start for index, send in clocks.items())
    assert all(receipt[0] < rounds[int(index)].start for index, receipt in received.items())
    job, archive = run(path, dataset, registry_context.MODELS, features=("calendar", "round"))
    domain = groups(archive)["multiplier"]
    index_by_round = {row.identifier: str(index) for index, row in enumerate(rounds)}
    for row in domain["candidates"]:
        assert row["status"] == "Evaluated", row["reason"]
        assert [value is not None for value in row["holdout"]["point_estimates"]] == [
            index_by_round[identifier] in received for identifier in domain["holdout_round_ids"]]
    proof = verify(path, job)
    assert proof["passed"], [item for item in proof["references"] if not item["passed"]]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_announcement_model_respects_missing_receipt_provenance(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = run(path, dataset, registry_context.MODELS, features=("calendar", "round"))
    assert all(row["status"] == "Unavailable" and "verified pre-start announcements" in row["reason"]
               for row in groups(archive)["multiplier"]["candidates"])


def test_optional_booster_registry_reopens_backend_specific_states(tmp_path):
    keys = tuple(key for key, name in registry_benchmark.MODELS.items()
                 if name in registry_benchmark.BOOSTERS and find_spec(key.split(":")[1]) is not None)
    if not keys:
        pytest.skip("The optional benchmark backends are not installed.")
    _, path, dataset = calendar_fixture(tmp_path)
    job, archive = run(path, dataset, keys, window=scoring_window())
    rows = groups(archive)["probability"]["candidates"]
    assert all(row["status"] == "Evaluated" for row in rows), [(row["method"], row["reason"]) for row in rows]
    proof = verify(path, job)
    assert proof["passed"], [item for item in proof["references"] if not item["passed"]]

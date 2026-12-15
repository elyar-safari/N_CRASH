from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import pytest

from n_crash import experiments, historical_coverage, v4_verification
from n_crash.datasets import DEVELOPMENT_END, create_dataset, load_dataset
from n_crash.historical_coverage_references import reference
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.research_data import Round, microseconds
from n_crash.storage import connect
from n_crash.v4_reports import export
from tests.test_registry_calendar import calendar_fixture
from tests.test_v4_1_historical_coverage import add_cutoff_fixture_rows


GRID = experiments.Configuration(size=32, coverage_grid_version=historical_coverage.GRID_VERSION)


def multiplier_at(index):
    return 1.25 + .25 * ((index // 5) % 9) + .01 * (index % 3)


def run(path, dataset, config=GRID):
    job = experiments.create(path, "Frozen length sensitivity", historical_coverage.METHOD,
                             dataset=dataset, config=config)
    experiments.request(path, job, "queued")
    assert experiments.run_one(path) == job
    return job, experiments.read(path, job)


def test_registered_protocol_and_configuration_are_enforced(tmp_path):
    protocol = Path(__file__).resolve().parents[1] / "docs/verification/v4-1-20261207/HISTORICAL_COVERAGE_SENSITIVITY_PROTOCOL.md"
    assert sha256(protocol.read_text(encoding="utf-8").encode()).hexdigest() == historical_coverage.GRID_PROTOCOL_SHA256
    assert (GRID.size, GRID.draws, GRID.seed) == (32, 199, 42)
    GRID.validate()
    for settings in ({"size": 8}, {"draws": 21}, {"seed": 43}, {"coverage_grid_version": "unknown"}):
        with pytest.raises(ValueError, match="registered block-length grid"):
            replace(GRID, **settings).validate()
    with pytest.raises(ValueError, match="applies to historical interval coverage"):
        experiments.create(tmp_path / "research.sqlite3", "Wrong method", "distribution", config=GRID)
    with pytest.raises(ValueError, match="immutable development dataset"):
        experiments.create(tmp_path / "research.sqlite3", "Missing cohort", historical_coverage.METHOD, config=GRID)


@pytest.mark.parametrize("days", (14, 28))
def test_all_registered_entries_replay_on_the_same_immutable_holdout(tmp_path, days):
    capture, path, manifest = calendar_fixture(tmp_path, multiplier_at=multiplier_at, days=days)
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(path, manifest["id"])
    job, archive = run(path, manifest["id"])
    result = archive["result"]
    findings = result["calculation"]["findings"]
    grid = findings["block_length_sensitivity"]
    assert result["dataset"] == frozen[0] and grid["lengths"] == [8, 16, 32, 64]
    assert grid["length_selection"] == "report_all" and findings["resampling"] is None
    assert set(grid["entries"]) == {"8", "16", "32", "64"}
    assert all(row["rounds"] == findings["partitions"]["holdout"]["count"] for row in findings["coverage"].values())
    for length in grid["lengths"]:
        legacy_config = replace(GRID, coverage_grid_version=None, size=length)
        individual = historical_coverage.evaluate(frozen[1], legacy_config)["findings"]
        entry = grid["entries"][str(length)]
        assert individual["fit"] == findings["fit"] and individual["partitions"] == findings["partitions"]
        assert entry["resampling"] == individual["resampling"]
        assert entry["status"] == ("insufficient_variable_blocks" if days == 14 and length == 64 else "available")
        for level, row in entry["coverage"].items():
            assert row == {key: individual["coverage"][level][key] for key in row}
            assert findings["coverage"][level]["covered"] == individual["coverage"][level]["covered"]
    verified = v4_verification.verify(path, job)
    assert verified["passed"] and verified["checks"]["historical_coverage_references"]
    assert verified["checks"]["exclusive_observation_cutoff"]
    assert len(verified["uncertainty"]) == (6 if days == 14 else 8)
    report = tmp_path / "grid.json"
    export(path, job, report)
    saved = json.loads(report.read_text(encoding="utf-8"))
    assert saved["result"]["calculation"] == result["calculation"]
    assert saved["verification"]["checks"]["historical_coverage_references"]
    assert experiments.read(path, job)["result_sha256"] == archive["result_sha256"]
    assert load_dataset(path, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == capture_digest


def test_unavailable_calibration_keeps_all_registered_entries():
    rounds = [Round(str(i), i * 10, i * 10 + 1, i * 10 + 2, 2., 1) for i in range(80)]
    for i in range(58, 65):
        rounds[i] = replace(rounds[i], available=rounds[65].start)
    calculation = historical_coverage.evaluate(rounds, GRID)
    findings = calculation["findings"]
    assert set(row["status"] for row in findings["coverage"].values()) == {"insufficient_calibration"}
    assert len(findings["block_length_sensitivity"]["entries"]) == 4
    assert {entry["status"] for entry in findings["block_length_sensitivity"]["entries"].values()} == {"no_calibrated_intervals"}
    assert all(row["passed"] for row in reference(calculation, rounds, GRID, lambda: None))


def test_every_length_uses_only_the_frozen_pre_cutoff_cohort(tmp_path):
    capture, path, earlier = calendar_fixture(tmp_path, multiplier_at=multiplier_at)
    earlier_frozen = load_dataset(path, earlier["id"])
    add_cutoff_fixture_rows(capture)
    dataset = create_dataset(capture, path, DEVELOPMENT_END)
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(path, dataset["id"])
    keys = {row.identifier for row in frozen[1]}
    assert "feed-9001" in keys and {"feed-9002", "feed-9003"}.isdisjoint(keys)
    assert max(row.available for row in frozen[1]) < microseconds(DEVELOPMENT_END)
    job, archive = run(path, dataset["id"])
    findings = archive["result"]["calculation"]["findings"]
    for entry in findings["block_length_sensitivity"]["entries"].values():
        assert sum(entry["resampling"]["run_lengths"]) == findings["partitions"]["holdout"]["count"]
    verified = v4_verification.verify(path, job)
    assert verified["passed"] and verified["checks"]["exclusive_observation_cutoff"] and verified["checks"]["historical_coverage_references"]
    assert load_dataset(path, earlier["id"]) == earlier_frozen and load_dataset(path, dataset["id"]) == frozen
    assert sha256(capture.read_bytes()).hexdigest() == capture_digest


def test_legacy_job_keeps_its_configuration_and_result_contract(tmp_path):
    _, path, manifest = calendar_fixture(tmp_path, multiplier_at=multiplier_at)
    job, archive = run(path, manifest["id"], replace(GRID, coverage_grid_version=None, size=8))
    assert "coverage_grid_version" not in archive["result"]["configuration"]
    result = archive["result"]["calculation"]
    assert result["version"] == historical_coverage.VERSION and "block_length_sensitivity" not in result["findings"]
    assert v4_verification.verify(path, job)["passed"]


@pytest.mark.parametrize("change", ("order", "missing", "start_digest", "bounds", "holdout"))
def test_resealed_grid_changes_fail_even_with_matching_replay(tmp_path, monkeypatch, change):
    capture, path, manifest = calendar_fixture(tmp_path, multiplier_at=multiplier_at)
    frozen = load_dataset(path, manifest["id"])
    capture_digest = sha256(capture.read_bytes()).hexdigest()
    job, archive = run(path, manifest["id"])
    altered = deepcopy(archive["result"])
    findings = altered["calculation"]["findings"]
    grid = findings["block_length_sensitivity"]
    if change == "order":
        grid["lengths"].reverse()
    elif change == "missing":
        del grid["entries"]["64"]
    elif change == "start_digest":
        grid["entries"]["16"]["resampling"]["sampled_start_sha256"] = "0" * 64
    elif change == "bounds":
        grid["entries"]["32"]["coverage"]["90"]["coverage_block_95"] = [.11, .12]
    else:
        findings["partitions"]["holdout"]["sha256"] = findings["partitions"]["calibration"]["sha256"]
    with closing(connect(path)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (job,)).fetchone()
        guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='v4_results_no_update'").fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(altered), state_digest([created, altered]), job))
        db.execute(guard)
    monkeypatch.setattr(v4_verification, "calculate", lambda *args, **kwargs: altered)
    verified = v4_verification.verify(path, job)
    assert verified["checks"]["reproduced_calculation"] and not verified["checks"]["historical_coverage_references"]
    assert not verified["passed"] and experiments.read(path, job)["result"] == altered
    assert load_dataset(path, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == capture_digest

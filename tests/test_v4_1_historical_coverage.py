from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from threading import Event

import numpy as np
import pytest

from n_crash import experiments, historical_coverage, v4_verification
from n_crash.datasets import DEVELOPMENT_END, create_dataset, load_dataset
from n_crash.feed_rounds import LIVE
from n_crash.historical_coverage_references import reference
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import Round, microseconds, utc_text
from n_crash.storage import connect, save_message
from n_crash.v4_reports import export
from tests.test_registry_calendar import calendar_fixture


CONFIG = experiments.Configuration(seed=19, draws=49, size=8)


def run(path, dataset):
    identifier = experiments.create(path, "Archived historical coverage", historical_coverage.METHOD,
                                    dataset=dataset, config=CONFIG)
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    return identifier, experiments.read(path, identifier)


def add_cutoff_fixture_rows(capture):
    cutoff = microseconds(DEVELOPMENT_END)
    with closing(connect(capture)) as db, db:
        first = utc_text(cutoff - 12_000_000)
        db.execute("INSERT INTO capture_sessions VALUES (51,'live',?,NULL,'disposable cutoff fixture')", (first,))
        db.execute("INSERT INTO connections VALUES (51,'cutoff',NULL,'local',?,NULL)", (first,))
        for feed, offset, receipt in ((9001, -12, -9), (9002, -5, 0), (9003, 1, 3)):
            started, crashed, observed = map(utc_text, (cutoff + offset * 1_000_000,
                                                       cutoff + (offset + 1) * 1_000_000, cutoff + receipt * 1_000_000))
            key = f"feed-{feed}"
            db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence) "
                       "VALUES (51,?,?,?,?,?,?)", (key, started, started, crashed, 2., LIVE))
            payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": feed, "f": 2.}]})
            event = save_message(db, 51, "cutoff", feed, observed, "incoming", payload)
            db.execute("INSERT INTO round_events VALUES (51,?,?)", (key, event))


def test_non_circular_blocks_use_full_window_starts_and_keep_short_runs_fixed(monkeypatch):
    stops = []

    class LastStart:
        def __init__(self, seed):
            assert seed == 17

        def randrange(self, stop):
            stops.append(stop)
            return stop - 1

    monkeypatch.setattr(historical_coverage, "Random", LastStart)
    flags = np.asarray([[False] * 15 + [True] * 8 + [True, False, False] + [True] * 16 + [False] * 8])
    # The first session ID reappears after an interleaved short run. It remains a separate run.
    sessions = [2] * 23 + [3] * 3 + [2] * 24
    design, counts = historical_coverage.moving_block_coverage(flags, sessions, 8, 17, 2)
    assert design["run_lengths"] == [23, 3, 24] and design["fixed_rows"] == 3
    assert design["complete_variable_blocks"] == 5
    assert stops == ([16] * 3 + [17] * 3) * 2
    assert counts.tolist() == [[24, 24]]
    starts = [15] * 3 + [42] * 3
    assert design["sampled_start_sha256"] == sha256(b"".join(
        start.to_bytes(4, "little") for start in starts * 2)).hexdigest()


def test_immutable_historical_coverage_excludes_the_cutoff_and_exports_results(tmp_path):
    capture, path, original = calendar_fixture(tmp_path)
    saved_original = load_dataset(path, original["id"])
    add_cutoff_fixture_rows(capture)
    manifest = create_dataset(capture, path, DEVELOPMENT_END)
    before = sha256(capture.read_bytes()).hexdigest()
    frozen = load_dataset(path, manifest["id"])
    keys = {row.identifier for row in frozen[1]}
    assert "feed-9001" in keys and not ({"feed-9002", "feed-9003"} & keys)
    assert max(row.available for row in frozen[1]) < microseconds(DEVELOPMENT_END)
    with pytest.raises(ValueError, match="preregistered evaluation"):
        create_dataset(capture, path, utc_text(microseconds(DEVELOPMENT_END) + 1))
    with pytest.raises(ValueError, match="immutable development dataset"):
        experiments.create(path, "Unbound historical coverage", historical_coverage.METHOD, config=CONFIG)

    identifier, archive = run(path, manifest["id"])
    result = archive["result"]["calculation"]["findings"]
    assert result["resampling"]["status"] == "available"
    assert result["resampling"]["run_lengths"][-1] == 1 and result["resampling"]["fixed_rows"] == 1
    assert sum(result["resampling"]["run_lengths"]) == result["partitions"]["holdout"]["count"]
    assert all(row["coverage_block_95"] for row in result["coverage"].values())
    assert result["coverage"]["80"]["covered"] <= result["coverage"]["90"]["covered"]
    verified = v4_verification.verify(path, identifier)
    assert verified["passed"] and verified["checks"]["historical_coverage_references"]
    assert verified["checks"]["dataset_identity"] and verified["checks"]["exclusive_observation_cutoff"]
    assert len(verified["uncertainty"]) == 2
    assert v4_verification.receipt(path, identifier)["references"] == verified["references"]
    target = tmp_path / "coverage.json"
    export(path, identifier, target)
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert exported["result"]["calculation"]["findings"] == result
    assert exported["summary"]["interval_estimates"] == verified["uncertainty"]
    assert experiments.read(path, identifier)["result_sha256"] == archive["result_sha256"]
    assert load_dataset(path, original["id"]) == saved_original and load_dataset(path, manifest["id"]) == frozen
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_equal_receipt_time_is_purged_and_changed_holdout_does_not_refit():
    rounds = [Round(str(i), i * 10, i * 10 + 1, i * 10 + 2, 2., 1) for i in range(250)]
    start = rounds[205].start
    rounds[204] = replace(rounds[204], available=start, multiplier=50.)
    before = historical_coverage.evaluate(rounds, CONFIG)
    changed = [*rounds[:205], *(replace(row, multiplier=500.) for row in rounds[205:])]
    after = historical_coverage.evaluate(changed, CONFIG)
    a, b = before["findings"], after["findings"]
    assert a["partitions"]["calibration"]["purged"] == 1
    assert a["partitions"]["calibration"]["latest_receipt_us"] < start
    assert a["fit"] == b["fit"]
    for level in ("80", "90"):
        assert a["coverage"][level]["interval_multiplier"] == b["coverage"][level]["interval_multiplier"]
        assert a["coverage"][level]["coverage_block_95"] == [1., 1.]
        assert b["coverage"][level]["coverage_block_95"] == [0., 0.]
        assert a["coverage"][level]["coverage_resampling_status"] == "constant_resamples"
    assert all(row["passed"] for row in reference(after, changed, CONFIG, lambda: None))


def test_insufficient_calibration_or_missing_sessions_produces_explicit_evidence():
    rounds = [Round(str(i), i * 10, i * 10 + 1, i * 10 + 2, 2.) for i in range(80)]
    for index in (62, 63, 64):
        rounds[index] = replace(rounds[index], available=650)
    result = historical_coverage.evaluate(rounds, CONFIG)
    assert result["findings"]["coverage"]["90"]["status"] == "insufficient_calibration"
    assert result["findings"]["coverage"]["80"]["coverage"] == 1.
    assert result["findings"]["resampling"]["status"] == "missing_capture_sessions"
    assert result["findings"]["coverage"]["80"]["coverage_block_95"] is None
    assert all(row["passed"] for row in reference(result, rounds, CONFIG, lambda: None))

    known = [replace(row, session=1) for row in rounds]
    result = historical_coverage.evaluate(known, CONFIG)
    assert result["findings"]["resampling"]["status"] == "insufficient_variable_blocks"
    assert all(row["passed"] for row in reference(result, known, CONFIG, lambda: None))


def test_cancelled_block_work_stops_after_a_checkpoint():
    rounds = [Round(str(i), i * 10, i * 10 + 1, i * 10 + 2, 2., 1) for i in range(600)]
    cancelled = Event()
    progress = []

    def checkpoint(fraction):
        progress.append(fraction)
        if fraction > 0:
            cancelled.set()

    with pytest.raises(ResearchCancelled):
        historical_coverage.evaluate(rounds, replace(CONFIG, draws=150), callback=checkpoint, cancel=cancelled)
    assert progress == [0., .2]


@pytest.mark.parametrize("field", ("endpoints", "draw_order", "cohort"))
def test_resealed_coverage_archive_fails_independently_of_replay(tmp_path, monkeypatch, field):
    capture, path, manifest = calendar_fixture(tmp_path)
    frozen = load_dataset(path, manifest["id"])
    before = sha256(capture.read_bytes()).hexdigest()
    identifier, archive = run(path, manifest["id"])
    result = deepcopy(archive["result"])
    findings = result["calculation"]["findings"]
    if field == "endpoints":
        findings["coverage"]["90"]["coverage_block_95"] = [.01, .02]
    elif field == "draw_order":
        findings["resampling"]["sampled_start_sha256"] = "e" * 64
    else:
        findings["partitions"]["calibration"]["sha256"] = findings["partitions"]["holdout"]["sha256"]
    with closing(connect(path)) as db, db:
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (identifier,)).fetchone()
        guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='v4_results_no_update'").fetchone()
        db.execute("DROP TRIGGER v4_results_no_update")
        digest = state_digest([created, result])
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(result), digest, identifier))
        db.execute(guard)
    monkeypatch.setattr(v4_verification, "calculate", lambda *args, **kwargs: result)
    verification = v4_verification.verify(path, identifier)
    assert verification["checks"]["reproduced_calculation"] and verification["result_sha256"] == digest
    assert not verification["checks"]["historical_coverage_references"] and not verification["passed"]
    assert experiments.read(path, identifier)["result"] == result
    assert load_dataset(path, manifest["id"]) == frozen and sha256(capture.read_bytes()).hexdigest() == before

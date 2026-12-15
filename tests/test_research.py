from contextlib import closing
from dataclasses import replace
import hashlib
import hmac
import sqlite3

import pytest

from n_crash.fairness import record_reveal, reveal_history
from n_crash.leakage import audit_training, intact_record, record_digest
from n_crash.research_data import FEATURES, Round, fingerprint, make_features, split_indices
from n_crash.storage import connect, initialize


def synthetic(count=800):
    return [Round(str(index), index * 8_000_000, index * 8_000_000 + 1_000_000,
                  index * 8_000_000 + 2_000_000, 1.25 if index % 2 else 4.0)
            for index in range(count)]


def test_temporal_features_and_audit_reject_late_or_overlapping_inputs():
    pytest.importorskip("numpy")
    import numpy as np

    rounds = synthetic(200)
    rounds[0] = replace(rounds[0], available=rounds[1].start)
    matrix, times = make_features(rounds, 2.0)
    assert np.isnan(matrix[1, 0])
    assert times[1] is None
    assert times[2] < rounds[2].start
    splits, _ = split_indices(rounds)
    fitting = {"model": ("train",), "selection": ("validation",), "calibration": ("calibration",)}
    inputs = dict(feature_names=FEATURES, allowed_features=FEATURES, fit_dependencies=fitting)
    assert audit_training(rounds, times, splits, **inputs)["passed"]
    times[2] = rounds[2].start
    contaminated = {**splits, "holdout": splits["calibration"] + splits["holdout"]}
    report = audit_training(rounds, times, contaminated, **inputs)
    assert not report["passed"]
    assert any("unavailable" in issue for issue in report["issues"])
    assert any("overlap" in issue for issue in report["issues"])


def test_injected_dependency_and_independent_negative_control():
    pytest.importorskip("sklearn")
    import numpy as np
    from n_crash.research_models import BASELINE, benchmark
    from n_crash.research_statistics import statistical_report

    rounds = synthetic()
    injected = statistical_report([row.multiplier for row in rounds], 2.0, draws=99)
    random = np.random.default_rng(27)
    independent = statistical_report(random.exponential(size=800) + 1, 2.0, draws=99)
    assert injected["acf"][0] < -.9 and abs(independent["acf"][0]) < .15
    result = benchmark(rounds, 2.0)
    assert result["status"] == "completed"
    model = result["models"][result["selected_on_validation"]]
    assert model["holdout"]["brier"] < result["models"][BASELINE]["holdout"]["brier"] / 2
    assert model["gain"]["interval"]["lower"] > 0
    null_interval = result["negative_control"]["brier_gain"]["interval"]
    assert null_interval["lower"] <= 0
    assert result["models"]["Isotonic calibration"]["holdout"]["reliability"]
    assert result["walk_forward"]["rolling"]["model"]["rounds"] > 0
    assert "isolation_forest_flags" in result["drift"]


def test_research_records_are_append_only_and_reveal_audit_omits_keys(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    data = ("sample", "created", "dataset", "cutoff", "version", "{}", "{}")
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO research_runs VALUES (?,?,?,?,?,?,?,?)", (*data, record_digest(*data)))
        row = db.execute("SELECT * FROM research_runs").fetchone()
        assert intact_record(row)
        assert not intact_record({**dict(row), "output": '{"changed":true}'})
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("UPDATE research_runs SET output='changed'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("DELETE FROM research_runs")
    committed = hmac.new(b"key was supplied", b"revealed message", hashlib.sha256).hexdigest()
    assert record_reveal(path, committed, "revealed message", "key was supplied")["matched"]
    rows = reveal_history(path)
    assert len(rows) == 1 and rows[0]["matched"] == 1
    assert "key was supplied" not in str(rows) and "revealed message" not in str(rows)


def test_partition_and_fingerprint_over_one_million_rounds():
    rounds = [Round(str(index), 2 * index, 2 * index + 1, 2 * index + 1, 1 + index % 50 / 10, 1)
              for index in range(1_000_001)]
    splits, purged = split_indices(rounds)
    assert [len(indices) for indices in splits.values()] == [550_000, 150_000, 120_000, 180_001]
    assert not any(purged.values())
    assert fingerprint(rounds) == "829d2b86c1b8ab5cafc475ca4990f4fc2048e73a892787694218cccfb18821e2"

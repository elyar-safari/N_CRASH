from contextlib import closing
import hashlib
import json

import numpy as np
import pytest
from PySide6 import QtWidgets

from n_crash.drift_monitor import drift_alerts
from n_crash.fairness import import_round_proofs, reveal_history
from n_crash.feed_rounds import recent_lifecycle, store_round_event
from n_crash.leakage import audit_training
from n_crash.power_study import power_study
from n_crash.research_data import FEATURES, Round, load_rounds, make_features, split_indices, utc_text
from n_crash.research_diagnostics import capture_loss
from n_crash.research_models import FITTING, fit_predict
from n_crash.storage import connect, initialize, save_message
from n_crash.tab_capture import TabCapture
from n_crash.ui_theme import RoundTrend


def test_receipt_metadata_and_final_watermark_find_all_delivered_gaps(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db:
        collector = TabCapture(db, lambda _: None)
        assert collector.begin("https://ca.1xbet.com/tr/games/crash") == 204
        assert collector.batch([{"kind": "open", "connection": "a", "frame": "root", "url": "wss://example.test"}]) == 204
        assert collector.batch([{"kind": "message", "connection": "a", "seq": seq, "direction": "outgoing",
                                 "opcode": 2, "payloadSize": 123} for seq in (2, 4)]) == 204
        collector.finish([{"connection": "a", "finalSequence": 7}])
        assert capture_loss(db) == {"interior": 1, "leading": 1, "trailing": 3, "wholly_dropped": 0,
                                    "closed_with_watermark": 1}
        receipt = db.execute("""SELECT r.format,r.payload,c.opcode,c.payload_size,c.retention,c.stored_sha256
            FROM raw_messages r JOIN capture_receipts c ON r.id=c.message_id ORDER BY r.id LIMIT 1""").fetchone()
        assert (receipt["format"], receipt["opcode"], receipt["payload_size"], receipt["retention"]) == (
            "binary", 2, 123, "withheld by scope",
        )
        assert receipt["stored_sha256"] == hashlib.sha256(receipt["payload"].encode()).hexdigest()


def test_observed_stage_and_historical_proof_are_linked_without_inventing_settlement(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    stamp = "2026-11-24T13:01:00.000000+00:00"
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'observing')", (stamp,))
        db.execute("INSERT INTO connections VALUES (1,'c','root','wss://example.test',?,NULL)", (stamp,))
        message = save_message(db, 1, "c", 1, stamp, "incoming", "{}")
        store_round_event(db, 1, message, stamp, "OnStage", {"l": 42})
        assert recent_lifecycle(db)[0]["state"] == "stage observed"
        store_round_event(db, 1, message, stamp, "OnStart", {"l": 42, "ts": 1794918577908})
        assert recent_lifecycle(db)[0]["state"] == "started"
        store_round_event(db, 1, message, stamp, "OnCrash", {"l": 42, "ts": 1794918578908, "f": 2.5})
        result = recent_lifecycle(db)[0]
        assert result["state"] == "crash observed" and result["settled"] is None
        assert result["stage_received"] == stamp and result["multiplier"] == 2.5
    proof = tmp_path / "proof.json"
    entry = {"round_id": 42, "commitment": hashlib.sha256(b"sample seed").hexdigest(), "revealed": "sample seed"}
    proof.write_text(json.dumps([entry, dict(entry, round_id=99)]), encoding="utf-8")
    with pytest.raises(ValueError, match="No completed"):
        import_round_proofs(path, proof)
    assert not reveal_history(path)
    proof.write_text(json.dumps([entry, dict(entry, revealed="different")]), encoding="utf-8")
    assert import_round_proofs(path, proof)["matches"] == 1
    history = reveal_history(path)
    assert len(history) == 2 and all(row["round_id"] == "feed-42" for row in history)
    assert all(row["observed_multiplier"] == 2.5 for row in history)
    assert "sample seed" not in json.dumps(history)


def test_registered_feature_reconstruction_and_fit_slice_reject_label_leakage():
    rounds = [Round(str(i), i * 10_000_000, i * 10_000_000 + 1, i * 10_000_000 + 2, 1.2 + i % 5, 1)
              for i in range(200)]
    partitions, _ = split_indices(rounds)
    matrix, times = make_features(rounds, 2.)
    kwargs = {"feature_names": FEATURES, "allowed_features": FEATURES, "fit_dependencies": FITTING,
              "matrix": matrix, "threshold": 2.}
    assert audit_training(rounds, times, partitions, **kwargs)["passed"]
    probe = partitions["holdout"][0]
    matrix[probe, 0] = np.log(rounds[probe].multiplier)
    assert any("could not be reproduced" in issue for issue in audit_training(rounds, times, partitions, **kwargs)["issues"])

    class Estimator:
        def fit(self, values, labels):
            assert np.max(values) == 5 and list(labels) == [False, True]
            values[:] = -1

        def predict_proba(self, values):
            assert np.min(values) == 99
            return np.full((len(values), 2), .5)

    values = np.array([[1.], [5.], [99.]])
    fit_predict(Estimator, values, np.array([False, True, True]), [0, 1], [2])
    assert list(values[:, 0]) == [1., 5., 99.]


def test_power_curves_and_sustained_drift_have_independent_controls():
    power = power_study(256, repetitions=64)
    assert len(power["curves"]) == 9
    results = {row["test"]: row for row in power["curves"]}
    assert results["Ljung–Box"]["power"][-1]["rate"] > .8
    assert results["Kolmogorov–Smirnov"]["power"][-1]["rate"] > .8
    assert results["Dickey–Fuller"]["power"][-1]["rate"] > .8
    assert all(row["false_positive"]["rate"] < .2 for row in results.values())
    all_low = np.zeros(400, dtype=bool)
    probability = np.full(400, .1)
    assert not drift_alerts(all_low, probability)["alerts"]
    transient = all_low.copy()
    transient[100:200] = True
    assert not drift_alerts(transient, probability)["alerts"]
    persistent = all_low.copy()
    persistent[100:300] = True
    assert set(drift_alerts(persistent, probability)["alerts"]) == {"calibration_bias", "brier_loss"}


def test_recorded_time_window_and_incremental_chart_cache(tmp_path, monkeypatch):
    path = tmp_path / "archive.sqlite3"
    initialize(path)
    start = 1_750_000_000_000_000
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'recorded',?,NULL,'stopped')", (utc_text(start),))
        db.executemany("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
            VALUES (1,?,?,?,?,2,'fixture')""",
                       ((str(i), utc_text(start), utc_text(start + i * 10), utc_text(start + i * 10 + 1))
                        for i in range(200)))
    rounds, _ = load_rounds(path, utc_text(start + 1991), recorded_session=1, since=utc_text(start + 1800))
    assert len(rounds) == 20 and rounds[0].identifier == "180"
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["chart", "-platform", "offscreen"])
    trend = RoundTrend()
    trend.set_values((1., 2., 4.))
    calls = []
    monkeypatch.setattr("n_crash.ui_theme.math.log2", lambda value: calls.append(value) or 3.)
    trend.set_values((2., 4., 8.))
    trend.set_values((2., 4., 8.))
    assert trend.log_values == (1., 2., 3.) and calls == [8.]
    trend.close()

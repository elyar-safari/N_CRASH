from contextlib import closing
from datetime import datetime, timedelta, timezone
import json

import pytest

from n_crash.istanbul import ClockCheck, istanbul
from n_crash.live_times import LiveRounds, keys
from n_crash.research_data import Round, microseconds, utc_text
from n_crash.storage import TARGET, connect, initialize
from n_crash.tab_capture import TabCapture
from n_crash.time_validation import compare_time_features, replay_trace


def test_istanbul_midnight_and_clock_step():
    before = "2026-11-26T20:59:59+00:00"
    after = "2026-11-26T21:00:00+00:00"
    assert istanbul(before).strftime("%Y-%m-%d %H:%M:%S") == "2026-11-26 23:59:59"
    assert istanbul(after).strftime("%Y-%m-%d %H:%M:%S") == "2026-11-27 00:00:00"
    assert keys(microseconds(before))[2:5] == ("Thursday", "2026-11-26", "23:45")
    assert keys(microseconds(after))[2:5] == ("Friday", "2026-11-27", "00:00")
    assert istanbul("2014-01-01T12:00:00+00:00").utcoffset() == timedelta(hours=2)
    with pytest.raises(ValueError, match="offset-aware"):
        istanbul("2026-11-26T21:00:00")
    check = ClockCheck()
    wall = datetime.fromisoformat(before)
    check.read(wall, 100)
    check.read(wall + timedelta(seconds=1), 101)
    assert check.last_jump is None
    check.read(wall + timedelta(seconds=18), 102)
    assert check.last_jump == 16


def test_incremental_time_index_uses_commits_and_deduplicates(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    then = datetime.now(timezone.utc) - timedelta(minutes=3)
    stamp = int(then.timestamp() * 1000)
    study = LiveRounds(path)
    def now():
        return microseconds(datetime.now(timezone.utc).isoformat(timespec="microseconds"))

    def send(capture, seq, *summary):
        return capture.batch([{"kind": "message", "connection": "fixture", "seq": seq,
                               "direction": "incoming", "summary": list(summary)}])

    commit_sizes = []
    def notification():
        with closing(connect(path)) as reader:
            commit_sizes.append(reader.execute("SELECT count(*) FROM rounds").fetchone()[0])

    assert study.snapshot(now(), None, "Hour of day")["total"] == 0
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None, rounds_changed=notification)
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "connection": "fixture", "frame": "root",
                               "url": "wss://fixture.example"}]) == 204
        assert send(capture, 1, {"target": "OnCrash", "l": 42, "f": 4.1, "ts": stamp + 250}) == 204
        assert study.snapshot(now(), None, "Hour of day")["total"] == 0
        assert send(capture, 2, {"target": "OnStart", "l": 42, "ts": stamp}) == 204
        sample = study.snapshot(now(), 900, "Minute of hour", include_groups=True)
        assert sample["total"] == 1 and sample["latest"].identifier == "feed-42"
        assert next(iter(sample["groups"].values()))["median"] == 4.1
        assert send(capture, 3, {"target": "OnCrash", "l": 42, "f": 4.1, "ts": stamp + 250}) == 204
        duplicate = study.snapshot(now(), 900, "Minute of hour", include_groups=True)
        assert duplicate["revision"] == sample["revision"]
        assert duplicate["summary"] is sample["summary"]
        assert send(capture, 4, {"target": "OnStart", "l": 95, "ts": stamp + 1000}) == 204
        assert study.snapshot(now(), None, "Hour of day")["overdue"] == 1
        assert send(capture, 5, {"target": "OnCrash", "l": 95, "f": 1.4, "ts": stamp + 1500}) == 204
        changed = study.snapshot(now(), 900, "Minute of hour", include_groups=True)
        assert changed["overdue"] == 0 and changed["total"] == 2
        assert changed["latest"].identifier == "feed-95"
        assert changed["summary"]["median"] == pytest.approx(2.75)
        assert changed["summary"]["at_two"] == .5
        assert changed["summary"]["ci95"][0] < .5 < changed["summary"]["ci95"][1]
        assert send(capture, 6, {"target": "OnStart", "l": 101, "ts": stamp + 600_000},
                    {"target": "OnCrash", "l": 101, "ts": stamp + 601_000, "f": 9.2}) == 204
        assert send(capture, 7, {"target": "OnStart", "l": 102, "ts": stamp + 2200},
                    {"target": "OnCrash", "l": 102, "ts": stamp + 2500, "f": 2.6}) == 204
        safe = study.snapshot(now(), None, "Hour of day")
        assert safe["future_dated"] == 1 and safe["total"] == 3 and safe["latest"].identifier == "feed-102"
        assert "feed-101" not in study.rows
    assert commit_sizes == [1, 1, 1, 2, 2, 3, 4]


def test_offline_chronology_and_independent_controls():
    np = pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    rng = np.random.default_rng(73)
    origin = microseconds("2026-11-19T00:00:00+00:00")
    rounds = [Round(str(i), origin + i * 600_000_000, origin + i * 600_000_000 + 100,
                    origin + i * 600_000_000 + 200, float(value))
              for i, value in enumerate(1 + rng.exponential(1.45, 620))]
    result = compare_time_features(rounds, negative=True)
    assert result["status"] == "completed" and result["audit"]["passed"]
    assert result["fit_protocol"]["ensemble_fit_end_us"] < result["partitions"]["validation"]["from_us"]
    assert result["partitions"]["validation"]["to_us"] < result["partitions"]["holdout"]["from_us"]
    assert "Stacked ensemble · Istanbul time" in result["holdout"]["time_tests"]
    for suffix in ("no time", "Istanbul time"):
        fitted = result["fitted_models"][f"Stacked ensemble · {suffix}"]
        options, stopping = (fitted["optimization"][name] for name in ("settings", "stopping"))
        count = result["fit_protocol"]["ensemble_rows"]
        assert options["C"] == .3 and options["max_iter"] == 200 and options["solver"] == "lbfgs"
        assert stopping["convergence_warnings"] == [] and not stopping["iteration_limit_reached"]
        assert fitted["fit_inputs"]["probability_matrix"]["shape"] == [count, len(fitted["components"])]
        assert fitted["fit_inputs"]["binary_outcome"]["shape"] == [count]
    assert not result["supported_on_both"] and not result["eligible_for_live"]
    assert result["diagnostics"]["distinct_features"] > 1 and result["diagnostics"]["unique_outputs"] > 1
    corrupt = [rounds[1], rounds[0], *rounds[2:]]
    assert compare_time_features(corrupt, negative=True)["status"] == "rejected"


def test_diagnostics_distinguish_constant_and_propagate_distinct_values(monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    from PySide6 import QtWidgets
    from n_crash import gui

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    stamp = microseconds("2026-11-25T07:00:00+00:00")
    rows = [Round("a", stamp, stamp, stamp, 2.), Round("b", stamp + 1, stamp + 1, stamp + 1, 3.)]
    inputs = np.array([[.1, .2], [.4, .5]], dtype=np.float32)
    constant = replay_trace(rows, inputs, [.49, .49], "Test", utc_text(stamp), utc_text(stamp))
    assert constant["constant_output"] and constant["distinct_features"] == 2
    outputs = [.49999999999971, .49999999999982]
    trace = replay_trace(rows, inputs, outputs, "Fixture", utc_text(stamp), utc_text(stamp))
    name = "Logistic regression · Istanbul time"
    held = {"models": {name: {"brier": .25}}, "time_tests": {
        name: {"holm_p": .8, "interval": {"lower": -.05, "upper": .05}},
    }}
    try:
        window.show_time_validation({"version": "fixture", "created": utc_text(stamp), "status": "completed",
                                     "diagnostics": trace, "holdout": held, "validation": {}, "dataset": {},
                                     "partitions": {}, "unavailable": {}, "supported_on_both": [],
                                     "eligible_for_live": False})
        visible = json.loads(window.pipeline_report.toPlainText())
        assert [record["raw_output"] for record in visible["records"]] == outputs
        assert not visible["constant_output"] and visible["records"][0]["numeric_precision"] == "binary64"
        assert "No validated live predictive signal" in window.model_status.text()
    finally:
        window.close()
        app.processEvents()

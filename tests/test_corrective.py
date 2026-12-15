from contextlib import closing
import csv
import logging
from pathlib import Path

import numpy as np
import pytest

from n_crash.adaptive_time import TIME_COLUMNS, temporal_matrix
from n_crash.companion import snapshot
from n_crash.feature_store import materialize, verify
from n_crash.forecast_records import read_forecast_records
from n_crash.formula_expression import equivalence_key, evaluate, parse
from n_crash.formula_lab import synthetic_rounds
from n_crash.formula_provenance import verify_inputs
from n_crash.research import CATALOG_VERSION, FORMULA_VERSION, save_run
from n_crash.research_data import utc_text
from n_crash.storage import connect, initialize
from n_crash.studio.archive import load_archive


def archived(run, name):
    return {
        "status": "completed", "dataset": {"rounds": 2, "sha256": "synthetic", "cutoff": "2026-11-27T15:00:00+00:00"},
        "candidates": [{"id": "formula", "method": name, "expression": "2.2", "formula_version": "test-1",
                        "formula_family": "Synthetic", "status": "Rejected",
                        "holdout": {"point_estimates": [2.2, 2.2], "metrics": {"brier": .18, "rounds": 2}}}],
        "validated": [], "marker": run,
        "holdout_observations": [{"round_id": "=round-1", "started": "2026-11-27T14:00:00+00:00", "actual": 2.5},
                                 {"round_id": "round-2", "started": "2026-11-27T14:00:20+00:00", "actual": 3.}],
    }


def test_invalid_newest_archive_preserves_older_record_and_corrupt_evidence(tmp_path, caplog):
    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    older = save_run(path, archived("old", "Older result"), {}, FORMULA_VERSION)
    newest = save_run(path, archived("new", "Newest result"), {}, CATALOG_VERSION)
    with closing(connect(path)) as db, db:
        original = db.execute("SELECT output FROM research_runs WHERE id=?", (newest["id"],)).fetchone()[0]
        db.execute("DROP TRIGGER research_runs_keep_update")
        db.execute("UPDATE research_runs SET digest='bad fixture digest' WHERE id=?", (newest["id"],))
    warnings = []
    with caplog.at_level(logging.WARNING):
        record, (indices, _) = load_archive(path, lambda: warnings.append("skipped"))
    assert record["id"] == older["id"] and indices == (0, 1)
    assert warnings == ["skipped"] and "Skipped an invalid" in caplog.text
    with closing(connect(path, read_only=True)) as db:
        row = db.execute("SELECT output,digest FROM research_runs WHERE id=?", (newest["id"],)).fetchone()
        assert tuple(row) == (original, "bad fixture digest")
    assert [entry["kind"] for entry in read_forecast_records(path)] == ["corrupted", "historical-experiment"]


def store_rounds(path, count, start=0):
    with closing(connect(path)) as db, db:
        if not start:
            db.execute("INSERT INTO capture_sessions(id,source,started,status) VALUES (1,'recorded',?,'ended')",
                       (utc_text(0),))
        for i in range(start, count):
            first = utc_text(i * 12_000_000)
            end = utc_text(i * 12_000_000 + 3_000_000)
            db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence) "
                       "VALUES (1,?,?,?,?,?,'synthetic')", (str(i), first, first, end, 2. + i))


def test_feature_cache_append_repair_read_only_and_no_future_values(tmp_path, monkeypatch):
    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    store_rounds(path, 4)
    settings = {"recorded_session": 1, "cutoff": utc_text(200_000_000)}
    first = materialize(path, **settings)
    assert first["rounds"] == 4 and first["rows"] == first["changes"] == 60
    assert materialize(path, **settings)["changes"] == 0
    assert verify(path, first["profile"])["rows"] == 60
    store_rounds(path, 6, start=4)
    assert materialize(path, **settings)["changes"] == 30
    with closing(connect(path)) as db, db:
        assert db.execute("SELECT count(*) FROM candidate_features WHERE available>=cutoff").fetchone()[0] == 0
        row = db.execute("SELECT value FROM candidate_features WHERE round_id='4' AND name='lag_1'").fetchone()
        assert row[0] == pytest.approx(np.log(5.))
        db.execute("UPDATE candidate_features SET value=444 WHERE round_id='4' AND name='lag_1'")
    with pytest.raises(ValueError, match="differs"):
        verify(path, first["profile"])
    assert materialize(path, **settings)["changes"] == 1
    assert verify(path, first["profile"])["rows"] == 90
    with closing(connect(path)) as db, db:
        db.execute("UPDATE candidate_features SET available=? WHERE round_id='4' AND name='lag_1'", (utc_text(0),))
    with pytest.raises(ValueError, match="independent reference"):
        verify(path, first["profile"])
    assert materialize(path, **settings)["changes"] == 1
    with monkeypatch.context() as scoped:
        scoped.setattr("n_crash.feature_store.reconstruct", None)
        assert verify(path, first["profile"])["rows"] == 90
    with closing(connect(path)) as db, db:
        db.execute("DELETE FROM candidate_features WHERE profile=? AND round_id='4' AND name='lag_1'", (first["profile"],))
    assert materialize(path, **settings)["changes"] == 1
    with closing(connect(path)) as db, db:
        db.execute("UPDATE rounds SET multiplier=NULL WHERE session_id=1 AND round_id='5'")
    removed = materialize(path, **settings)
    assert removed["changes"] == 15 and removed["rounds"] == 5
    assert verify(path, first["profile"])["rows"] == 75
    with closing(connect(path, read_only=True)) as db, pytest.raises(Exception, match="readonly"):
        db.execute("DELETE FROM candidate_features")


def test_telemetry_export_reapplies_redaction_for_old_rows(tmp_path):
    import json
    from n_crash.exporting import export

    db_path = tmp_path / "capture.sqlite3"
    initialize(db_path)
    observed = "2026-11-27T14:00:00+00:00"
    with closing(connect(db_path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'ended')", (observed,))
        db.execute("INSERT INTO connections VALUES (1,'c','root',?,?,NULL)",
                   ("wss://user:fixture-secret@fixture.invalid/fixture-secret?q=fixture-secret", observed))
        db.execute("INSERT INTO raw_messages VALUES (1,1,'c',1,?,'incoming','text',?)",
                   (observed, '{"api_token":"fixture-secret","score":2.6}\x1efixture-secret\x1e'))
        db.execute("INSERT INTO parsed_events VALUES (1,0,'json','Fixture',?)",
                   ('{"userId":"fixture-secret","score":2.6}',))
    path = tmp_path / "telemetry.json"
    export(db_path, path, ("",) * 6)
    raw = path.read_text(encoding="utf-8")
    assert "fixture-secret" not in raw
    record = json.loads(raw)[0]
    assert record["url"] == "wss://fixture.invalid"
    assert json.loads(record["parsed"]) == {"userId": "[redacted]", "score": 2.6}
    assert record["payload"].endswith("[unstructured data withheld]\x1e")
    with closing(connect(db_path, read_only=True)) as db:
        assert "fixture-secret" in db.execute("SELECT payload FROM raw_messages").fetchone()[0]


def test_calendar_and_historical_model_input_contamination_rejected():
    rows = synthetic_rounds("known", 57, 425)
    x, history, times = temporal_matrix(rows, 2., lambda: None, window_minutes=15, recent_days=4)
    def check(values=x, past=history, ledger=times):
        return verify_inputs(rows, values, past, ledger, 2., lambda: None, calendar=(15, 4))
    assert check()["rounds"] == len(rows)
    for feature in ("lag_1", "hour_sin_2", "local_day", "same_clock_recent_count"):
        poisoned = x.copy()
        poisoned[213, TIME_COLUMNS.index(feature)] = 999
        with pytest.raises(ValueError, match="row 214"):
            check(values=poisoned)
    poisoned_history = history.copy()
    poisoned_history[180, -1] = 12.
    with pytest.raises(ValueError, match="row 181"):
        check(past=poisoned_history)
    times[220] = rows[220].start
    with pytest.raises(ValueError, match="row 221"):
        check(ledger=times)


def test_library_reference_rejects_poison_from_the_feature_writer(monkeypatch):
    from n_crash import formula_library

    rows = synthetic_rounds("known", 57, 425)
    original = formula_library.write_library_features

    def contaminated(target, history, outcomes, threshold):
        original(target, history, outcomes, threshold)
        if outcomes:
            target[formula_library.COLUMNS.index("arithmetic_8")] += .5

    monkeypatch.setattr(formula_library, "write_library_features", contaminated)
    values, history, times = formula_library.replay_matrix(rows, 2., lambda: None)
    with pytest.raises(ValueError, match="Historical feature values differ"):
        verify_inputs(rows, values, history, times, 2., lambda: None)


def test_markov_recovers_harmonic_fixture_and_rejects_constant_inputs():
    pytest.importorskip("statsmodels.tsa.regime_switching.markov_regression")
    from n_crash.adaptive_time import switching

    rows = synthetic_rounds("known", 57, 421)
    x, history, _ = temporal_matrix(rows, 5., lambda: None, window_minutes=15, recent_days=4)
    y = np.array([row.multiplier for row in rows])
    training = np.flatnonzero(np.isfinite(history[:285, -20]))
    model = switching(history[training], y[training])
    points, guards = model.predict(x[300:305], history[300:305])
    assert np.isfinite(points).all() and (points > 0).all() and not guards.any()
    second = switching(history[training], y[training])
    np.testing.assert_allclose(second.predict(x[300:305], history[300:305])[0], points, rtol=1e-10)
    with pytest.raises(ValueError, match="varying outcomes"):
        switching(np.ones_like(history[training]), np.ones(len(training)))


def test_adapter_preserves_operator_contract_without_deduplicating_distinct_protection():
    columns = ("x", "z")
    data = np.array([[-4., -.002], [0., 0.], [.0001, 1.]])
    a = parse("sqrt(x) + div(x, z)", columns, gplearn=True)
    b = parse("div(x,z) + sqrt(x)", columns, gplearn=True)
    native = parse("sqrt(x) + div(x, z)", columns)
    assert equivalence_key(a) == equivalence_key(b)
    assert equivalence_key(a) != equivalence_key(native)
    values, guards = evaluate(a, data, columns)
    assert not guards.any()
    assert values == pytest.approx([2002, 1, .0101])


def test_companion_and_studio_export_consume_allowlisted_archive(monkeypatch, tmp_path):
    from PySide6 import QtCore, QtWidgets as Qt
    from n_crash.studio.comparison import FormulaComparison
    from n_crash.studio.leaderboard import Leaderboard

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = Qt.QApplication.instance() or Qt.QApplication([])
    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    save_run(path, archived("old", "+formula"), {}, FORMULA_VERSION)
    output = snapshot(path)
    assert set(output) == {"contract_version", "as_of_utc", "completed_rounds", "research",
                           "formula_registry", "application_health", "database_statistics"}
    assert output["research"]["results"][0]["holdout"]["brier"] == .18
    record, matched = load_archive(path)
    comparison = FormulaComparison(lambda: None, lambda: None, lambda *a, **k: None)
    board = Leaderboard(lambda _: None)
    comparison.load(record, matched)
    board.load(record, matched)
    assert board.grid.item(0, 9).text() == "test-1"
    assert board.grid.item(0, 11).text() == "0.18000"
    assert board.grid.item(0, 12).text() == "—"
    board.status_filter.setCurrentText("Rejected")
    assert board.grid.rowCount() == 1
    header = comparison.matches.horizontalHeader()
    for column in (0, 2, 3, 4, 5, 6):
        title = comparison.matches.model().headerData(column, header.orientation())
        assert header.sectionSize(column) > header.fontMetrics().horizontalAdvance(title) + 16
    destination = tmp_path / "export.csv"
    comparison.export_csv(destination)
    original = destination.read_bytes()
    with pytest.raises(FileExistsError):
        comparison.export_csv(destination)
    assert destination.read_bytes() == original
    invalid = tmp_path / "missing directory" / "export.csv"
    with pytest.raises(OSError):
        comparison.export_csv(invalid)
    assert not invalid.exists()
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2 and rows[0]["round_id"] == "'=round-1"
    assert rows[0]["formula"] == "'+formula" and rows[0]["istanbul_start"].endswith("+03:00")
    assert rows[0]["estimate_multiplier"] == "2.2"
    comparison.close()
    board.close()
    app.processEvents()


def test_comparison_drag_and_crosshair_keep_a_bounded_window(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from PySide6 import QtCore, QtTest, QtWidgets as Qt
    from n_crash.point_tolerance import matched_replay
    from n_crash.studio.comparison import FormulaComparison

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = Qt.QApplication.instance() or Qt.QApplication([])
    payload = archived("synthetic", "Drag fixture")
    start = datetime(2026, 11, 27, 14, tzinfo=timezone.utc)
    payload["holdout_observations"] = [
        {"round_id": f"fixture-{i}", "started": (start + timedelta(seconds=i*10)).isoformat(), "actual": 2.5}
        for i in range(90)
    ]
    payload["candidates"][0]["holdout"]["point_estimates"] = [2.2] * 90
    view = FormulaComparison(lambda: None, lambda: None, lambda *a, **k: None)
    view.resize(1200, 720)
    view.show()
    view.load(payload, matched_replay(payload))
    app.processEvents()
    chart = view.chart
    origin = chart.area().center().toPoint()
    QtTest.QTest.mouseMove(chart, origin)
    assert chart.highlight is not None and chart.cross_y == origin.y()
    assert view.seek.value() == 30
    QtTest.QTest.mousePress(chart, QtCore.Qt.MouseButton.LeftButton, pos=origin)
    QtTest.QTest.mouseMove(chart, origin + QtCore.QPoint(100, 0))
    QtTest.QTest.mouseRelease(chart, QtCore.Qt.MouseButton.LeftButton, pos=origin + QtCore.QPoint(100, 0))
    assert 0 <= view.seek.value() < 30
    assert len(view.visible_rows) == 60
    view.close()


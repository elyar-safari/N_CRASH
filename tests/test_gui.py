import time
from contextlib import closing
from importlib.util import find_spec

from PySide6 import QtCore, QtWidgets

from n_crash import gui
from n_crash.chart_rounds import EVIDENCE
from n_crash.storage import connect, utc


def test_window_offscreen(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    window.show()
    end = time.monotonic() + 5
    while time.monotonic() < end and "SQLite connected" not in window.stats_header.text():
        app.processEvents()
        time.sleep(0.01)
    assert "SQLite connected" in window.stats_header.text()
    assert [window.nav.item(i).text() for i in range(window.nav.count())] == [
        "Dashboard", "Browser", "Live Monitor", "Formula Laboratory", "Formula Comparison",
        "Leaderboard", "Temporal Analysis", "Database", "Settings",
    ]
    for route in window.pages:
        if route != "Built-in Browser":
            window.open_page(route)
            assert window.shell.current_page == route
    window.shell.toggle.click()
    assert window.shell.collapsed and window.nav.item(0).toolTip() == "Dashboard"
    window.shell.toggle.click()
    assert not window.shell.collapsed
    window.open_page("Database Intelligence")
    wait_until(app, lambda: "0 stored rows" in window.database_view.fields["Rounds"].text())
    assert [window.prediction_tabs.tabText(i) for i in range(window.prediction_tabs.count())] == [
        "Live research", "Time comparison", "History by time", "Patterns", "Backtest", "Diagnostics",
    ]
    window.open_time_comparison()
    assert window.nav.currentItem().text() == "Temporal Analysis"
    assert window.prediction_tabs.tabText(window.prediction_tabs.currentIndex()) == "Time comparison"
    assert window.threshold.isHidden()
    window.show_statistics({"histogram": {"[1, 2)": 2, "[2, inf)": 1}})
    assert len(window.chart_view.chart().series()) == 1
    window.show_statistics({"rounds": 0})
    assert not window.chart_view.chart().series()
    window.close()


def test_statistics_automatically_reads_completed_chart_rounds(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    database = tmp_path / "capture.sqlite3"
    monkeypatch.setattr(gui, "DATABASE", database)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    window.show()
    try:
        wait_until(app, lambda: "SQLite connected" in window.stats_header.text())
        with closing(connect(database)) as db, db:
            timestamp = utc()
            session = db.execute(
                "INSERT INTO capture_sessions(source,started,status) VALUES ('live',?,'observing')",
                (timestamp,),
            ).lastrowid
            db.execute(
                "INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)"
                " VALUES (?,?,?,?,?,1.52,?)",
                (session, "screen-1", timestamp, timestamp, timestamp, EVIDENCE),
            )
        window.open_page("Statistics")
        wait_until(app, lambda: '"rounds": 1' in window.statistics.toPlainText())
        assert '"maximum": 1.52' in window.statistics.toPlainText()
    finally:
        window.close()


def test_formula_round_comparison_shows_aligned_scores_and_can_find_any_round(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from n_crash.formula_comparison_ui import RoundComparison

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    result = {
        "holdout_observations": [{"round_id": f"feed-{i:03d}", "started": "2026-11-26T15:33:12+00:00",
                                  "actual": 1.91} for i in range(101)],
        "baseline": {"holdout": {"point": 2.}},
        "candidates": [
            {"id": "a", "method": "First", "expression": "2.50",
             "holdout": {"raw_outputs": [2.5] * 101, "metrics": {"mae": .59}}},
            {"id": "b", "method": "Second", "expression": "0.75",
             "holdout": {"raw_outputs": [.75] * 101, "metrics": {"mae": .91}}},
            {"id": "c", "method": "Sparse", "expression": "Lag-based calculation",
             "holdout": {"raw_outputs": [2.5, None, 3.5] + [None] * 98}},
        ],
    }
    view = RoundComparison(result, selected="a")
    assert view.table.rowCount() == 100 and view.next.isEnabled()
    assert [view.table.item(0, i).text() for i in range(8)] == [
        "2026-11-26", "18:33:12", "feed-000", "2.5×", "1.91×", "0.59×", "0.09×", "-0.5×"]
    view.next.click()
    assert view.table.rowCount() == 1 and view.table.item(0, 2).text() == "feed-100"
    view.search.setText("035")
    assert view.table.rowCount() == 1 and view.table.item(0, 2).text() == "feed-035"
    view.formula.setCurrentIndex(view.formula.findData("b"))
    assert [view.table.item(0, i).text() for i in range(3, 8)] == ["1×", "1.91×", "0.91×", "0.09×", "-0.82×"]
    assert view.table.item(0, 8).text() == "47.6%"
    view.tabs.setCurrentIndex(1)
    assert [line.name() for line in view.chart.chart().series()] == ["Actual", "Estimate"]
    for index in range(1, view.chart_kind.count()):
        view.chart_kind.setCurrentIndex(index)
        assert view.chart.chart().series()
    view.search.setText("missing")
    assert view.table.rowCount() == 0 and not view.next.isEnabled()
    view.search.clear()
    view.formula.setCurrentIndex(view.formula.findData("c"))
    view.chart_kind.setCurrentIndex(0)
    assert view.table.item(1, 3).text() == "—"
    assert view.table.item(1, 4).text() == "1.91×"
    assert [series.count() for series in view.chart.chart().series()] == [100, 2]
    assert view.chart.chart().series()[1].metaObject().className() == "QScatterSeries"
    view.close()


def test_studio_replay_uses_the_same_frozen_cohort_as_leaderboard(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from n_crash.point_tolerance import matched_replay
    from n_crash.studio.comparison import FormulaComparison
    from n_crash.studio.leaderboard import Leaderboard

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    observations = [dict(round_id=f"fixture-{i}", started=f"2026-11-{25+i//10:02}T15:33:{i:02}+00:00", actual=2.)
                    for i in range(20)]
    data = {"id": "test-archive", "holdout_observations": observations,
            "baseline": {"holdout": {"point": 3.}}, "candidates": [
                {"id": "a", "method": "Alpha", "expression": "fixture a", "status": "Rejected",
                 "holdout": {"point_estimates": [2.1] * 20}},
                {"id": "b", "method": "Beta", "expression": "fixture b", "status": "Rejected",
                 "holdout": {"point_estimates": [None] + [3.] * 19}},
            ]}
    saved, clicks = [], []
    replay = FormulaComparison(lambda: clicks.append("reload"), lambda: clicks.append("live"),
                               lambda identifier, **settings: saved.append((identifier, settings)))
    ladder = Leaderboard(replay.select_formula)
    cohort = matched_replay(data)
    replay.load(data, cohort)
    ladder.load(data, cohort)
    assert len(replay.filtered) == ladder.scores["a"]["rounds"] == ladder.scores["b"]["rounds"] == 19
    assert replay.matches.model().index(0, 1).data() == "25 Nov 2026 · 18:33:01"
    assert replay.matches.model().index(0, 4).data() == "0.1×"
    replay.select_formula("b")
    assert len(replay.chart.series) == 3 and replay.matches.model().index(0, 4).data() == "1×"
    replay.tolerance.unit.setCurrentIndex(1)
    replay.tolerance.limit.setValue(50)
    assert replay.matches.model().index(0, 6).data() == "Within"
    assert replay.chart.bounds[1][0] == 3.
    replay.save.click()
    assert saved == [("test-archive", {"unit": "relative", "limit": 50.})]
    replay.scale.setCurrentIndex(1)
    assert not replay.chart.logarithmic
    replay.band.click()
    assert not replay.chart.bounds
    replay.span.setValue(10)
    replay.play.click()
    replay.advance()
    assert replay.seek.value() == 1
    replay.play.click()
    replay.pick_round(0)
    assert "Predicted 3×" in replay.selected_result.text()
    replay.from_date.setDate(QtCore.QDate(2026, 11, 26))
    assert len(replay.filtered) == 10
    replay.through_time.setTime(QtCore.QTime(18, 30))
    assert not replay.filtered and replay.matches.model().rowCount() == 0
    ladder.grid.sortItems(4, QtCore.Qt.SortOrder.AscendingOrder)
    ladder.grid.setCurrentCell(0, 0)
    assert ladder.grid.item(0, 0).text() == "Alpha"
    ladder.replay.click()
    assert replay.focus.currentData() == "a"
    replay.close()
    ladder.close()


def wait_until(app, check):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        app.processEvents()
        if check():
            return
        time.sleep(0.015)
    assert check()

def test_prediction_page_updates_on_committed_verified_rounds(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone
    from threading import Thread

    from n_crash.storage import TARGET
    from n_crash.tab_capture import TabCapture

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    database = tmp_path / "capture.sqlite3"
    monkeypatch.setattr(gui, "DATABASE", database)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    window.show()
    try:
        wait_until(app, lambda: "SQLite connected" in window.stats_header.text())
        window.open_page("Prediction Research")
        now = datetime.now(timezone.utc)
        epoch = int((now - timedelta(seconds=100)).timestamp() * 1000)

        def feed_round(identifier, multiplier, offset, outbound):
            with closing(connect(database)) as db:
                capture = TabCapture(db, lambda _: None, rounds_changed=window.rounds_committed.emit)
                capture.begin(TARGET)
                code = capture.batch([
                    {"kind": "open", "frame": "root", "connection": "a", "url": "wss://fixture.test"},
                    {"kind": "message", "connection": "a", "seq": 1, "direction": "incoming",
                      "summary": [{"target": "OnStage", "l": identifier, "ts": epoch + offset - 1000},
                                  {"target": "OnStart", "l": identifier, "ts": epoch + offset},
                                  {"target": "OnCrash", "l": identifier, "ts": epoch + offset + 2000,
                                   "f": multiplier}]},
                ])
                outbound.append((code, db.execute("SELECT count(*) FROM round_forecasts").fetchone()[0]))

        for identifier, multiplier, offset in [(1, 1.35, 0), (2, 4.75, 10_000)]:
            saved = []
            writer = Thread(target=feed_round, args=(identifier, multiplier, offset, saved))
            writer.start()
            wait_until(app, lambda: window.live_multiplier.text() == f"{multiplier:g}×")
            writer.join()
            assert saved == [(204, 0)]
            assert f"feed-{identifier}" in window.live_forecast.text()
        assert "2 verified rounds" in window.live_forecast.text()
        assert window.history_median.text() == "3.05×"
        window.show_freshness(datetime.now(timezone.utc) + timedelta(minutes=4))
        assert window.live_freshness.text().startswith("Stale")
        assert "No reliable live predictive signal" in window.model_status.text()
    finally:
        window.close()


def test_prediction_experiment_runs_on_archive_without_round_tracker_selection(monkeypatch, tmp_path):
    import json

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    database = tmp_path / "capture.sqlite3"
    archive = tmp_path / "rounds.jsonl"
    rows = [
        {"round_id": n + 1, "f": 1.25 if n % 2 else 2.5,
         "start_ts": 1700000000000 + n * 10000, "crash_ts": 1700000000000 + n * 10000 + 2000}
        for n in range(30)
    ]
    archive.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    monkeypatch.setattr(gui, "DATABASE", database)
    monkeypatch.setattr(gui, "ROUND_ARCHIVE", archive)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    window.show()
    try:
        wait_until(app, lambda: window.stats_header.text() == "SQLite connected")
        window.open_page("Prediction Research")
        window.prediction_tabs.setCurrentIndex(4)
        assert window.sessions.count() == 0
        window.experiment_button.click()
        wait_until(app, lambda: "9 evaluated rounds" in window.experiment_status.text())
        assert window.prediction.isVisible()
        with closing(connect(database)) as db:
            assert db.execute("SELECT count(*) FROM experiment_predictions").fetchone()[0] == 9
    finally:
        window.close()


def test_individual_rounds_use_the_same_clock_window_across_dates(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    try:
        wait_until(app, lambda: "SQLite connected" in window.stats_header.text())
        window.comparison_follow.setChecked(False)
        window.comparison_start.setTime(QtCore.QTime(18, 33))
        window.comparison_rounds = (
            ("2026-11-24T15:33:20+00:00", None, 2.8),
            ("2026-11-25T15:32:59+00:00", None, 1.21),
            ("2026-11-25T15:33:05+00:00", None, 4.01),
            ("2026-11-25T15:33:20.999999+00:00", None, 3.15),
            ("2026-11-25T15:33:45+00:00", None, 1.45),
            ("2026-11-25T15:34:00+00:00", None, 1.33),
        )
        window.show_time_comparison()
        table = window.tables["Individual rounds"]
        assert window.comparison_start.time() == QtCore.QTime(18, 33)
        assert window.round_date.currentText() == "All dates"
        assert [table.horizontalHeaderItem(i).text() for i in range(3)] == ["Date", "Time", "Score"]
        assert [[table.item(row, i).text() for i in range(3)] for row in range(table.rowCount())] == [
            ["Wed, 25 Nov 2026", "18:33:05", "4.01×"],
            ["", "18:33:20", "3.15×"],
            ["", "18:33:45", "1.45×"],
            ["Tue, 24 Nov 2026", "18:33:20", "2.8×"],
        ]
        assert table.item(1, 0).toolTip() == "2026-11-25"
        assert window.round_next.isHidden()
        assert window.comparison_table.isHidden()
        window.round_summary_toggle.setChecked(True)
        assert not window.comparison_table.isHidden()
        assert window.comparison_table.item(0, 1).text() == "3"
        window.round_summary_toggle.setChecked(False)
        window.round_date.setCurrentText("2026-11-24")
        assert table.rowCount() == 1
        assert [table.item(0, i).text() for i in range(3)] == ["Tue, 24 Nov 2026", "18:33:20", "2.8×"]
        window.round_date.setCurrentText("All dates")
        window.comparison_mode.setCurrentText("Match one second")
        window.comparison_start.setTime(QtCore.QTime(18, 33, 20))
        assert [[table.item(row, i).text() for i in range(3)] for row in range(table.rowCount())] == [
            ["Wed, 25 Nov 2026", "18:33:20", "3.15×"],
            ["Tue, 24 Nov 2026", "18:33:20", "2.8×"],
        ]
        window.comparison_mode.setCurrentText("Custom window")
        window.comparison_end.setTime(QtCore.QTime(18, 33, 45))
        assert table.rowCount() == 2
        window.comparison_end.setTime(QtCore.QTime(18, 34, 1))
        assert table.rowCount() == 4
        assert [table.item(2, i).text() for i in range(3)] == ["", "18:34:00", "1.33×"]

        window.comparison_rounds = tuple(
            (f"2026-11-25T15:33:{second:02d}+00:00", None, 2.8) for second in range(13)
        )
        window.comparison_mode.setCurrentText("Match one minute")
        window.comparison_start.setTime(QtCore.QTime(18, 33))
        assert table.rowCount() == 12
        assert window.round_page_status.text() == "1–12 of 13 rounds"
        window.round_next.click()
        assert [table.item(0, i).text() for i in range(3)] == ["Wed, 25 Nov 2026", "18:33:12", "2.8×"]
        assert window.round_page_status.text() == "13 of 13 rounds"
    finally:
        window.close()


def test_time_comparison_follows_istanbul_clock_and_allows_manual_time(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    now = ["2026-11-26T19:37:55+00:00"]
    monkeypatch.setattr(gui.ClockCheck, "read", lambda self: gui.istanbul(now[0]))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    try:
        window.show()
        window.open_time_comparison()
        window.comparison_rounds = (
            ("2026-11-25T19:37:06+00:00", None, 2.8),
            ("2026-11-25T19:38:00+00:00", None, 3.1),
            ("2026-11-25T19:38:01+00:00", None, 4.2),
        )
        window.show_time_comparison()
        table = window.tables["Individual rounds"]
        assert window.comparison_follow.isChecked()
        assert window.comparison_start.isReadOnly()
        assert window.comparison_start.time() == QtCore.QTime(22, 37, 55)
        assert table.rowCount() == 1
        assert table.item(0, 1).text() == "22:37:06"

        now[0] = "2026-11-26T19:38:00+00:00"
        window.update_istanbul_clock()
        assert window.comparison_start.time() == QtCore.QTime(22, 38)
        assert table.rowCount() == 2

        window.comparison_mode.setCurrentText("Match one second")
        assert table.rowCount() == 1
        assert table.item(0, 2).text() == "3.1×"
        now[0] = "2026-11-26T19:38:01+00:00"
        window.update_istanbul_clock()
        assert window.comparison_start.time() == QtCore.QTime(22, 38, 1)
        assert table.item(0, 2).text() == "4.2×"

        window.comparison_follow.setChecked(False)
        assert not window.comparison_start.isReadOnly()
        window.comparison_start.setTime(QtCore.QTime(22, 37, 6))
        window.update_istanbul_clock()
        assert table.item(0, 2).text() == "2.8×"

        window.comparison_follow.setChecked(True)
        assert table.item(0, 2).text() == "4.2×"
        window.comparison_mode.setCurrentText("Custom window")
        assert not window.comparison_follow.isChecked()
        assert window.comparison_end.time() == QtCore.QTime(22, 39, 1)
    finally:
        window.close()


def test_research_lab_completes_background_diagnostics(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = gui.Window()
    try:
        wait_until(app, lambda: "SQLite connected" in window.stats_header.text())
        panel = window.research_panel
        window.open_page("Research Lab")
        assert [panel.tabs.tabText(i) for i in range(panel.tabs.count())] == [
            "Formula Registry", "Formula Research", "Adaptive Time", "Benchmark", "Diagnostics", "Phase 2",
            "Event Replay", "Audit",
        ]
        registry = panel.registry_view
        all_count = registry.grid.rowCount()
        registry.family.setCurrentText("Calendar and regime")
        assert 0 < registry.grid.rowCount() < all_count
        assert "Registered form" in registry.expression.toPlainText()
        panel.tabs.setCurrentWidget(panel.diagnostic_tabs)
        panel.diagnostics_button.click()
        assert not panel.run_button.isEnabled()
        wait_until(app, lambda: panel.pending is None)
        assert panel.status.text() == "Diagnostics refreshed."
        assert panel.tabs.currentWidget() is panel.diagnostic_tabs
        assert panel.run_button.isEnabled()
        assert "database" in panel.diagnostics.toPlainText()
        if find_spec("sklearn"):
            panel.tabs.setCurrentWidget(panel.phase2)
            panel.phase2.run_button.click()
            wait_until(app, lambda: panel.pending is None)
            assert panel.phase2.result["classification"] == "Insufficient evidence"
            assert "at least 300" in panel.phase2.summary.toPlainText()
            assert panel.phase2.history.count() == 1
        panel.tabs.setCurrentWidget(panel.replay)
        panel.replay.load_button.click()
        wait_until(app, lambda: panel.pending is None)
        assert panel.replay.total == 0
        assert not panel.replay.resume_button.isEnabled()
        if all(find_spec(name) for name in ("sklearn", "scipy", "threadpoolctl")):
            formulas = panel.formulas
            panel.tabs.setCurrentWidget(formulas)
            assert formulas.verdict.text() == "No validated predictive formula."
            assert "Istanbul" in formulas.clock.text()
            formulas.start.click()
            assert formulas.pause.isEnabled()
            wait_until(app, lambda: panel.pending is None)
            assert "at least 360" in panel.status.text()
            assert not formulas.pause.isEnabled()
            assert formulas.table.rowCount() == 0
            formulas.render({"status": "completed", "dataset": {"rounds": 420}, "message": formulas.NO_FORMULA,
                             "candidates": [{"id": "fixture", "expression": "2.4 + 0.9 × hour_sin",
                                             "complexity": 5, "status": "Rejected", "reason": "Fixture",
                                             "counts": {"train": 231, "validation": 63, "holdout": 76}}]})
            assert formulas.table.item(0, 0).text() == "fixture"
            assert formulas.table.item(0, 5).data(QtCore.Qt.ItemDataRole.DisplayRole) == 5
            formulas.table.selectRow(0)
            assert "hour_sin" in formulas.detail.toPlainText()
            formulas.filter.setCurrentText("Validated")
            assert formulas.table.rowCount() == 0
    finally:
        window.close()

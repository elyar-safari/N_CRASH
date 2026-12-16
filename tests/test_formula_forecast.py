from contextlib import closing
import json
from math import inf, nextafter

import pytest

from n_crash import tab_capture
from n_crash.formula_forecast import CONSENSUS, VERSION, forecast_key
from n_crash.formula_forecast import ClockHistory
from n_crash.istanbul import istanbul
from n_crash.live_times import LiveRounds
from n_crash.research_data import Round, load_rounds, microseconds, utc_text
from n_crash.storage import TARGET, connect, initialize
from n_crash.tab_capture import TabCapture


@pytest.fixture
def feed(tmp_path, monkeypatch):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    clock = microseconds("2026-11-26T15:00:00+00:00")
    monkeypatch.setattr(tab_capture, "utc", lambda: utc_text(clock))
    notified = []
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None, rounds_changed=lambda: notified.append(clock))
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "connection": "fixture", "frame": "root",
                               "url": "wss://fixture.example"}]) == 204
        sequence = 0

        def emit(*events):
            nonlocal sequence, clock
            sequence += 1
            clock += 1_000_000
            assert capture.batch([{"kind": "message", "connection": "fixture", "seq": sequence,
                                   "direction": "incoming", "summary": list(events)}]) == 204

        def snapshot(study, *, active=True):
            now = clock + 5_000
            study.synchronize(now)
            return study.formula_forecast.snapshot(study.rows, study.order, study.revision, now, active=active,
                                                   clock=lambda: utc_text(now + 5_000))

        def event(kind, identifier, *, delta_us=0, **extra):
            return {"target": kind, "l": identifier, "ts": (clock + 1_000_000 + delta_us) // 1000, **extra}

        for identifier, multiplier in enumerate((1., 1.3, 2.1, 2.5, 2.5, 3., 5., 7.), 100):
            emit(event("OnStart", identifier))
            emit(event("OnCrash", identifier, f=multiplier))
        yield path, emit, event, snapshot, notified


def test_formula_preview_frozen_forecast_and_actual(feed):
    path, emit, event, snapshot, notified = feed
    study = LiveRounds(path)
    preview = snapshot(study, active=False)
    assert preview["current"] is None
    assert preview["preview"]["historical"] == {"value": 2.5, "n": 8, "calculation_status": "successful"}
    assert preview["preview"]["istanbul"] == {"value": 2.5, "n": 8, "calculation_status": "successful"}
    assert preview["preview"]["weighted"]["value"] == pytest.approx(3.927777777777778)
    count = len(notified)
    emit(event("OnStage", 419))
    assert len(notified) == count + 1
    assert snapshot(study, active=False)["history"] == []
    before_start = snapshot(study)["current"]
    assert before_start["round_id"] == "feed-419"
    assert before_start["formulas"] == preview["preview"]
    assert before_start["high_forecast"]["rounds"] == 8
    assert before_start["high_forecast"]["probability"] == pytest.approx(.1)  # 7.00× is outside the event.
    assert before_start["status"] == "Awaiting verified start"
    assert before_start["dataset"]["cutoff"] < before_start["created"]
    emit(event("OnStage", 419))
    assert snapshot(study)["current"] == before_start
    emit(event("OnStart", 419))
    assert snapshot(study)["current"]["status"] == "Awaiting result · pre-start"
    emit(event("OnCrash", 419, f=1.91))
    result = snapshot(study)
    assert result["current"] is None
    completed, = result["history"]
    assert completed["status"] == "Scored · pre-start"
    assert completed["actual"] == 1.91
    assert abs(completed["formulas"]["historical"]["value"] - completed["actual"]) == pytest.approx(.59)
    assert completed["lead_seconds"] > 0
    assert completed["created"] == before_start["created"]
    assert completed["formulas"] == before_start["formulas"]
    assert completed["high_forecast"] == before_start["high_forecast"]
    assert result["high_latest"]["round_id"] == "feed-419"
    assert result["high_latest"]["actual"] == 1.91 and result["high_latest"]["hit"] is False
    assert result["high_latest"]["brier"] == pytest.approx(.01)
    assert result["round_forecasts"] == {"feed-419": before_start["formulas"]}
    from n_crash.round_context import staged_rounds

    received, staged, _ = staged_rounds(path, list(result["actual_rounds"]))[0]
    assert received == microseconds(before_start["stage_received"]) < staged.start
    assert staged.identifier == "feed-419"
    assert result["preview"]["historical"]["n"] == 9
    assert snapshot(LiveRounds(path), active=False)["history"] == [completed]


def test_high_precision_crash_receipts_match_in_live_and_historical_indexes(feed):
    path, emit, event, _, _ = feed
    study = LiveRounds(path)
    origin = microseconds("2026-11-26T15:00:00+00:00")
    cutoff = origin + 400_000_000
    try:
        study.synchronize(origin + 17_000_000)
        scores = {f"feed-{i + 500}": 1. + (i % 29) / 11 for i in range(100)}
        for identifier, score in enumerate(scores.values(), 500):
            emit(event("OnStart", identifier))
            emit(event("OnCrash", identifier, f=score))
        emit(event("OnStart", 700))
        emit(event("OnCrash", 700, f=2.5))
        # Simulate the sole linked crash payload reporting a genuinely different score.
        with closing(connect(path)) as db, db:
            db.execute("""UPDATE parsed_events SET body=? WHERE target='OnCrash'
                          AND message_id IN (SELECT message_id FROM round_events WHERE round_id='feed-700')""",
                       (json.dumps({"arguments": [{"l": 700, "f": nextafter(2.5, inf)}]}),))
        offline, rejected = load_rounds(path, utc_text(cutoff))
        study.synchronize(cutoff)
        assert rejected["missing_or_invalid_observation"] == 1
        assert {row.identifier: row.multiplier for row in offline if row.identifier in scores} == scores
        assert {key: study.rows[key].multiplier for key in scores} == scores
        assert "feed-700" not in {row.identifier for row in offline} | study.rows.keys()
        assert list(study.rows.values()) == offline
    finally:
        study.formula_forecast.close()


def test_invalid_recent_forecast_is_skipped_without_promoting_an_older_round(feed):
    path, emit, event, snapshot, _ = feed
    study = LiveRounds(path)
    try:
        emit(event("OnStage", 419))
        original = snapshot(study)["current"]
        invalid_id = forecast_key("feed-420")
        with closing(connect(path)) as db, db:
            db.execute("INSERT INTO research_runs VALUES (?,?,?,?,?,?,?,?)",
                       (invalid_id, original["created"], "fixture", original["dataset"]["cutoff"],
                        VERSION, "{}", "{}", "0" * 64))
        view = snapshot(study)
        assert view["current"] is None
        assert view["history"] == [original]
        assert "Skipped 1 invalid forecast record" in view["model_status"]
        emit(event("OnStart", 419))
        emit(event("OnCrash", 419, f=1.91))
        emit(event("OnStage", 421))
        view = snapshot(study)
        assert view["current"]["round_id"] == "feed-421"
        assert view["history"][1]["actual"] == 1.91
        with closing(connect(path)) as db:
            assert db.execute("SELECT digest FROM research_runs WHERE id=?", (invalid_id,)).fetchone()[0] == "0" * 64
    finally:
        study.formula_forecast.close()


def test_late_forecast_and_known_starts_are_excluded(feed):
    path, emit, event, snapshot, _ = feed
    study = LiveRounds(path)
    # Start and stage in a single batch, plus a start whose clock is unknown.
    emit(event("OnStage", 399), event("OnStart", 399))
    assert snapshot(study)["history"] == []
    emit(event("OnStage", 400), {"target": "OnStart", "l": 400})
    assert snapshot(study)["history"] == []
    emit(event("OnStage", 999))
    assert snapshot(study)["current"]["round_id"] == "feed-999"
    emit(event("OnStart", 999, delta_us=-1_600_000), event("OnCrash", 999, f=3.))
    result = snapshot(study)
    completed, = result["history"]
    assert completed["status"] == "Late · excluded"
    assert completed["actual"] == 3.
    assert completed["lead_seconds"] < 0
    assert result["round_forecasts"] == {}
    assert snapshot(study)["current"] is None


def test_forecast_view_displays_frozen_estimate_and_matching_error(feed, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QTableWidget

    from n_crash.formula_forecast_ui import ForecastView

    path, emit, event, snapshot, _ = feed
    _app = QApplication.instance() or QApplication([])
    study = LiveRounds(path)
    view = ForecastView()
    view.use_live_formula("historical")
    emit(event("OnStage", 419))
    view.update_forecast(snapshot(study))
    assert view.caption.text() == "Round 419 · saved estimate"
    assert view.estimate.text() == "2.50×"
    assert view.history.item(0, 4).text() == "—"
    assert [view.formulas.item(0, i).text() for i in (0, 2, 3, 4)] == ["419", "2.5×", "—", "—"]
    emit(event("OnStart", 419))
    emit(event("OnCrash", 419, f=1.91))
    view.update_forecast(snapshot(study))
    assert [view.history.item(0, i).text() for i in range(2, 6)] == ["—", "—", "1.91×", "—"]
    assert [view.formulas.item(0, i).text() for i in (0, 2, 3, 4)] == ["419", "2.5×", "1.91×", "0.59×"]
    view.method.setCurrentIndex(view.method.findData("weighted"))
    assert view.live_estimate.text() == "3.93×"
    assert view.live_error.text() == "2.02×"
    assert view.compare.isEnabled()
    comparison = view.round_comparison(view.data["history"][0])
    all_formulas = comparison.findChild(QTableWidget, "roundFormulaComparison")
    assert all_formulas.rowCount() == 7
    assert [all_formulas.item(0, column).text() for column in (1, 2)] == ["2.5×", "0.59×"]
    assert all_formulas.item(3, 2).text() == "2.0178×"
    comparison.close()
    emit(event("OnStage", 420))
    view.update_forecast(snapshot(study))
    assert [view.formulas.item(0, i).text() for i in (0, 3, 4)] == ["420", "—", "—"]
    assert view.latest_result_button.isEnabled()
    assert [view.formulas.item(view.comparison_row, i).text() for i in (0, 2, 3, 4)] == [
        "419", "2.5×", "1.91×", "0.59×"]
    view.close()


def timed_rows(first, scores, name, *, available=None):
    start = microseconds(first)
    return [
        Round(f"{name}-{i}", start + i * 1_000_000, start + i * 1_000_000 + 100,
              available if available is not None else start + i * 1_000_000 + 100, score)
        for i, score in enumerate(scores)
    ]


def test_clock_forecast_widens_only_for_eligible_earlier_dates():
    now = microseconds("2026-11-26T18:33:12+03:00")
    earlier = timed_rows("2026-11-25T18:33:12+03:00", [2.] * 4, "recent")
    earlier += timed_rows("2026-11-24T18:33:47+03:00", [4.] * 4, "other")
    today = timed_rows("2026-11-26T18:33:01+03:00", [200.] * 8, "today")
    expired = timed_rows("2026-10-26T18:33:12+03:00", [500.] * 8, "expired")
    deferred = timed_rows("2026-11-23T18:33:12+03:00", [100.] * 6, "deferred", available=now + 3_000_000)
    rows = {row.identifier: row for row in earlier + today + expired + deferred}
    order = sorted((row.start, key) for key, row in rows.items())
    index = ClockHistory()

    def estimate(cutoff):
        return index.match(rows, order, 1, cutoff, istanbul(utc_text(cutoff)))

    result, context, matches = estimate(now)
    assert result == {"value": 3., "n": 8, "calculation_status": "successful"}
    assert context == {"time": "18:33:12", "radius_seconds": 60, "dates": 2}
    assert set(matches) == set(earlier)
    result, _, matches = estimate(now + 3_000_000)
    assert set(matches) == set(earlier)
    result, context, matches = estimate(now + 3_000_001)
    assert result == {"value": 100., "n": 10, "calculation_status": "successful"}
    assert context == {"time": "18:33:15", "radius_seconds": 30, "dates": 2}


def test_clock_forecast_handles_midnight_and_requires_two_dates():
    now = microseconds("2026-11-26T00:00:05+03:00")
    first = timed_rows("2026-11-25T23:59:51+03:00", [1.5] * 8, "first")
    second = timed_rows("2026-11-24T00:00:07+03:00", [5.] * 8, "second")
    index = ClockHistory()
    for revision, samples, expected in ((1, first, None), (2, first + second, 3.25)):
        rows = {row.identifier: row for row in samples}
        order = sorted((row.start, key) for key, row in rows.items())
        estimate, context, matches = index.match(rows, order, revision, now, istanbul(utc_text(now)))
        assert estimate["value"] == expected
        assert set(matches) == set(samples)
        assert context["dates"] == revision


def test_earlier_dates_follow_the_current_istanbul_minute_boundaries():
    now = microseconds("2026-11-27T09:29:00+00:00")
    old = timed_rows("2026-11-26T12:28:59+03:00", [2., 3.], "left")
    old.extend(timed_rows("2026-11-25T12:29:59+03:00", [4., 5.], "right"))
    today = timed_rows("2026-11-27T12:29:00+03:00", [10.], "today")
    rows = {row.identifier: row for row in old + today}
    order = sorted((row.start, row.identifier) for row in rows.values())
    index = ClockHistory()
    local = istanbul(utc_text(now))
    index.match(rows, order, 1, now, local)
    assert index.same_minute(local, now) == [old[1], old[2]]
    next_minute = now + 60_000_000
    assert index.same_minute(istanbul(utc_text(next_minute)), next_minute) == [old[3]]


def test_same_minute_density_uses_the_concentration_of_observed_scores():
    from n_crash.formula_forecast import same_minute_forecast

    rows = timed_rows("2026-11-25T18:00:17+03:00", [1.8, 2., 2.2, 50.], "earlier")
    estimate = same_minute_forecast(rows)
    assert estimate["value"] == 2. and estimate["n"] == 4
    assert same_minute_forecast([])["value"] is None


def test_single_earlier_minute_score_can_be_saved_before_the_round(feed):
    from n_crash.formula_forecast import MINUTE_FORMULA

    path, emit, event, _, _ = feed
    study = LiveRounds(path)
    observed, = timed_rows("2026-11-25T18:00:20+03:00", [2.17], "earlier")
    try:
        emit(event("OnStage", 419))
        with closing(connect(path)) as db:
            received = db.execute("SELECT observed FROM round_stages WHERE round_id='feed-419'").fetchone()[0]
        now = microseconds(received) + 5_000
        data = study.formula_forecast.snapshot({observed.identifier: observed}, [(observed.start, observed.identifier)],
                                               1, now, active=True, clock=lambda: utc_text(now + 5_000))
        assert data["current"]["clock_formula"]["rounds"] == 1
        assert data["current"]["formulas"][MINUTE_FORMULA]["value"] == 2.17
        assert data["current"]["formulas"]["historical"]["value"] is None
    finally:
        study.formula_forecast.close()


def test_time_forecast_freezes_and_shows_same_round_error(feed, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_forecast_ui import ForecastView
    from n_crash.formula_forecast import MINUTE_FORMULA, VERSION, forecast_key
    from n_crash.research import insert_run

    path, emit, event, snapshot, _ = feed
    _app = QApplication.instance() or QApplication([])
    study = LiveRounds(path)
    earlier = (timed_rows("2026-11-25T18:00:17+03:00", [2.5] * 4, "first") +
               timed_rows("2026-11-24T18:00:17+03:00", [3.5] * 4, "second") +
               timed_rows("2026-11-23T18:00:48+03:00", [1.5], "new"))
    for row in earlier:
        study.add(row)
    earlier_predictions = ((earlier[0], -1_000_000, 3.5, 2.4), (earlier[1], 0, 2.5, 8.),
                           (earlier[-1], -1_000_000, 1.5, 8.))
    with closing(connect(path)) as db, db:
        for row, offset, historical, rolling in earlier_predictions:
            when = row.start + offset
            size = {"cutoff": utc_text(when - 1), "sha256": "fixture"}
            insert_run(db, forecast_key(row.identifier), utc_text(when),
                       {"round_id": row.identifier, "dataset": size,
                        "formulas": {MINUTE_FORMULA: {"value": rolling}, "historical": {"value": historical},
                                     "rolling": {"value": rolling}}}, {}, VERSION)
    view = ForecastView()
    emit(event("OnStage", 419))
    pending = snapshot(study)
    view.update_forecast(pending)
    choice = pending["current"]["clock_formula"]
    assert (choice["key"], choice["minute"], choice["rounds"]) == (MINUTE_FORMULA, "18:00", 9)
    saved_value = pending["current"]["formulas"][MINUTE_FORMULA]["value"]
    assert saved_value == 2.5
    assert view.clock_estimate.text() == f"{saved_value:.2f}×"
    assert "Round 419 · 9 earlier rounds" in view.clock_detail.text()
    assert "Saved window 18:00:00–18:00:59 Istanbul" in view.clock_detail.text()
    table = view.clock_match_table
    assert table.parentWidget() == view.clock_detail.parentWidget()
    assert view.clock_match_summary.text() == "18:00:00–18:00:59 Istanbul · 9 rounds"
    assert table.rowCount() == 9
    assert [table.horizontalHeaderItem(i).text() for i in range(table.columnCount()) if not table.isColumnHidden(i)] == [
        "Date", "Time (Istanbul)", "Score"]
    view.clock_show_predictions.setChecked(True)
    assert not table.isColumnHidden(3) and not table.isColumnHidden(5)
    assert view.clock_match_summary.text().endswith("· Istanbul same-minute density mode")
    historic = {table.item(i, 2).text(): i for i in range(table.rowCount())}
    # The historical estimates have only an ID and cannot be scored against these records.
    assert [table.item(historic[earlier[0].identifier], i).text() for i in (3, 4, 5)] == ["—", "2.5×", "—"]
    assert table.item(historic[earlier[1].identifier], 3).text() == "—"
    emit(event("OnStart", 419))
    running = snapshot(study)
    view.update_forecast(running)
    assert table.rowCount() == 9
    assert "18:00:00–18:00:59 Istanbul" in view.clock_match_summary.text()
    assert running["current"]["clock_formula"] == choice
    assert view.clock_estimate.text() == f"{saved_value:.2f}×"
    emit(event("OnCrash", 419, f=1.91))
    result = snapshot(study)
    assert result["clock_context"]["time"] != pending["clock_context"]["time"]
    assert result["history"][0]["clock_context"] == pending["current"]["clock_context"]
    assert result["history"][0]["clock_formula"] == choice
    view.update_forecast(result)
    view.method.setCurrentIndex(view.method.findData("clock"))
    assert [view.live_estimate.text(), view.live_actual.text(), view.live_error.text()] == ["3.00×", "1.91×", "1.09×"]
    view.close()


def test_empty_istanbul_minute_does_not_use_out_of_window_scores(feed, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_forecast import VERSION, forecast_key
    from n_crash.formula_forecast_ui import ForecastView
    from n_crash.research import insert_run

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    path, emit, event, snapshot, _ = feed
    study = LiveRounds(path)
    observed, = timed_rows("2026-11-25T18:16:17+03:00", [2.], "wide")
    study.add(observed)
    with closing(connect(path)) as db, db:
        when = utc_text(observed.start - 1_000_000)
        insert_run(db, forecast_key(observed.identifier), when,
                   {"round_id": observed.identifier, "dataset": {"cutoff": when, "sha256": "fixture"},
                    "formulas": {"historical": {"value": 2.4}, "rolling": {"value": 2.}}}, {}, VERSION)
    view = ForecastView()
    try:
        emit(event("OnStage", 419))
        pending = snapshot(study)
        choice = pending["current"]["clock_formula"]
        assert choice["key"] is None and choice["rounds"] == 0
        view.update_forecast(pending)
        assert view.clock_estimate.text() == "—"
        assert "Saved window 18:00:00–18:00:59 Istanbul" in view.clock_detail.text()
        assert view.clock_match_table.rowCount() == 0
        assert view.clock_match_summary.text() == "18:00:00–18:00:59 Istanbul · No earlier-date rounds"
        emit(event("OnStart", 419))
        view.update_forecast(snapshot(study))
        assert view.clock_estimate.text() == "—"
        assert view.clock_match_summary.text() == "18:00:00–18:00:59 Istanbul · No earlier-date rounds"
    finally:
        view.close()
        study.formula_forecast.close()


def test_live_library_and_consensus_freeze_before_start_and_compare_after_result(feed, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QTableWidget

    from n_crash.formula_forecast_ui import AUTOMATIC, ForecastView

    path, emit, event, snapshot, _ = feed
    _app = QApplication.instance() or QApplication([])
    study = LiveRounds(path)
    formulas = {"model:Fixture": {"name": "Fixture fit", "n": 240, "value": 3.25, "raw": 3.25},
                "model:Failed": {"name": "Unavailable model", "n": 240, "value": None, "reason": "Fixture failure"}}
    source = study.formula_forecast.models
    calls = []

    def estimate(rows, order, cutoff, session, announcement):
        calls.append(announcement)
        return formulas, {"training_rounds": 240}

    monkeypatch.setattr(source, "estimate", estimate)
    monkeypatch.setattr(source, "waiting", lambda: {"model:Fixture": {"name": "Fixture fit", "n": 240, "value": None}})
    emit(event("OnStage", 419))
    first = snapshot(study)
    saved = first["current"]
    assert calls == [("feed-419", microseconds(saved["stage_received"]))]
    assert saved["formulas"]["model:Fixture"]["value"] == 3.25
    assert saved["formulas"][CONSENSUS]["contributors"] == 6
    assert saved["formulas"][CONSENSUS]["value"] == pytest.approx(
        (saved["formulas"]["geometric"]["value"] + 2.5) / 2)
    view = ForecastView()
    view.update_forecast(first)
    assert view.method.currentData() == AUTOMATIC
    assert saved["automatic_formula"]["key"] is None
    assert len(view.data["current"]["formulas"]) == 10
    assert view.estimate.text() == "—"
    formulas["model:Fixture"]["value"] = 100.
    emit(event("OnStart", 419))
    emit(event("OnCrash", 419, f=1.91))
    result = snapshot(study)
    actual = result["history"][0]
    assert actual["formulas"] == saved["formulas"] and actual["actual"] == 1.91
    performance = {row["key"]: row for row in result["performance"]["rows"]}
    assert result["performance"]["rounds"] == 1
    assert performance["model:Fixture"]["paired_mae"] == pytest.approx(1.34)
    assert performance["model:Fixture"]["rank"] is None
    view.update_forecast(result)
    view.method.setCurrentIndex(view.method.findData("model:Fixture"))
    assert view.latest_comparison.text().startswith("Round 419 · ")
    assert [widget.text() for widget in (view.live_estimate, view.live_actual, view.live_error)] == [
        "3.25×", "1.91×", "1.34×"]
    assert view.compare_scores.isEnabled()
    emit(event("OnStage", 420))
    view.update_forecast(snapshot(study))
    assert "Round 420" in view.caption.text()
    assert "Round 419" in view.latest_comparison.text()
    emit(event("OnStart", 421))
    emit(event("OnCrash", 421, f=4.2))
    unmatched = snapshot(study)
    assert unmatched["current"] is None
    view.update_forecast(unmatched)
    assert "Round 421" in view.latest_comparison.text() and view.live_actual.text() == "4.20×"
    assert view.live_estimate.text() == "—" and "No saved pre-start prediction" in view.live_note.text()
    modal = view.round_comparison(actual)
    table = modal.findChild(QTableWidget, "roundFormulaComparison")
    rows = {table.item(row, 0).text(): row for row in range(table.rowCount())}
    assert table.item(rows["Fixture fit"], 1).text() == "3.25×"
    assert table.item(rows["Fixture fit"], 2).text() == "1.34×"
    assert table.item(rows["Unavailable model"], 4).text() == "Fixture failure"
    modal.close()
    view.close()
    study.formula_forecast.close()


def test_live_high_forecasts_show_saved_point_result_and_hit_count(feed, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_forecast_ui import ForecastView

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication([])
    path, emit, event, snapshot, _ = feed
    study = LiveRounds(path)
    forecasts = {"model:High": {"name": "High forecast", "value": 9.25},
                 "model:Boundary": {"name": "Boundary forecast", "value": 7.}}
    monkeypatch.setattr(study.formula_forecast.models, "estimate",
                        lambda *_: (forecasts, {"training_rounds": 240}))
    view = ForecastView()
    table = view.formulas
    try:
        for identifier, score, record in ((419, 8.5, "1/1 hits"), (420, 7., "1/2 hits")):
            emit(event("OnStage", identifier))
            view.update_forecast(snapshot(study))
            view.high_only.setChecked(True)
            assert not table.isColumnHidden(6)
            assert [table.item(0, i).text() for i in range(5)] == [
                str(identifier), "High forecast", "9.25×", "—", "—"]
            emit(event("OnStart", identifier))
            emit(event("OnCrash", identifier, f=score))
            view.update_forecast(snapshot(study))
            assert table.rowCount() == 1
            assert table.item(0, 3).text() == f"{score:g}×"
            assert table.item(0, 6).text() == record

        forecasts["model:High"]["value"] = 7.
        emit(event("OnStage", 421))
        view.update_forecast(snapshot(study))
        assert table.item(0, 5).text() == "No forecast above 7×"
        assert table.item(1, 3).text() == "7×"
        assert view.high_frequency.text() == "1 of 10 recent results above 7× · 10.0%"
        view.high_only.setChecked(False)
        assert table.isColumnHidden(6)
        assert any(table.item(i, 1).text() == "Boundary forecast" for i in range(table.rowCount()))
    finally:
        view.close()
        study.formula_forecast.close()


def test_automatic_formula_is_saved_with_each_announced_round(feed, monkeypatch):
    from n_crash.formula_forecast import MINUTE_FORMULA, VERSION, forecast_key
    from n_crash.formula_forecast_ui import AUTOMATIC, ForecastView
    from n_crash.formula_performance_ui import FormulaPerformance
    from n_crash.research import insert_run
    from PySide6.QtWidgets import QApplication

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    path, emit, event, snapshot, _ = feed
    study = LiveRounds(path)
    observed, = timed_rows("2026-11-25T18:01:17+03:00", [2.5], "earlier")
    study.add(observed)
    with closing(connect(path)) as db, db:
        when = utc_text(observed.start - 1_000_000)
        insert_run(db, forecast_key(observed.identifier), when,
                   {"round_id": observed.identifier, "dataset": {"cutoff": when, "sha256": "fixture"},
                    "formulas": {"historical": {"value": 4.}, "model:Another": {"value": 2.5}}}, {}, VERSION)
    model = {"name": "Fixture fit", "n": 240, "value": 1.73}
    monkeypatch.setattr(study.formula_forecast.models, "estimate", lambda *_: (
        {"model:Fixture": model, "model:Another": {"name": "Another fit", "value": 8.}},
        {"training_rounds": 240}))

    view = ForecastView()
    try:
        for identifier in range(200, 220):
            emit(event("OnStage", identifier))
            saved = snapshot(study)["current"]
            assert saved["automatic_formula"]["key"] is None
            assert saved["formulas"]["model:Another"]["value"] == 8.
            emit(event("OnStart", identifier))
            emit(event("OnCrash", identifier, f=1.73))
            snapshot(study)

        emit(event("OnStage", 220))
        upcoming = snapshot(study)
        assert upcoming["comparison_totals"] == {"istanbul": 0, "auto": 0, "ties": 0}
        choice = {"key": "model:Fixture", "round_wins": 20, "shared_rounds": 20}
        assert upcoming["current"]["automatic_formula"] == choice
        assert upcoming["current"]["automatic_window"] == 25
        assert upcoming["current"]["clock_formula"]["key"] == MINUTE_FORMULA
        view.update_forecast(upcoming)
        assert view.closest_ranking.isEnabled()
        dialog = FormulaPerformance(view.use_live_formula, view)
        view.performance_dialog = dialog
        dialog.tabs.setCurrentWidget(dialog.closest)
        view.refresh_performance()
        table = dialog.closest_table
        assert [table.item(0, i).text() for i in range(5)] == ["1", "Fixture fit", "20", "20", "Auto selected"]
        assert dialog.closest_auto.text() == "Auto saved Fixture fit for round 220 · closest on 20 of 20 shared rounds · last 25 scored rounds"
        assert view.method.currentData() == AUTOMATIC
        assert view.estimate.text() == "1.73×"
        assert [view.history.item(0, i).text() for i in range(1, 6)] == ["220", "2.5×", "1.73×", "—", "—"]
        assert "Closest on 20 of 20" in view.selection_detail.text()
        assert view.use_live_formula("model:Another") and view.estimate.text() == "8.00×"
        view.method.setCurrentIndex(view.method.findData(AUTOMATIC))
        assert view.estimate.text() == "1.73×"

        model["value"] = 7.
        emit(event("OnStart", 220))
        emit(event("OnCrash", 220, f=1.91))
        completed = snapshot(study)
        view.update_forecast(completed)
        assert completed["history"][0]["automatic_formula"] == choice
        assert completed["history"][0]["automatic_window"] == 25
        assert dialog.closest_context.text().startswith("21 of 25 recent scored rounds")
        assert [view.live_estimate.text(), view.live_actual.text(), view.live_error.text()] == ["1.73×", "1.91×", "0.18×"]
        assert [view.history.item(0, i).text() for i in range(1, 6)] == [
            "220", "2.5×", "1.73×", "1.91×", "Best live (auto)"]
        auto_first = {"istanbul": 0, "auto": 1, "ties": 0}
        assert completed["comparison_totals"] == auto_first
        assert snapshot(study)["comparison_totals"] == auto_first
        emit(event("OnStage", 221))
        announced = snapshot(study)
        view.update_forecast(announced)
        assert announced["comparison_totals"] == auto_first
        assert view.history.item(0, 1).text() == "221"
        assert view.history.item(1, 1).text() == "220"
        assert view.history.item(1, 5).text() == "Best live (auto)"

        emit(event("OnStart", 221))
        emit(event("OnCrash", 221, f=2.2))
        result = snapshot(study)
        view.update_forecast(result)
        assert result["comparison_totals"] == {"istanbul": 1, "auto": 1, "ties": 0}
        assert view.history.item(0, 5).text() == "Istanbul-time"
        emit(event("OnStage", 222))
        snapshot(study)
        emit(event("OnStart", 222))
        emit(event("OnCrash", 222, f=4.75))
        result = snapshot(study)
        view.update_forecast(result)
        totals = {"istanbul": 1, "auto": 1, "ties": 1}
        assert result["comparison_totals"] == totals
        assert view.history.item(0, 5).text() == "Tie"
        assert view.comparison_totals.text() == (
            "Istanbul-time wins 1 · Best live (auto) wins 1 · Ties 1 · Rounds compared 3"
        )

        # Push the pair out of the recent forecast window and reopen the capture history.
        from n_crash.formula_performance import PERFORMANCE_LIMIT

        with closing(connect(path)) as db, db:
            for identifier in range(10_000, 10_000 + PERFORMANCE_LIMIT):
                round_id = f"feed-{identifier}"
                insert_run(db, forecast_key(round_id), when,
                           {"round_id": round_id, "dataset": {"cutoff": when, "sha256": "fixture"},
                            "formulas": {}}, {}, VERSION)
        reopened = LiveRounds(path)
        try:
            summary = snapshot(reopened, active=False)
            assert "feed-220" not in summary["round_forecasts"]
            assert summary["comparison_totals"] == totals
        finally:
            reopened.formula_forecast.close()
    finally:
        view.close()
        study.formula_forecast.close()


def test_comparison_uses_local_date_and_handles_ties_and_late_estimates(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_forecast_ui import ForecastView, clock_range

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    view = ForecastView()
    try:
        view.set_istanbul_clock("2026-11-26T21:00:05+00:00")
        assert view.clock_now.text() == "Istanbul now · 2026-11-27 00:00:05 (UTC+03:00)"
        assert clock_range("00:00:05", 30) == "23:59:35–00:00:35 Istanbul (across midnight)"
        run = {"round_id": "feed-419", "created": "2026-11-26T21:00:05+00:00",
               "clock_formula": {"key": "one"}, "automatic_formula": {"key": "two"},
               "formulas": {"one": {"value": 2.}, "two": {"value": 4.}},
               "actual": 3., "status": "Scored · pre-start"}
        view.render_round_history([run, dict(run, round_id="feed-418", status="Late · excluded")])
        assert view.history.item(0, 0).text() == "27 Nov 00:00:05"
        assert "2026-11-27" in view.history.item(0, 0).toolTip()
        assert view.history.item(0, 5).text() == "Tie"
        assert view.history.item(1, 5).text() == "—"
    finally:
        view.close()
        app.processEvents()

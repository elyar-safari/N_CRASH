import pytest

from n_crash.formula_performance import (choose_automatic_formula, choose_live_formula, compare_recent_forecasts,
                                         live_formula_ranking)

NAMES = {"historical": "Historical median", "rolling": "Rolling median",
         "weighted": "Weighted average", "sparse": "Sparse candidate"}


def comparison_history():
    result = []
    for index in range(30):
        formulas = {"historical": {"value": 2.}}
        if index < 26:
            formulas["rolling"] = {"value": 2.4}
        if index >= 4:
            formulas["weighted"] = {"value": 3.}
        if index < 8:
            formulas["sparse"] = {"value": 2.5}
        result.append({"round_id": f"feed-{index}", "actual": 2.5, "status": "Scored · pre-start",
                       "formulas": formulas})
    result.append({"round_id": "late", "actual": 90., "status": "Late · excluded",
                   "formulas": {"historical": {"value": 90.}, "sparse": {"value": 1.}}})
    return result


def test_rank_uses_same_rounds_and_requires_coverage():
    result = compare_recent_forecasts(comparison_history(), NAMES)
    rows = {item["key"]: item for item in result["rows"]}
    assert result["rounds"] == 30 and result["common_rounds"] == 22
    assert rows["rolling"]["rank"] == 1
    assert rows["rolling"]["common_mae"] == pytest.approx(.1)
    assert rows["rolling"]["paired_gain"] == pytest.approx(.4)
    assert rows["historical"]["rank"] == rows["weighted"]["rank"] == 2
    assert rows["sparse"]["n"] == 8 and rows["sparse"]["rank"] is None
    assert result["pairs"]["rolling"][0] == ("feed-0", 2.4, 2.5, None)
    assert all(point.round_id != "late" for point in result["pairs"]["historical"])


def test_before_twenty_only_paired_metrics_are_shown():
    result = compare_recent_forecasts(comparison_history()[:19], NAMES)
    assert result["rounds"] == 19 and result["common_rounds"] == 0
    assert all(item["rank"] is None for item in result["rows"])
    assert next(item for item in result["rows"] if item["key"] == "rolling")["paired_mae"] == pytest.approx(.1)


def test_automatic_pick_counts_closest_rounds_and_requires_an_available_formula():
    history = [
        {"round_id": str(i), "status": "Scored · pre-start", "actual": 2.,
         "formulas": {"historical": {"value": 3.}, "a": {"value": 2. if i < 19 else 50.},
                      "b": {"value": 2.1}, "sparse": {"value": 2. if i == 19 else None}}}
        for i in range(20)
    ]
    scores = compare_recent_forecasts(history, {})
    forecasts = history[0]["formulas"]
    assert scores["rows"][0]["key"] == "b"  # Lowest average error.
    assert choose_automatic_formula(scores, forecasts) == {"key": "a", "round_wins": 19, "shared_rounds": 20}
    forecasts = {**forecasts, "a": {"value": None, "ready": True}}
    assert choose_automatic_formula(scores, forecasts)["key"] == "b"
    assert choose_automatic_formula(scores, forecasts, preview=True)["key"] == "a"


def test_live_auto_reranks_if_archived_leader_has_no_upcoming_estimate():
    history = [{"round_id": str(i), "status": "Scored · pre-start", "actual": 2.,
                "formulas": {"historical": {"value": 2.5}, "rolling": {"value": 2.1},
                             "offline": {"value": 2.}}} for i in range(20)]
    forecasts = {"historical": {"value": 2.6}, "rolling": {"value": 2.2}, "offline": {"value": None}}
    assert choose_automatic_formula(compare_recent_forecasts(history, {}), forecasts)["key"] is None
    assert choose_live_formula(history, forecasts) == {"key": "rolling", "round_wins": 20, "shared_rounds": 20}


def test_live_auto_prefers_a_comparable_recent_winner_over_the_older_lead():
    history = [
        {"round_id": str(i), "status": "Scored · pre-start", "actual": 2.,
         "formulas": {"historical": {"value": 3.}, "hmm": {"value": 2.1 if i < 20 else 2.},
                      "rolling": {"value": 2. if i < 20 else 2.1}}}
        for i in range(50)
    ]
    forecasts = history[0]["formulas"]
    assert choose_automatic_formula(compare_recent_forecasts(history, {}), forecasts)["key"] == "hmm"
    ranking, choice, window = live_formula_ranking(history, forecasts)
    assert window == 25
    assert choice == {"key": "rolling", "round_wins": 20, "shared_rounds": 25}
    assert ranking["wins"] == {"historical": 0, "rolling": 20, "hmm": 5}


def test_live_ranking_keeps_25_round_window_when_auto_needs_more_history():
    history = [
        {"round_id": str(i), "status": "Scored · pre-start", "actual": 2.,
         "formulas": {"historical": {"value": 3.}, "rolling": {"value": None if i < 7 else 2.}}}
        for i in range(50)
    ]
    forecasts = {"historical": {"value": 3.}, "rolling": {"value": 2.}}
    ranking, choice, window = live_formula_ranking(history, forecasts)
    assert ranking == {"rounds": 25, "shared_rounds": 0, "wins": {}, "eligible": set(forecasts)}
    assert choice == {"key": "rolling", "round_wins": 43, "shared_rounds": 43}
    assert window == 50


def test_performance_chart_can_select_a_formula_for_the_live_headline(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCharts, QtCore
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_forecast_ui import ForecastView
    from n_crash.formula_performance_ui import FormulaPerformance

    _app = QApplication.instance() or QApplication([])
    view = ForecastView()
    score = compare_recent_forecasts(comparison_history(), NAMES)
    snapshot = {"preview": {"historical": {"value": 2., "n": 30}, "rolling": {"value": 2.4, "n": 30}},
                "current": None, "clock_context": None, "hour": 20, "history": [], "active": True,
                "performance": score, "automatic_formula": {"key": "rolling", "round_wins": 22, "shared_rounds": 22}}
    view.update_forecast(snapshot)
    assert view.performance.isEnabled()
    assert view.caption.text() == "Waiting for the next round"
    assert view.estimate.text() == "—"
    dialog = FormulaPerformance(view.use_live_formula, view)
    small = compare_recent_forecasts(comparison_history(), NAMES, limit=25)
    dialog.update_results(score, set(snapshot["preview"]), windows={25: small, 50: score})
    dialog.window_size.setCurrentIndex(dialog.window_size.findData(25))
    assert dialog.results["rounds"] == 25
    dialog.window_size.setCurrentIndex(dialog.window_size.findData(50))
    assert dialog.selected_key() == "rolling"
    assert dialog.use_formula.isEnabled()
    dialog.tabs.setCurrentIndex(1)
    chart = dialog.chart.chart()
    assert chart.series() and "22 rounds" in chart.title()
    assert chart.series()[0].barSets()[0].count() == 3
    dialog.tabs.setCurrentWidget(dialog.comparison)
    comparison = dialog.comparison_chart.chart()
    assert [series.name() for series in comparison.series()] == ["Actual", "Predicted"]
    assert [series.count() for series in comparison.series()] == [30, 26]
    assert comparison.series()[0].at(0).y() == 2.5
    assert comparison.series()[1].at(0).y() == 2.4
    assert dialog.comparison_latest.text() == "Round 0 · Predicted 2.4× · Actual 2.5× · Error 0.1×"
    assert isinstance(comparison.axes(QtCore.Qt.Orientation.Vertical)[0], QtCharts.QLogValueAxis)
    dialog.chart_scale.setCurrentIndex(dialog.chart_scale.findData("linear"))
    assert isinstance(dialog.comparison_chart.chart().axes(QtCore.Qt.Orientation.Vertical)[0], QtCharts.QValueAxis)
    dialog.chart_formula.setCurrentIndex(dialog.chart_formula.findData("weighted"))
    assert dialog.comparison_chart.chart().series()[1].at(0).y() == 3.
    assert dialog.comparison_latest.text() == "Round 0 · Predicted — · Actual 2.5× · Error —"
    dialog.chart_formula.setCurrentIndex(dialog.chart_formula.findData("rolling"))
    dialog.use_formula.click()
    assert view.method.currentData() == "rolling"
    assert not view.auto_select and view.estimate.text() == "2.40×"
    dialog.close()
    view.close()


def test_actual_predicted_chart_supports_one_match_before_ranking(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_performance_ui import FormulaPerformance

    _app = QApplication.instance() or QApplication([])
    history = [{"round_id": "feed-419", "status": "Scored · pre-start", "actual": 1.91,
                "formulas": {"historical": {"value": 2.2}, "rolling": {"value": 2.5}}}]
    score = compare_recent_forecasts(history, NAMES)
    dialog = FormulaPerformance(lambda key: True, preferred="rolling")
    dialog.update_results(score, {"historical", "rolling"})
    dialog.tabs.setCurrentWidget(dialog.comparison)
    assert dialog.selected_key() == "rolling"
    assert dialog.comparison_latest.text() == "Round 419 · Predicted 2.5× · Actual 1.91× · Error 0.59×"
    assert all(series.pointsVisible() for series in dialog.comparison_chart.chart().series())
    dialog.close()


def test_actual_timeline_updates_and_leaves_missing_formula_points_unconnected(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_performance_ui import FormulaPerformance
    from n_crash.research_data import Round

    _app = QApplication.instance() or QApplication([])
    scored = [{"round_id": f"feed-{i}", "status": "Scored · pre-start", "actual": float(i+1),
               "occurrence_id": f"occurrence-{i}", "session_id": 0, "verified_start_us": i,
               "formulas": {"historical": {"value": 2.}, "rolling": {"value": 2.5}}} for i in (3, 1)]
    score = compare_recent_forecasts(scored, NAMES)
    recent = tuple(Round(f"feed-{i}", i, i, i, float(i+1)) for i in (1, 2, 3))
    dialog = FormulaPerformance(lambda key: True, preferred="rolling")
    allowed = {"historical", "rolling", "sparse"}
    dialog.update_results(score, allowed, actual_rounds=recent)
    dialog.tabs.setCurrentWidget(dialog.comparison)
    series = dialog.comparison_chart.chart().series()
    assert [line.count() for line in series] == [3, 1, 1]
    assert series[1].at(0).x() == 1 and series[2].at(0).x() == 3
    dialog.update_results(score, allowed, actual_rounds=(*recent, Round("feed-4", 4, 4, 4, 1.91)))
    assert dialog.chart_formula.currentData() == "rolling"
    assert dialog.comparison_chart.chart().series()[0].count() == 4
    assert dialog.comparison_latest.text() == "Round 4 · Predicted — · Actual 1.91× · Error —"
    dialog.chart_formula.setCurrentIndex(dialog.chart_formula.findData("sparse"))
    assert [line.name() for line in dialog.comparison_chart.chart().series()] == ["Actual"]
    dialog.close()

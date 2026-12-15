from dataclasses import replace

import numpy as np

from n_crash.formula_catalog import QUICK_KEYS, replay_comparison, replay_quick_formulas
from n_crash.formula_lab import Configuration, Control, experiment, synthetic_rounds


def test_desktop_replay_excludes_unreceived_history_and_the_target():
    rounds = synthetic_rounds("iid", 42, 50)
    target = 39
    rounds[target - 1] = replace(rounds[target - 1], available=rounds[target].start, multiplier=1000.)
    baseline = replay_quick_formulas(rounds, lambda: None)
    changed = list(rounds)
    changed[target - 1] = replace(changed[target - 1], multiplier=2000.)
    changed[target] = replace(changed[target], multiplier=3000.)
    contaminated = replay_quick_formulas(changed, lambda: None)
    assert np.array_equal(baseline[target], contaminated[target], equal_nan=True)
    assert np.array_equal(baseline[:target], replay_quick_formulas(rounds[:target], lambda: None), equal_nan=True)
    weighted = QUICK_KEYS.index("weighted")
    assert baseline[target + 1, weighted] != contaminated[target + 1, weighted]


def test_catalog_assigns_separate_live_keys_and_scores_both_geometric_means(monkeypatch):
    from n_crash import formula_lab

    methods = ("Geometric mean",)
    monkeypatch.setattr(formula_lab, "LIBRARY", tuple(row for row in formula_lab.LIBRARY if row.name in methods))
    monkeypatch.setattr(formula_lab, "TIME_LIBRARY", ())
    config = Configuration(adaptive=True, catalog=True, engine="Native", methods=methods, candidates=30, finalists=1)
    result = experiment(synthetic_rounds("iid", 42, 420), config, Control(30))
    rows = {row["live_key"]: row for row in result["candidates"]}
    live, learned = rows["geometric"], rows["model:Geometric mean"]
    assert live["id"] != learned["id"]
    assert len(live["holdout"]["raw_outputs"]) == len(learned["holdout"]["raw_outputs"]) == len(result["holdout_round_ids"])
    assert set(QUICK_KEYS) <= rows.keys()


def test_catalog_retains_missing_outputs_and_scores_only_matching_outcomes(monkeypatch):
    from n_crash import formula_catalog, formula_lab

    def intermittent(rounds, check):
        scores = replay_quick_formulas(rounds, check)
        scores[::3, QUICK_KEYS.index("historical")] = np.nan
        return scores

    monkeypatch.setattr(formula_catalog, "replay_quick_formulas", intermittent)
    monkeypatch.setattr(formula_lab, "LIBRARY", ())
    monkeypatch.setattr(formula_lab, "TIME_LIBRARY", ())
    config = Configuration(adaptive=True, catalog=True, engine="Native", methods=(), candidates=30, finalists=1)
    result = experiment(synthetic_rounds("iid", 42, 540), config, Control(30))
    row = next(row for row in result["candidates"] if row["live_key"] == "historical")
    holdout = row["holdout"]
    gaps = sum(point is None for point in holdout["raw_outputs"])
    assert gaps > 0
    assert holdout["metrics"]["rounds"] == row["counts"]["holdout"] - gaps
    assert holdout["baseline"]["rounds"] == holdout["metrics"]["rounds"]
    assert [value is None for value in holdout["raw_outputs"]] == [
        probability is None for probability in holdout["threshold_probabilities"]]


def test_replay_ranks_all_formulas_on_the_selected_round(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_shortlist_ui import TopFormulas

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    candidates = [{"live_key": str(i), "method": f"Formula {i}", "expression": "test expression",
                   "validation": {"metrics": {"mae": i}}, "holdout": {"raw_outputs": [i + 1, i + 1]}}
                  for i in range(10)]
    run = {"status": "completed", "id": "run", "candidates": candidates,
           "holdout_observations": [
               {"round_id": f"feed-{i}", "started": "2026-11-26T15:00:00+00:00", "actual": actual}
               for i, actual in enumerate((1.91, 10.))]}
    widget = TopFormulas(None)
    widget.update_forecast({"formula_replay": replay_comparison(run)})
    widget.mode.setCurrentIndex(1)
    assert widget.table.isColumnHidden(5)
    assert widget.table.rowCount() == 8
    assert widget.table.item(0, 1).text() == "Formula 9"
    assert widget.table.item(0, 3).text() == "10×"
    assert widget.table.item(0, 4).text() == "0×"
    widget.show_all.setChecked(True)
    assert widget.table.rowCount() == 10
    widget.rounds.setCurrentIndex(1)
    assert widget.table.item(0, 1).text() == "Formula 1"
    assert widget.table.item(0, 3).text() == "1.91×"
    assert widget.table.item(0, 4).text() == "0.09×"
    widget.close()
    app.processEvents()


def test_live_round_ranking_follows_latest_and_keeps_a_selected_round(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from n_crash.formula_shortlist_ui import TopFormulas
    from n_crash.research_data import Round

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    widget = TopFormulas(None)
    first = Round("feed-20", 0, 0, 0, 1.91)
    second = Round("feed-21", 1000, 1000, 1000, 4.)
    third = Round("feed-22", 2000, 2000, 2000, 2.)
    forecasts = {
        first.identifier: {"a": {"value": 2.5, "name": "Formula A"}, "b": {"value": 1.95, "name": "Formula B"}},
        second.identifier: {"a": {"value": 4.1, "name": "Formula A"}, "b": {"value": 2., "name": "Formula B"},
                            "c": {"value": 3.9, "name": "Formula C"}},
    }
    widget.update_forecast({"actual_rounds": (first,), "round_forecasts": forecasts})
    assert widget.table.item(0, 1).text() == "Formula B"
    assert widget.table.item(1, 4).text() == "0.59×"
    widget.update_forecast({"actual_rounds": (first, second), "round_forecasts": forecasts,
                            "current": {"round_id": "feed-22", "formulas": {"a": {"value": 2.5}}}})
    assert [widget.table.item(i, 0).text() for i in range(3)] == ["1", "1", "3"]
    assert widget.table.item(0, 1).text() == "Formula A"
    assert [widget.table.item(0, col).text() for col in (2, 3, 5)] == ["4.1×", "4×", "2.5×"]
    widget.live_rounds.setCurrentIndex(widget.live_rounds.findData(first.identifier))
    widget.update_forecast({"actual_rounds": (first, second, third), "round_forecasts": forecasts})
    assert widget.table.item(0, 1).text() == "Formula B"
    assert widget.table.item(0, 3).text() == "1.91×"
    widget.live_rounds.setCurrentIndex(0)
    assert widget.table.rowCount() == 0
    assert "No saved pre-start predictions" in widget.context.text()
    widget.close()
    app.processEvents()


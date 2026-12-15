from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from n_crash.database_intelligence import inventory
from n_crash.point_tolerance import LEGACY_VERSION, VERSION, save_tolerance_review, tolerance_review
from n_crash.research import CATALOG_VERSION, insert_run, read_run
from n_crash.storage import connect, initialize, utc


def replay():
    return {"status": "completed", "dataset": {"cutoff": utc(), "sha256": "fixture"},
            "baseline": {"holdout": {"point": 2.}},
            "holdout_observations": [{"round_id": "a", "actual": 1.5}, {"round_id": "b", "actual": 5.},
                                     {"round_id": "c", "actual": 10.}],
            "candidates": [{"id": "a", "holdout": {"raw_outputs": [1.55, 4.81, None]}},
                           {"id": "b", "holdout": {"raw_outputs": [1.5, 5.5, 12.]}}]}


def test_tolerance_strictly_matches_rounds_and_keeps_original_values():
    result = replay()
    review = tolerance_review(result)
    first, second = review["formulas"]
    assert review["shared_rounds"] == 2
    assert first["absolute_pct"]["0.05"] == 50.
    assert first["within_selected_pct"] == 100.
    assert second["exact"] == 1
    assert second["underestimate_pct"] == 0.
    assert first["mae_gain"] == pytest.approx(1.63)
    assert second["ranges"]["5–7"]["max_abs_error"] == .5
    assert result["candidates"][0]["holdout"]["raw_outputs"] == [1.55, 4.81, None]
    assert tolerance_review(result, unit="relative", limit=5)["formulas"][1]["within_selected_pct"] == 50.


def test_frozen_scores_are_used_and_unscored_formulas_do_not_remove_the_cohort():
    result = replay()
    result["holdout_round_ids"] = ["a", "b", "c"]
    result["candidates"][1]["holdout"]["point_estimates"] = [1.5000000000001, 5.5, 12.]
    result["candidates"].append({"id": "unavailable", "holdout": {"raw_outputs": [None] * 3}})
    review = tolerance_review(result, limit=0)
    _, second, unavailable = review["formulas"]
    assert review["shared_rounds"] == 2 and second["exact"] == second["within_selected_pct"] == 0
    assert second["near_exact"] == 1
    assert second["relative_pct"]["10.0"] == 100.
    assert second["relative_mae_gain_pct"] == pytest.approx(100 * (1.75 - .25) / 1.75)
    assert unavailable["rounds"] == 0 and "No scored" in unavailable["unavailable_reason"]
    assert result["candidates"][1]["holdout"]["raw_outputs"][0] == 1.5
    result["holdout_round_ids"].reverse()
    with pytest.raises(ValueError, match="saved holdout order"):
        tolerance_review(result)


def test_date_replication_requires_forward_holdout_and_passes_only_consistent_gains():
    pytest.importorskip("sklearn")
    result = replay()
    origin = datetime(2026, 11, 25, 8, tzinfo=timezone.utc)
    result["partitions"] = {key: {"last": (origin - timedelta(days=1)).isoformat()}
                            for key in ("train", "validation", "calibration")}
    observations = []
    for date in range(2):
        for i in range(200):
            observations.append({"round_id": f"{date}-{i}", "actual": 1.5,
                                 "started": (origin + timedelta(days=date, minutes=i)).isoformat()})
    result["holdout_observations"] = observations
    result["candidates"] = [
        {"id": "consistent", "holdout": {"point_estimates": [1.5] * 400}},
        {"id": "one_date", "holdout": {"point_estimates": [1.5] * 200 + [2.5] * 200}},
    ]
    review = tolerance_review(result, infer_periods=True)
    assert review["period_validation"]["eligible_dates"] == ["2026-11-25", "2026-11-26"]
    assert review["period_validation"]["tests"] == 4
    accepted, rejected = review["formulas"]
    assert accepted["repeated_mae_gain"]
    assert not rejected["repeated_mae_gain"]
    assert rejected["dates"]["2026-11-26"]["tolerance_gain_pp"] == 0.
    result["partitions"]["calibration"]["last"] = origin.isoformat()
    failed = tolerance_review(result, infer_periods=True)
    assert failed["period_validation"]["status"] == "Unavailable"
    assert "repeated_mae_gain" not in failed["formulas"][0]


def test_tolerance_review_is_an_idempotent_append_only_record(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    original = replay()
    with closing(connect(path)) as db, db:
        insert_run(db, "original", utc(), original, {}, CATALOG_VERSION)
        insert_run(db, "legacy", utc(), dict(tolerance_review(original), dataset=original["dataset"]), {}, LEGACY_VERSION)
    saved = save_tolerance_review(path, "original", "absolute", .2)
    assert save_tolerance_review(path, "original", "absolute", .2) == saved
    assert saved["source_run"] == "original" and saved["shared_rounds"] == 2
    assert read_run(path, "original")["candidates"] == original["candidates"]
    assert {row["model_version"] for row in inventory(path)["runs"]} == {LEGACY_VERSION, VERSION, CATALOG_VERSION}


def test_replay_tolerance_band_paints_and_updates(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from n_crash.formula_comparison_ui import RoundComparison

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    result = replay()
    for row in result["holdout_observations"]:
        row["started"] = utc()
    for row in result["candidates"]:
        row["expression"] = "Fixture"
    view = RoundComparison(result)
    view.tabs.setCurrentIndex(1)
    view.chart_kind.setCurrentText("Actual and predicted with tolerance")
    view.show()
    try:
        app.processEvents()
        assert [series.name() for series in view.chart.chart().series()][:2] == [
            "Lower tolerance", "Upper tolerance"]
        view.tolerance.unit.setCurrentIndex(1)
        view.tolerance.limit.setValue(15.)
        app.processEvents()
        assert "2 shared holdout rounds" in view.tolerance_summary.text()
        assert view.chart.chart().series()[1].at(0).y() == pytest.approx(1.725)
        assert view.breakdown.levels.rowCount() == 11
        assert view.breakdown.groups.rowCount() == 6
        view.tolerance.presets.setCurrentIndex(view.tolerance.presets.findData(2.))
        assert view.tolerance.limit.value() == 2.
        view.shared_only.setChecked(True)
        assert view.table.rowCount() == 2
        view.chart_kind.setCurrentText("Formula MAE comparison")
        bars = view.chart.chart().series()[0].barSets()[0]
        assert bars.count() == 2 and bars.at(0) == pytest.approx(.12)
    finally:
        view.close()

from dataclasses import replace
from importlib.util import find_spec

import pytest

if not all(find_spec(name) for name in ("numpy", "scipy", "sklearn", "threadpoolctl")):
    pytest.skip("Temporal research dependencies are optional.", allow_module_level=True)

import numpy as np

from n_crash.adaptive_time import TIME_COLUMNS, temporal_matrix
from n_crash.formula_lab import Configuration, Control, experiment, synthetic_rounds
from n_crash.live_times import LiveRounds
from n_crash.research import ADAPTIVE_VERSION, save_run
from n_crash.research_data import Round, microseconds
from n_crash.storage import initialize, utc
from n_crash.temporal_diagnostics import calendar_report, regime_report


def test_temporal_matrix_uses_earlier_istanbul_dates_with_strict_receipts():
    def pair(identifier, text, multiplier, receipt=None):
        started = microseconds(text)
        available = microseconds(receipt) if receipt else started + 1_000_000
        return Round(identifier, started, started + 200_000, available, multiplier, 1)

    rows = [
        pair("past", "2026-11-23T06:00:12+03:00", 5.),
        pair("late", "2026-11-24T05:59:58+03:00", 9., receipt="2026-11-25T06:00:11+03:00"),
        pair("same_date", "2026-11-25T05:59:55+03:00", 700.),
        pair("cutoff", "2026-11-25T06:00:11+03:00", 2.),
        pair("after", "2026-11-25T06:00:15+03:00", 1.),
    ]
    matrix, _, provenance = temporal_matrix(rows, 2., lambda: None, window_minutes=15, recent_days=2)
    assert matrix[3, TIME_COLUMNS.index("same_clock_recent_log")] == pytest.approx(np.log(5.))
    assert matrix[3, TIME_COLUMNS.index("same_clock_recent_count")] == 1
    assert matrix[4, TIME_COLUMNS.index("same_clock_recent_count")] == 2
    assert matrix[3, TIME_COLUMNS.index("local_second")] == 11
    assert all(time is None or time < row.start for time, row in zip(provenance, rows))
    view = calendar_report(rows, 15)
    assert view["days"][0]["median"] == 5. and view["days"][2]["n"] == 3


def adaptive_config():
    return Configuration(adaptive=True, engine="Native", candidates=58, finalists=3, workers=1, seconds=60,
                         methods=("Harmonic regression", "Calendar and recent date interaction",
                                  "Rolling state-space level", "Time-varying calendar coefficients"))


def test_adaptive_formula_can_recover_planted_time_pattern_and_excludes_future_labels():
    config = adaptive_config()
    rows = synthetic_rounds("known", 42, 720)
    original = experiment(rows, config, Control(config.seconds), screen_null=False)
    start = int(.82 * len(rows))
    poisoned = rows[:start] + [replace(row, multiplier=99.) for row in rows[start:]]
    attacked = experiment(poisoned, config, Control(config.seconds), screen_null=False)
    assert original["checkpoint"]["freeze_sha256"] == attacked["checkpoint"]["freeze_sha256"]
    assert original["checkpoint"]["frozen_candidates"] == attacked["checkpoint"]["frozen_candidates"]
    assert original["holdout_observations"][0]["actual"] != attacked["holdout_observations"][0]["actual"]
    harmonic = next(row for row in original["candidates"] if row["method"] == "Harmonic regression")
    assert harmonic["status"] == "Validated" and harmonic["holdout"]["by_date"]
    assert harmonic["uncertainty_radius_90"] > 0
    assert original["replay_generated_at"]


def test_adaptive_iid_control_has_no_validated_relationship():
    config = adaptive_config()
    result = experiment(synthetic_rounds("iid", 37), config, Control(config.seconds), screen_null=False)
    assert not result["validated"]


def test_regime_analysis_recovers_an_injected_level_change():
    rows = synthetic_rounds("known", 42, 900)
    generator = np.random.default_rng(42)
    timed = [replace(row, multiplier=float(np.exp(.25 + (1.4 if index >= 450 else 0.)
                                                    + generator.normal(0., .04))))
             for index, row in enumerate(rows)]
    evidence = regime_report(timed, 300, lambda: None)
    detectors = evidence["detectors"]
    assert any(450 <= i < 490 for i in detectors["CUSUM"]["indices"])
    assert evidence["rolling"][-1]["median"] > evidence["rolling"][0]["median"]
    if "indices" in detectors["PELT"]:
        assert any(abs(i-450) < 16 for i in detectors["PELT"]["indices"])
    if "indices" in detectors["ADWIN"]:
        assert any(450 <= i < 750 for i in detectors["ADWIN"]["indices"])


def test_live_observer_picks_up_saved_adaptive_review(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    observer = LiveRounds(path)
    now = microseconds(utc())
    assert observer.snapshot(now, None, "Hour of day", include_forecasts=True)["adaptive_review"] is None
    result = save_run(path, {"dataset": {"sha256": "fixture", "cutoff": utc()},
                             "message": "No validated predictive formula."}, {}, ADAPTIVE_VERSION)
    snapshot = observer.snapshot(microseconds(utc()), None, "Hour of day", include_forecasts=True)
    assert snapshot["adaptive_review"] == {"message": result["message"], "created": result["created"]}

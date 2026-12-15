from dataclasses import replace
from importlib.util import find_spec
from threading import Event

import pytest

if not all(find_spec(name) for name in ("numpy", "scipy", "sklearn", "threadpoolctl")):
    pytest.skip("Live library dependencies are optional.", allow_module_level=True)

import numpy as np

from n_crash.adaptive_time import TIME_LIBRARY, next_temporal_features, temporal_matrix
from n_crash.formula_lab import synthetic_rounds
from n_crash.formula_library import LIBRARY, rolling_point
from n_crash.live_formula_models import train_models
from n_crash.research import ADAPTIVE_VERSION, FORMULA_VERSION, save_run
from n_crash.research_data import microseconds
from n_crash.round_context import METHODS as CONTEXT_METHODS, announcement_features, fit_context_method
from n_crash.storage import initialize, utc
from threadpoolctl import threadpool_limits


def test_added_robust_formulas_control_an_extreme_multiplier():
    values = np.log([2.] * 31 + [200.])
    for kind in ("trimmed", "winsorized", "blocks", "decay-median"):
        assert rolling_point(kind, values) == pytest.approx(2.)
    assert 2. < rolling_point("decay-geometric", values) < 10.
    assert np.isfinite(rolling_point("damped-trend", values[-16:]))


def test_next_row_uses_same_causal_features_as_replay():
    rounds = synthetic_rounds("iid", 42, 300)
    cutoff = rounds[-1].start
    rounds[-3] = replace(rounds[-3], available=cutoff)
    rounds[-4] = replace(rounds[-4], session=2)
    rounds[-7] = replace(rounds[-7], available=cutoff - 1)
    settings = {"window_minutes": 15, "recent_days": 3}
    expected, past, _ = temporal_matrix(rounds, 2., lambda: None, **settings)
    row, history = next_temporal_features(rounds[:-1], cutoff, rounds[-1].session, 2., **settings)
    assert np.array_equal(row, expected[-1:], equal_nan=True)
    assert np.array_equal(history, past[-1:], equal_nan=True)


def test_every_library_method_and_both_saved_symbolic_catalogs_are_prepared(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    dataset = {"cutoff": "2025-01-01T00:00:00+00:00", "sha256": "fixture"}
    sources = [save_run(path, {"status": "completed", "dataset": dataset,
                               "checkpoint": {"trees": [("var", variable)]}}, {"options": {}}, version)
               for version, variable in ((ADAPTIVE_VERSION, "weekly_sin"), (FORMULA_VERSION, "hour_sin"))]
    history = tuple(synthetic_rounds("iid", 42, 480))
    cutoff = microseconds(utc()) + 1_000_000
    bank = train_models(path, history, cutoff, Event())
    estimates, context = bank.estimate(history, cutoff + 1000, history[-1].session)
    assert len(estimates) == len(LIBRARY) + len(TIME_LIBRARY) + len(CONTEXT_METHODS) + 2
    assert context["settings"]["research_runs"] == [row["id"] for row in sources]
    assert estimates["model:Harmonic regression"]["value"] >= 1
    assert estimates["model:Arithmetic mean"]["n"] == 8
    assert all(row["value"] is not None or row["reason"] for row in estimates.values())
    no_history, _ = bank.estimate(history, cutoff + 1000, 888)
    assert no_history["model:Arithmetic mean"]["value"] is None
    assert "verified earlier results" in no_history["model:ARIMA"]["reason"]
    with pytest.raises(ValueError, match="strictly before"):
        train_models(path, history, history[-1].available, Event())


def test_round_context_uses_istanbul_announcement_day_and_learns_an_id_signal():
    before_midnight = microseconds("2026-11-26T20:59:59+00:00")
    before = announcement_features("feed-125", before_midnight)
    after = announcement_features("feed-125", before_midnight + 1_000_000)
    assert before[0] + 1 == after[0]
    assert before[1] == 26 and after[1] == 27
    assert before[-4:] == (125, 5, 29, 25) == after[-4:]
    assert announcement_features("unknown", before_midnight) is None

    start = before_midnight + 1_000_000
    x, y = [], []
    for i in range(1200):
        hour = (i // 10) % 24
        identifier = 100_000 + i
        x.append(announcement_features(f"feed-{identifier}", start + hour * 3_600_000_000))
        y.append((1.7 if identifier % 10 < 5 else 4.) + (1.5 if 8 <= hour < 20 else 0.))
    target = np.asarray([
        announcement_features("feed-200001", start + 10 * 3_600_000_000),
        announcement_features("feed-200009", start + 10 * 3_600_000_000),
        announcement_features("feed-200009", start + 1 * 3_600_000_000),
    ])
    combined_ai = CONTEXT_METHODS[1]
    with threadpool_limits(limits=1):
        fitted = fit_context_method(combined_ai, np.asarray(x), np.asarray(y))
        predictions, _ = fitted.predict(target, None)
    assert predictions[1] - predictions[0] > 1.
    assert predictions[1] - predictions[2] > .5

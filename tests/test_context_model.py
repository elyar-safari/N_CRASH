from datetime import datetime, timedelta

import pytest

from n_crash.context_model import (
    CLOCK_ZONE, COMBINED_MODEL, FEATURES, apply_context_forecast, combine_estimates, context_report,
)


def test_time_model_requires_repeated_validation_dates_before_adjusting_forecast():
    first = datetime(2026, 1, 1, tzinfo=CLOCK_ZONE)
    rounds = []
    for day in range(14):
        for hour, value in ((4, 1.25), (20, 6.25)):
            for index in range(70):
                start = first + timedelta(days=day, hours=hour, seconds=10 * index)
                end = start + timedelta(seconds=3)
                rounds.append((start.isoformat(), end.isoformat(), value))

    forecast = dict(
        estimated_multiplier=3.75, multiplier_method="Historical median",
        over_five_baseline=0.5, over_five_probability=0.5, context_probability_model=None,
        streak_probability_used=False, log_chart_probability_used=False,
    )
    short_report = context_report(tuple(rounds[: 6 * 140]))
    short_time = next(row for row in short_report["features"] if row["name"] == "Time of day")
    assert short_time["brier_lift"] > 0
    assert not short_time["probability_valid"]
    assert not short_report["combined"]["probability_valid"]
    apply_context_forecast(forecast, short_report)
    assert forecast["context_probability_model"] is None

    long_report = context_report(tuple(rounds))
    by_name = {row["name"]: row for row in long_report["features"]}
    assert by_name["Time of day"]["probability_valid"]
    assert long_report["combined"]["probability_valid"]
    assert by_name["Day of week"]["test_days"] == 0
    apply_context_forecast(forecast, long_report)
    assert forecast["context_probability_model"]
    assert forecast["over_five_probability"] > 0.9
    assert forecast["estimated_multiplier"] > 3.75


def test_same_streak_can_validate_independently_by_time_block():
    first = datetime(2026, 1, 1, tzinfo=CLOCK_ZONE)
    rounds = []
    for day in range(14):
        for hour, outcome in ((4, 1.2), (20, 8.0)):
            for attempt in range(40):
                start = first + timedelta(days=day, hours=hour, seconds=100 * attempt)
                for step, value in enumerate((1.2, 2.8, 1.3, outcome)):
                    tick = start + timedelta(seconds=step * 10)
                    rounds.append((tick.isoformat(), (tick + timedelta(seconds=3)).isoformat(), value))

    report = context_report(tuple(rounds[:-1]))
    by_name = {row["name"]: row for row in report["features"]}
    time_streak = by_name["Time of day and streak"]
    assert time_streak["test_days"] == 12
    assert time_streak["parent_brier_lift"] > 0
    assert time_streak["probability_valid"]
    assert time_streak["current"][:2] == (559, 559)
    assert by_name["Weekday and streak"]["test_days"] == 0


def test_combined_forecast_blends_families_with_historical_anchor():
    hour = FEATURES.index("Time of day")
    weekday = FEATURES.index("Day of week")
    streak = FEATURES.index("Three-round streak")
    probability, point = combine_estimates(
        (0.2, 2.0), [(hour, (0.3, 3.0)), (weekday, (0.5, 5.0)), (streak, (0.8, 9.0))],
    )
    assert probability == pytest.approx((0.2 + 0.4 + 0.8) / 3)
    assert point == 5.0

    current = [None] * len(FEATURES)
    current[hour], current[streak] = (60, 60, 2.0), (36, 60, 3.0)
    forecast = dict(
        estimated_multiplier=2.0, multiplier_method="Historical median",
        over_five_baseline=0.2, over_five_probability=0.2, context_probability_model=None,
        streak_probability_used=False, log_chart_probability_used=False,
    )
    apply_context_forecast(forecast, {
        "features": [],
        "combined": {"probability_valid": True, "multiplier_valid": True, "current_profiles": current},
    })
    assert forecast["context_probability_model"] == COMBINED_MODEL
    assert forecast["over_five_probability"] == pytest.approx(0.4)
    assert forecast["estimated_multiplier"] == 4.0

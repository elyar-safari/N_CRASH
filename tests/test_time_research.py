from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from math import isclose
import os
from threading import Event
from zoneinfo import ZoneInfo

import pytest

from n_crash.feed_rounds import LIVE
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import microseconds
from n_crash.storage import connect
from n_crash.time_research import INTERVALS, RATE_KEYS, Filters, TimeResearchEngine, local_time, no_capture_ranges, statistics
from n_crash.time_research_formulas import archives, chronological_bounds, open_holdout, score_holdout
from n_crash.research_statistics import adjusted_pvalues


DAY = date(2026, 11, 20)
ISTANBUL = ZoneInfo("Europe/Istanbul")


@pytest.mark.parametrize("interval", INTERVALS)
def test_istanbul_midnight_and_clock_binning(interval):
    query = Filters(DAY, DAY, interval=interval)
    before = microseconds("2026-11-19T20:59:59.999999+00:00")
    after = before + 1
    assert local_time(before, ISTANBUL).isoformat() == "2026-11-19T23:59:59.999999+03:00"
    assert not query.includes(local_time(before, ISTANBUL))
    assert query.includes(local_time(after, ISTANBUL))
    stamp = microseconds("2026-11-20T03:59:59.485000+00:00")
    keys = dict(query.keys(local_time(stamp, ISTANBUL), stamp))
    assert keys["clock"] == f"06:{60 - interval:02d}"
    assert keys["timeline"] == f"2026-11-20T06:{60 - interval:02d}+03:00"


def test_filters_intersect_and_check_both_sides_of_midnight():
    saturday, sunday = DAY + timedelta(days=1), DAY + timedelta(days=2)
    query = Filters(DAY, sunday, 23 * 60, 59, weekday=5, dates=(saturday,))
    assert query.includes(datetime(2026, 11, 21, 0, 59, 59, 999999, ISTANBUL))
    assert not query.includes(datetime(2026, 11, 21, 1, 0, tzinfo=ISTANBUL))
    assert not query.includes(datetime(2026, 11, 22, 23, 30, tzinfo=ISTANBUL))
    stamp = microseconds("2026-11-21T20:30:00+00:00")
    keys = dict(query.keys(local_time(stamp, ISTANBUL), stamp))
    assert keys["weekend"] == "Weekend" and keys["weekday_hour"] == "Saturday 23:00"
    assert keys["week_weekday"] == "2026-11-16 · Saturday"


def test_repeated_civil_hour_has_distinct_utc_bins():
    zone = ZoneInfo("America/New_York")
    query = Filters(date(2026, 11, 1), date(2026, 11, 1), zone=zone.key, interval=30)
    stamps = tuple(microseconds(f"2026-11-01T{hour}:17:00Z") for hour in ("05", "06"))
    keys = [dict(query.keys(local_time(stamp, zone), stamp)) for stamp in stamps]
    assert keys[0]["hour"] == keys[1]["hour"] == "01:00"
    assert keys[0]["timeline"] == "2026-11-01T01:00-04:00"
    assert keys[1]["timeline"] == "2026-11-01T01:00-05:00"


def test_strict_threshold_counts_and_nominal_wilson_and_holm():
    values = [1., 1.2, 1.5, 2., 3., 5., 10., 20., 21.]
    result = statistics(values, minimum=10)
    assert result["below_minimum"]
    assert [result["rates"][key]["count"] for key in RATE_KEYS] == [6, 5, 4, 3, 2, 1, 1]
    assert (result["low"], result["median"], result["high"]) == (1, 3, 21)
    assert result["rates"][">2×"]["wilson_95_iid_reference"] == pytest.approx([.2666513, .8112252], abs=1e-5)
    assert adjusted_pvalues({"a": .01, "b": .03, "c": .11, "d": .012}) == {
        "a": .04, "b": .06, "c": .11, "d": .04}
    assert statistics([], 1) == {"valid": 0, "below_minimum": True, "rates": {}, "distribution": []}


def test_gaps_preserve_exclusive_end_and_disconnected_selected_minutes():
    gaps = no_capture_ranges(range(10, 14), {11}, ZoneInfo("UTC"))
    assert [(gap["start"], gap["end_exclusive"], gap["minutes"]) for gap in gaps] == [
        ("1970-01-01T00:10+00:00", "1970-01-01T00:11+00:00", 1),
        ("1970-01-01T00:12+00:00", "1970-01-01T00:14+00:00", 2)]
    assert [gap["minutes"] for gap in no_capture_ranges([10, 11, 14, 15], set(), ISTANBUL)] == [2, 2]


def test_archive_partitions_reject_overlap_and_exclusive_cutoff():
    partitions = {
        name: {"rows": 1, "first": f"2026-11-{day}T12:00:00Z", "last": f"2026-11-{day}T13:00:00Z"}
        for name, day in zip(("train", "validation", "calibration", "holdout"), range(20, 24))
    }
    assert chronological_bounds(partitions, microseconds("2026-11-23T13:00:00.000001Z"))["holdout"]
    with pytest.raises(ValueError, match="chronological"):
        chronological_bounds(partitions, microseconds("2026-11-23T13:00:00Z"))
    partitions["calibration"]["last"] = partitions["holdout"]["first"]
    with pytest.raises(ValueError, match="chronological"):
        chronological_bounds(partitions, microseconds("2026-11-24T00:00:00Z"))


@pytest.fixture(scope="module")
def real_engine():
    path = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not path:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE to the existing captured round archive for read-only acceptance.")
    return TimeResearchEngine(path)


def test_real_same_hour_against_indexed_database_values_and_paged_timestamps(real_engine):
    days = DAY, DAY + timedelta(days=1)
    query = Filters(days[0], days[1], start=360, end=419, dates=days, minimum=30)
    result = real_engine.run(query)
    assert list(result["groups"]["date"]) == [day.isoformat() for day in days]
    seen = set()
    with closing(connect(real_engine.path, read_only=True)) as db:
        for day in days:
            start = datetime(day.year, day.month, day.day, 3, tzinfo=timezone.utc)
            end = start + timedelta(hours=1)
            records = db.execute(
                """SELECT r.round_id,r.session_id,r.started,r.crashed,r.multiplier FROM rounds r
                   JOIN capture_sessions s ON s.id=r.session_id
                   WHERE r.started>=? AND r.started<? AND r.crashed IS NOT NULL
                   AND r.evidence=? AND s.source='live' """,
                (start.isoformat(timespec="microseconds"), end.isoformat(timespec="microseconds"), LIVE)).fetchall()
            ref = {(row["round_id"], row["session_id"]): row for row in records}
            key = "date", day.isoformat()
            count, _ = real_engine.page(key, 0, 0)
            group = result["groups"]["date"][day.isoformat()]
            assert count == group["valid"] > 10
            recovered = []
            for offset in range(0, count, 61):
                total, page = real_engine.page(key, offset, 61)
                assert total == count
                for identifier, local_start, score, utc_start, utc_crash, receipt, session in page:
                    assert identifier not in seen
                    seen.add(identifier)
                    row = ref[identifier, session]
                    assert (datetime.fromisoformat(row["started"]), datetime.fromisoformat(row["crashed"]),
                            row["multiplier"]) == (datetime.fromisoformat(utc_start), datetime.fromisoformat(utc_crash), score)
                    assert datetime.fromisoformat(local_start).hour == 6
                    assert datetime.fromisoformat(receipt).tzinfo is not None
                    assert utc_start <= utc_crash
                    recovered.append(score)
            assert Counter(dict(group["distribution"])) == Counter(recovered)
            assert group["rates"][">2×"]["count"] == sum(score > 2 for score in recovered)
            assert group["completed"] == len(records)
            assert group["excluded"] == len(records) - count
    assert result["groups"]["weekend"]["Weekend"]["valid"] > 0
    assert result["groups"]["weekend"]["Weekdays"]["valid"] > 0
    assert any(item["dimension"] == "date" and item["overlap"] == 0 for item in result["comparisons"])


def test_real_large_immutable_scope_cache_and_archive_baseline(real_engine):
    query = Filters(date(2026, 11, 19), date(2026, 11, 27), minimum=30)
    result = real_engine.run(query)
    assert result["observation_count"] >= 19000
    assert sum(group["valid"] for group in result["groups"]["hour"].values()) == result["observation_count"]
    assert result["coverage_gaps"]
    name, contrast = next(iter(result["weekday_hour_interactions"].items()))
    day, hour = name.split()
    other_day, other_hour = contrast["reference_weekday"], contrast["reference_hour"]
    names = (name, f"{other_day} {hour}", f"{day} {other_hour}", f"{other_day} {other_hour}")
    counts, rates = [], []
    for cell in names:
        total, rounds = real_engine.page(("weekday_hour", cell), 0, 10000)
        counts.append(total)
        rates.append(sum(round_[2] > 2 for round_ in rounds) / total)
    assert contrast["counts"] == counts
    assert contrast["difference_in_differences"] == pytest.approx(rates[0] - rates[1] - rates[2] + rates[3])
    assert all(row["minutes"] > 0 for row in result["coverage_gaps"])
    assert all(item["excluded"] >= 0 for item in result["groups"]["timeline"].values())
    identifier = next(row["id"] for row in archives(real_engine.path) if row["model_version"] == "formula-lab-1")
    metadata, rows, estimates, baseline = open_holdout(real_engine.path, identifier,
                                                      {row.identifier: row for row in real_engine.snapshot.rows}, None)
    selected = tuple(estimates)[:2]
    report = score_holdout((metadata, rows, estimates, baseline), query, selected, None)
    matched = [i for i, row in enumerate(rows) if all(estimates[key][i] is not None for key in selected)]
    assert len(matched) == report["matched_count"] > 3000
    first, second = (item for item in report["results"] if item["dimension"] == "all")
    assert first["holdout_ids_sha256"] == second["holdout_ids_sha256"]
    assert isclose(first["baseline_mae"], sum(abs(rows[i].multiplier - baseline) for i in matched) / len(matched))
    assert isclose(first["mae"], sum(abs(rows[i].multiplier - estimates[selected[0]][i]) for i in matched) / len(matched))


def test_pre_cancelled_read_releases_without_results(real_engine):
    engine = TimeResearchEngine(real_engine.path)
    token = Event()
    token.set()
    with pytest.raises(ResearchCancelled):
        engine.run(Filters(DAY, DAY), token)
    assert engine.active is None



def test_real_overlap_is_visible_even_between_nonreference_periods(real_engine):
    query = Filters(DAY, DAY, periods=(("Early", 0, 100), ("First", 360, 419), ("Second", 390, 449)))
    result = real_engine.run(query)
    overlap = next(item for item in result["comparisons"]
                   if item["dimension"] == "period" and {item["reference"], item["comparison"]} == {"First", "Second"})
    assert overlap["overlap"] > 0
    assert overlap["unavailable"] == "Windows share observations."
    assert "conditional_inference" not in overlap
    window = next(item for item in result["patterns"]["rolling"] if item["rows"] > 10)
    count, rows = real_engine.page(("rolling", window["window_end_exclusive"]), 0, 10)
    assert count == window["rows"] and len(rows) == 10


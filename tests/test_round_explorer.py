from contextlib import closing
from datetime import datetime, timedelta
import os

import pytest

from n_crash.round_explorer import history, window
from n_crash.research_data import microseconds
from n_crash.storage import connect


# Recorded-data assertions use an optional, private JSON file alongside the local capture.
def _load_expected():
    import json
    from pathlib import Path

    location = os.environ.get("N_CRASH_TEST_EXPECTATIONS")
    if not location or not os.environ.get("N_CRASH_TIME_TEST_DATABASE"):
        return {}
    return json.loads(Path(location).read_text(encoding="utf-8"))


expected = _load_expected()


@pytest.fixture
def capture_path():
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    if not (path := os.environ.get("N_CRASH_TIME_TEST_DATABASE")):
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    return path


def test_actual_midnight_window_uses_start_and_excludes_exact_end(capture_path):
    a, b = expected["round_explorer_12"], expected["round_explorer_11"]
    rows = history(capture_path, start=a, end=b, descending=False)["rows"]
    assert [r["round_id"] for r in rows] == [expected["round_explorer_10"], expected["round_explorer_09"]]
    assert [r["date"] for r in rows] == ["2026-12-13", "2026-12-14"]
    assert rows[0]["stop"].startswith(expected["round_explorer_08"])
    with closing(connect(capture_path, read_only=True)) as db:
        for row in rows:
            original = db.execute("SELECT started,crashed,multiplier FROM rounds WHERE session_id=? AND round_id=?",
                                  (row["session_id"], row["round_id"])).fetchone()
            assert tuple(original) == (row["start_original"], row["stop_original"], row["multiplier"])
            assert row["duration_us"] == microseconds(original["crashed"]) - microseconds(original["started"])
    following = history(capture_path, start="2026-12-14T00:00", end="2026-12-14T00:01", identifier=expected["round_explorer_07"])
    assert not following["rows"]
    exact = history(capture_path, start=a, end=b, identifier=expected["round_explorer_07"])["rows"]
    assert exact == rows[:1]
    partial = history(capture_path, start=a, end=b, identifier=expected["round_explorer_06"], partial=True)["rows"]
    assert {item["round_id"] for item in partial} == {item["round_id"] for item in rows}


def test_single_day_pagination_and_multiday_sort(capture_path):
    day = dict(start="2026-11-19T00:00", end="2026-11-20T00:00")
    whole = history(capture_path, **day, limit=100)
    assert 10 < len(whole["rows"]) < 100 and whole["next"] is None
    assert {item["date"] for item in whole["rows"]} == {"2026-11-19"}
    page = 0
    combined = []
    while page is not None:
        result = history(capture_path, **day, limit=10, page=page, as_of=whole["as_of"])
        combined.extend(result["rows"])
        page = result["next"]
    assert combined == whole["rows"]
    multi = dict(start="2026-12-13T19:00", end="2026-12-14T21:00", limit=15)
    newest = history(capture_path, **multi)
    assert newest["next"] == 1
    assert newest["rows"][0]["date"] == "2026-12-14"
    assert newest["rows"][0]["start"] == expected["round_explorer_05"]
    oldest = history(capture_path, **multi, descending=False, as_of=newest["as_of"])
    assert oldest["rows"][0]["date"] == "2026-12-13"
    for order, field in (("date","date"), ("start","start"), ("stop","stop"), ("duration","duration_us"), ("score","multiplier")):
        results = history(capture_path, **day, order=order, descending=True, limit=100)
        values = [row[field] for row in results["rows"] if row[field] is not None]
        assert values == sorted(values, reverse=True)


def test_original_ids_filters_and_rolling_window_clock(capture_path):
    accepted = history(capture_path, start="2026-11-26T18:00", end="2026-11-26T19:00",
                       identifier=expected["round_explorer_04"], id_state="duplicate")
    assert [item["round_id"] for item in accepted["rows"]] == [expected["round_explorer_04"]]
    start, end = expected["round_explorer_03"], "2026-12-14T13:00:25"
    missing = history(capture_path, start=start, end=end, id_state="missing")
    assert not missing["rows"]
    assert not history(capture_path, start=start, end=end, minimum=3)["rows"]
    row, = history(capture_path, start=start, end=end, maximum=3)["rows"]
    assert row["round_id"] == expected["round_explorer_02"] and row["multiplier"] == expected["round_explorer_01"]
    now = microseconds("2026-12-15T02:03:00+03:00")
    yesterday = window("", "", "yesterday", now)
    assert [item.isoformat() for item in yesterday] == ["2026-12-14T00:00:00+03:00", "2026-12-15T00:00:00+03:00"]
    first,last = window("", "", "3h", now)
    assert last - first == timedelta(hours=3) and first.day == 14
    with pytest.raises(ValueError):
        window("2026-12-13T21:00", "2026-12-13T19:00", "", now)


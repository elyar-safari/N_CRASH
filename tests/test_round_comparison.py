"""Recorded-data acceptance and isolated boundary cases for historical matching."""

from contextlib import closing
import csv
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import io
import json
import os
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from n_crash import captured_clock_comparison as reserved
from n_crash.feed_rounds import LIVE, store_round_event
from n_crash.round_comparison import DAY, Query, boundary, browse, compare
from n_crash.round_comparison_export import SHEET, export
from n_crash.storage import connect, initialize

REFERENCE = date(2026, 11, 25)
PREVIOUS = REFERENCE - timedelta(days=1)
EMPTY = PREVIOUS - timedelta(days=1)
ZONE = timezone(timedelta(hours=3))
UTC = timezone.utc


def event_round(db, session, identifier, start, score, *, stop=True, started=True, conflict=False):
    first = 60 * identifier
    received = start + timedelta(seconds=2, microseconds=350)
    for i, (target, event) in enumerate((
        ("OnStart", {"ts": int(start.timestamp() * 1000)} if started else {}),
        ("OnCrash", {"f": score, **({"ts": int(start.timestamp() * 1000) + 1250} if stop else {})}),
        *([("OnStart", {"ts": int(start.timestamp() * 1000) + 500})] if conflict else []),
    )):
        fields = {"l": identifier, **event}
        timing = received if target == "OnCrash" else start + timedelta(milliseconds=30)
        observed = timing.astimezone(UTC).isoformat()
        message = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                                VALUES (?,'fixture',?,?,'incoming','json')""", (session, first + i, observed)).lastrowid
        db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json',?,?)",
                   (message, target, json.dumps({"arguments": [fields]})))
        store_round_event(db, session, message, observed, target, fields)


def open_session(db, session, day):
    start = datetime.combine(day, time(), ZONE).astimezone(UTC).isoformat()
    db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,NULL,'complete')", (session, start))
    db.execute("INSERT INTO connections VALUES (?,'fixture',NULL,'local-control',?,NULL)", (session, start))


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        open_session(db, 1, PREVIOUS)
        open_session(db, 2, REFERENCE)
        open_session(db, 3, PREVIOUS)
        dt = datetime.combine(PREVIOUS, time(13, 0, 30, 125000), ZONE)
        offsets = (-60, -30, -15, -10, -5, 0, 2, 5, 10, 15, 30, 60, 61)
        for index, offset in enumerate(offsets):
            event_round(db, 1, index + 1, dt + timedelta(seconds=offset), 1.3 + index)
        event_round(db, 2, 100, dt + timedelta(days=1), 2.75)
        event_round(db, 3, 6, dt, 6.3)  # Exact duplicate of original round 6.
        event_round(db, 1, 150, dt + timedelta(seconds=3), 4.05, stop=False)
        event_round(db, 1, 151, dt + timedelta(seconds=4), 2.95, conflict=True)
        event_round(db, 1, 152, dt + timedelta(seconds=4), 9.5, started=False)
        event_round(db, 1, 153, dt + timedelta(seconds=6), 2.3)
        event_round(db, 3, 153, dt + timedelta(seconds=8), 2.3)
        event_round(db, 1, 154, datetime.combine(PREVIOUS, time(), ZONE), 10.2)
        event_round(db, 3, 155, datetime.combine(PREVIOUS, time(23, 59, 59, 999000), ZONE), 12.4)
    return path


@pytest.mark.parametrize(("tolerance", "deltas"), [
    (0, [0]), (5, [0, 2, 3, -5, 5]), (10, [0, 2, 3, -5, 5, -10, 10]),
    (15, [0, 2, 3, -5, 5, -10, 10, -15, 15]),
    (30, [0, 2, 3, -5, 5, -10, 10, -15, 15, -30, 30]),
    (60, [0, 2, 3, -5, 5, -10, 10, -15, 15, -30, 30, -60, 60]),
    (4, [0, 2, 3]),
])
def test_signed_tolerance_matches_and_unmatched_dates(ledger, tolerance, deltas):
    before = sha256(ledger.read_bytes()).hexdigest()
    result = compare(ledger, Query(REFERENCE, (PREVIOUS, EMPTY), at=time(13, 0, 30), tolerance=tolerance))
    assert result["reference"]["round_id"] == "feed-100"
    assert result["reference"]["start"].endswith("13:00:30.125+03:00")
    assert result["rows"][0]["status"] == "No Match"
    assert [row["difference_us"] for row in result["rows"][1:]] == [delta * 1_000_000 for delta in deltas]
    assert result["rows"][1]["status"] == "Exact match"
    assert result["rows"][1]["round"]["round_id"] == "feed-6"
    assert result["rows"][1]["round"]["duration_us"] == 1_250_000
    assert result["rows"][1]["round"]["multiplier"] == 6.3
    assert sha256(ledger.read_bytes()).hexdigest() == before


def test_midnight_stop_is_separate_and_missing_fields_are_not_filled(ledger):
    result = compare(ledger, Query(REFERENCE, (PREVIOUS,), mode="same-clock", at=time(), tolerance=5))
    assert [match["round"]["round_id"] for match in result["rows"]] == ["feed-154"]
    assert result["rows"][0]["round"]["start"] == "2026-11-24T00:00:00.000+03:00"
    result = compare(ledger, Query(REFERENCE, (PREVIOUS,), mode="window", at=time(23, 59), end=None))
    record = result["rows"][0]["round"]
    assert record["round_id"] == "feed-155"
    assert record["start"] == "2026-11-24T23:59:59.999+03:00"
    assert record["stop"] == "2026-11-25T00:00:01.249+03:00"
    assert boundary(PREVIOUS, DAY) == boundary(REFERENCE)
    facts = browse(ledger, PREVIOUS)
    records = {row["round_id"]: row for row in facts["items"]}
    assert {"feed-151", "feed-152", "feed-153"}.isdisjoint(records)
    assert facts["excluded"]["conflicting_id_or_event"] == 2
    missing = records["feed-150"]
    assert missing["stop"] is None and missing["duration_us"] is None
    assert missing["received"].endswith("13:00:35.125350+03:00")
    assert not browse(ledger, PREVIOUS, identifier="feed-152")["items"]


def test_all_modes_paging_and_filters_read_original_ids(ledger):
    for mode in ("exact", "same-clock", "custom"):
        result = compare(ledger, Query(REFERENCE, (PREVIOUS,), mode=mode, at=time(13, 0, 30, 125000),
                                       tolerance=30, minimum=6, maximum=7, identifier="feed-6"))
        assert result["reference"] is None
        assert result["rows"][0]["round"]["round_id"] == "feed-6"
    query = Query(REFERENCE, (PREVIOUS,), mode="chronological", order="newest")
    page1 = compare(ledger, query, limit=3)
    page2 = compare(ledger, query, page1["next"], 3, as_of=page1["selection"]["as_of"])
    assert [r["round"]["round_id"] for r in page1["rows"]] == ["feed-155", "feed-13", "feed-12"]
    assert {r["round"]["round_id"] for r in page1["rows"]}.isdisjoint(r["round"]["round_id"] for r in page2["rows"])
    assert compare(ledger, Query(REFERENCE, previous=7, mode="exact"))["selection"]["comparison_dates"][0] == "2026-11-18"
    assert compare(ledger, Query(REFERENCE, first=EMPTY, last=PREVIOUS, mode="exact"))["selection"]["comparison_dates"] == [
        "2026-11-23", "2026-11-24"]
    assert compare(ledger, Query(REFERENCE, (PREVIOUS, EMPTY), mode="exact", weekday=1))["selection"]["comparison_dates"] == ["2026-11-24"]
    assert compare(ledger, Query(REFERENCE, all_dates=True, mode="exact"))["selection"]["comparison_dates"] == ["2026-11-24", "2026-11-25"]


def test_csv_and_xlsx_keep_identity_precision_and_configuration(ledger):
    query = Query(REFERENCE, (PREVIOUS,), reference_id="feed-100", tolerance=4)
    with export(ledger, query, "csv") as document:
        rows = list(csv.DictReader(io.TextIOWrapper(document, encoding="utf-8-sig")))
    assert len(rows) == 3
    assert [row["Round ID"] for row in rows] == ["feed-6", "feed-7", "feed-150"]
    assert rows[1]["Difference (seconds)"] == "2"
    assert rows[0]["Actual start (Istanbul)"] == "2026-11-24T13:00:30.125+03:00"
    assert rows[2]["Stop (Istanbul)"] == ""
    assert json.loads(rows[0]["Comparison metadata"])["tolerance_seconds"] == 4
    with export(ledger, query, "xlsx") as document, ZipFile(document) as book:
        assert book.testzip() is None
        workbook = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
    text = [item.text for item in workbook.iter(f"{{{SHEET}}}t")]
    assert "feed-100" in text and "feed-150" in text
    assert "2026-11-24T13:00:30.125+03:00" in text


def test_reserved_outcomes_never_reach_reference_or_export(ledger, monkeypatch):
    early, middle, late = date(2026, 11, 28), date(2026, 11, 29), date(2026, 12, 10)
    with closing(connect(ledger)) as db, db:
        for session, day, value in ((4, early, 1234), (5, middle, 5678), (6, late, 2.23)):
            open_session(db, session, day)
            event_round(db, session, session * 100 + 23, datetime.combine(day, time(13), ZONE), value)
    monkeypatch.setattr(reserved, "RESERVED", 1)
    assert not browse(ledger, early)["items"]
    result = compare(ledger, Query(late, (early, middle, late + timedelta(days=1)), mode="exact"))
    assert result["selection"]["reserve_frontier"] and not any(row["round"] for row in result["rows"])
    assert result["rows"][0]["status"].startswith("Unavailable")
    assert browse(ledger, late)["items"][0]["multiplier"] == 2.23


def test_large_selected_history_paginates_without_repeating_ids(ledger):
    with closing(connect(ledger)) as db, db:
        open_session(db, 4, EMPTY)
        for index in range(700):
            event_round(db, 4, 1000 + index, datetime.combine(EMPTY, time(), ZONE) +
                        timedelta(seconds=index * 4), 1.15)
    query = Query(REFERENCE, (EMPTY,), mode="chronological")
    first = compare(ledger, query, limit=100)
    final = compare(ledger, query, offset=675, limit=100, as_of=first["selection"]["as_of"])
    assert first["next"] == 100 and final["next"] is None
    assert len(final["rows"]) == 25
    assert [row["round"]["round_id"] for row in final["rows"]] == [f"feed-{index}" for index in range(1675, 1700)]


# Recorded-data assertions use an optional, private JSON file alongside the local capture.
def _load_expected():
    import json
    from pathlib import Path

    location = os.environ.get("N_CRASH_TEST_EXPECTATIONS")
    if not location or not os.environ.get("N_CRASH_TIME_TEST_DATABASE"):
        return {}
    return json.loads(Path(location).read_text(encoding="utf-8"))


expected = _load_expected()


def test_real_captured_rounds_match_sqlite_and_game_events():
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    path = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not path:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    query = Query(date(2026, 12, 11), (date(2026, 12, 10),), at=time(13, 0, 30))
    result = compare(path, query)
    assert result["reference"]["round_id"] == expected["round_comparison_04"]
    assert [row["round"]["round_id"] for row in result["rows"]] == [expected["round_comparison_02"], expected["round_comparison_14"], expected["round_comparison_12"]]
    with closing(connect(path, read_only=True)) as db:
        for row in [result["reference"], *(item["round"] for item in result["rows"])]:
            key = row["session_id"], row["round_id"]
            stored = db.execute("""SELECT started,crashed,multiplier,evidence FROM rounds
                                   WHERE session_id=? AND round_id=?""", key).fetchone()
            assert tuple(stored) == (row["start_original"], row["stop_original"], row["multiplier"], LIVE)
            receipt = db.execute("""SELECT m.observed FROM round_events e JOIN raw_messages m ON m.id=e.message_id
                                    JOIN parsed_events p ON p.message_id=m.id
                                    WHERE e.session_id=? AND e.round_id=? AND p.target='OnCrash' AND m.observed=?""",
                                 (*key, row["received_original"])).fetchone()
            assert receipt is not None



def test_score_mode_uses_literal_clock_until_an_actual_reference_is_selected():
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    path = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not path:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    reference_day = date(2026, 12, 11)
    earlier = date(2026, 12, 10)
    literal = compare(path, Query(reference_day, (earlier,), mode="score", at=time(13, 0, 30), tolerance=10))
    assert literal["reference"] is None
    assert literal["selection"]["target_clock_us"] == expected["round_comparison_20"]
    assert [(entry["round"]["round_id"], entry["difference_us"]) for entry in literal["rows"]] == [
        (expected["round_comparison_04"], -expected["round_comparison_19"]), (expected["round_comparison_18"], expected["round_comparison_17"]), (expected["round_comparison_02"], -expected["round_comparison_16"]),
    ]
    narrow = compare(path, Query(reference_day, mode="score", previous=1, at=time(13, 0, 30), tolerance=5))
    assert narrow["rows"][-1]["status"] == "No Match"
    assert narrow["rows"][-1]["date"] == "2026-12-10"
    selected = Query(reference_day, (earlier,), mode="score", reference_id=expected["round_comparison_04"])
    picked = compare(path, selected)
    assert [(entry["round"]["round_id"], entry["difference_us"]) for entry in picked["rows"]] == [
        (expected["round_comparison_04"], 0), (expected["round_comparison_02"], -expected["round_comparison_15"]), (expected["round_comparison_14"], expected["round_comparison_13"]),
        (expected["round_comparison_12"], -expected["round_comparison_11"]),
    ]
    assert picked["rows"][0]["status"] == "Reference round"
    for entry in picked["rows"]:
        round_data = entry["round"]
        with closing(connect(path, read_only=True)) as db:
            stored = db.execute("SELECT started,multiplier FROM rounds WHERE session_id=? AND round_id=?",
                                (round_data["session_id"], round_data["round_id"])).fetchone()
        assert tuple(stored) == (round_data["start_original"], round_data["multiplier"])
    with export(path, selected, "csv", as_of=picked["selection"]["as_of"]) as document:
        rows = list(csv.DictReader(io.TextIOWrapper(document, encoding="utf-8-sig")))
    assert [row["Round ID"] for row in rows] == [entry["round"]["round_id"] for entry in picked["rows"]]


def test_selected_round_matches_other_ids_across_previous_dates():
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    path = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not path:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE for recorded-data acceptance.")
    chosen = expected["round_comparison_10"]
    day = date(2026, 12, 14)
    cutoff = "2026-12-15T00:00:00+00:00"
    from dataclasses import replace
    query = Query(day, first=date(2026, 12, 9), last=date(2026, 12, 13),
                  mode="score", reference_id=chosen, tolerance=5)
    # Extra filters retained by a client in another mode cannot restrict candidate rows in score mode.
    stale = replace(query, identifier=chosen, minimum=99, weekday=8, order="id")
    narrow = compare(path, stale, as_of=cutoff)
    assert narrow == compare(path, query, as_of=cutoff)
    assert narrow["selection"]["round_id_filter"] == ""
    assert narrow["selection"]["target_clock_us"] == expected["round_comparison_09"]
    assert [(item["date"], item["round"]["round_id"], item["difference_us"])
            for item in narrow["rows"] if item["round"]] == [
        ("2026-12-14", chosen, 0), ("2026-12-13", expected["round_comparison_08"], expected["round_comparison_07"]),
        ("2026-12-12", expected["round_comparison_06"], expected["round_comparison_05"]), ("2026-12-11", expected["round_comparison_04"], expected["round_comparison_03"]),
        ("2026-12-10", expected["round_comparison_02"], -expected["round_comparison_01"]),
    ]
    assert narrow["rows"][-1]["date"] == "2026-12-09" and narrow["rows"][-1]["status"] == "No Match"
    wide = compare(path, replace(query, tolerance=30), as_of=cutoff)
    assert len(wide["rows"]) == 16
    counts = {day: sum(item["date"] == day and item["round"] is not None for item in wide["rows"])
              for day in ("2026-12-13", "2026-12-12", "2026-12-11", "2026-12-10")}
    assert list(counts.values()) == [3, 4, 4, 3]
    with closing(connect(path, read_only=True)) as db:
        for date_string in counts:
            entries = [item for item in wide["rows"] if item["date"] == date_string]
            distances = [abs(item["difference_us"]) for item in entries]
            assert distances == sorted(distances)
            for entry in entries:
                row = entry["round"]
                original = db.execute("SELECT started,multiplier FROM rounds WHERE session_id=? AND round_id=?",
                                      (row["session_id"], row["round_id"])).fetchone()
                assert tuple(original) == (row["start_original"], row["multiplier"])
                assert row["round_id"] != chosen and row["start"].startswith(entry["date"])
    with export(path, stale, "csv", as_of=cutoff) as document:
        exported = list(csv.DictReader(io.TextIOWrapper(document, encoding="utf-8-sig")))
    assert [line["Round ID"] for line in exported] == [item["round"]["round_id"] if item["round"] else ""
                                                       for item in narrow["rows"]]

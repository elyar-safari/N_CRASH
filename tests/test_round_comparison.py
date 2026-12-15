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


def test_score_clock_edges_and_exclusions(ledger):
    from dataclasses import replace

    target = datetime.combine(EMPTY, time(20, 0, 32, 456000), ZONE)
    with closing(connect(ledger)) as db, db:
        open_session(db, 4, EMPTY)
        for i, ms in enumerate((-5001, -5000, -4999, 0, 1, 4999, 5000, 5001)):
            event_round(db, 4, 900+i, target + timedelta(milliseconds=ms), 1.0 + i)
        event_round(db, 2, 999, target + timedelta(days=2), 2.0)
    query = Query(REFERENCE, (EMPTY, PREVIOUS), mode="score", reference_id="feed-999",
                  at=time(9), score_order="closest", tolerance=5)
    result = compare(ledger, query)
    assert result["reference"]["start"].endswith("20:00:32.456+03:00")
    assert result["reference"]["received"].endswith("20:00:34.456350+03:00")
    assert result["rows"][-1]["status"] == "No Match"
    assert result["rows"][-1]["date"] == PREVIOUS.isoformat()
    assert [item["difference_us"] for item in result["rows"][:-1]] == [
        0, 0, 1000, -4999000, 4999000, -5000000, 5000000]
    assert all(item["absolute_difference_us"] == abs(item["difference_us"]) for item in result["rows"][:-1])
    exact = compare(ledger, replace(query, tolerance=0))
    assert [item["round"]["round_id"] for item in exact["rows"] if item["round"]] == ["feed-999", "feed-903"]
    literal = compare(ledger, replace(query, reference_id="", at=time(20, 0, 32, 457000), tolerance=0))
    assert literal["reference"] is None and literal["rows"][0]["round"]["round_id"] == "feed-904"
    report = compare(ledger, replace(query, reference_id="feed-100", tolerance=30))
    assert report["selection"]["excluded"] == {"duplicate_capture": 1, "conflicting_id_or_event": 2}
    assert not any(item["round"] and item["round"]["round_id"] in {"feed-151", "feed-152", "feed-153"}
                   for item in report["rows"])


@pytest.mark.parametrize("order,field,descending", [
    ("closest", "absolute_difference_us", False), ("newest", "date", True), ("date", "date", False),
    ("highest", "multiplier", True), ("lowest", "multiplier", False), ("id", "round_id", False),
])
def test_cross_date_order_precedes_pagination_and_matches_export(ledger, order, field, descending):
    query = Query(REFERENCE, first=EMPTY, last=PREVIOUS, mode="score", reference_id="feed-100", score_order=order)
    first = compare(ledger, query, limit=3)
    snapshot = first["selection"]["as_of"]
    rows = first["rows"]
    offset = first["next"]
    while offset is not None:
        page = compare(ledger, query, offset=offset, limit=3, as_of=snapshot)
        rows.extend(page["rows"])
        offset = page["next"]
    matches = [entry for entry in rows if entry["round"]]
    assert len(matches) == 12 and len(rows) == 13
    values = [entry[field] if field in entry else entry["round"][field] for entry in matches]
    if field == "round_id":
        values = [int(key[5:]) for key in values]
    assert values == sorted(values, reverse=descending)
    with export(ledger, query, "csv", as_of=snapshot) as document:
        exported = list(csv.DictReader(io.TextIOWrapper(document, encoding="utf-8-sig")))
    assert [line["Round ID"] for line in exported] == [(entry["round"] or {}).get("round_id","") for entry in rows]


def test_explorer_event_window_filters_and_protection(ledger):
    from n_crash.round_explorer import history, window
    from n_crash.research_data import microseconds

    options = dict(start="2026-11-24T23:59:59.999", end="2026-11-25T00:00:00")
    row, = history(ledger, **options)["rows"]
    assert row["round_id"] == "feed-155" and row["stop"].startswith("2026-11-25T00:00:01.249")
    assert row["start_original"].startswith("2026-11-24T20:59:59.999")
    assert row["result_receipt"] != row["stop_original"]
    assert not history(ledger, start="2026-11-24T23:59", end=options["start"])["rows"]
    interval = dict(start=options["start"], end="2026-11-25T13:00:31", order="score", descending=False)
    first = history(ledger, **interval, limit=1)
    assert first["rows"][0]["round_id"] == "feed-100"
    second = history(ledger, **interval, limit=1, page=first["next"], as_of=first["as_of"])
    assert second["rows"][0]["round_id"] == "feed-155" and second["next"] is None
    assert history(ledger, **interval, minimum=2.75, maximum=2.75, identifier="100")["rows"] == first["rows"]
    assert not history(ledger, **interval, minimum=13)["rows"]
    key = dict(start="2026-11-24T13:00", end="2026-11-24T13:01")
    assert not history(ledger, **key, identifier="152")["rows"]
    missing, = history(ledger, **key, identifier="150")["rows"]
    assert missing["stop"] is missing["duration_us"] is None
    copies = history(ledger, **key, identifier="6", id_state="duplicate")
    assert copies["repeated_ids_on_page"] == 2
    assert {row["session_id"] for row in copies["rows"]} == {1, 3}
    protected = history(ledger, start="2026-11-28T00:00", end="2026-11-29T00:00")
    assert protected["protected_window"] and "protected" in protected["empty_reason"]
    now = microseconds("2026-11-25T01:15:00+03:00")
    for quick, day, hour in (("yesterday",24,0), ("today",25,0), ("24h",24,1), ("7d",18,1)):
        start, end = window("", "", quick, now)
        assert (start.day, start.hour) == (day, hour)
        assert end - start == timedelta(days=7 if quick == "7d" else 1)


def test_round_history_desktop_flow(ledger, monkeypatch):
    from time import monotonic, sleep
    from PySide6 import QtCore, QtWidgets as Qt, QtTest
    from n_crash import gui
    from n_crash.studio import v4_round_comparison as ui
    from n_crash.studio.v4_desktop import ResearchDesktop

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(gui, "DATA", ledger.parent)
    monkeypatch.setattr(gui, "DATABASE", ledger)
    monkeypatch.setattr(ResearchDesktop, "start_worker", lambda _: None)
    app = Qt.QApplication.instance() or Qt.QApplication([])
    window = gui.Window(v4=True)

    def wait(check):
        until = monotonic() + 15
        while monotonic() < until:
            app.processEvents()
            if check():
                app.processEvents()
                return
            sleep(.01)
        pytest.fail(f"Historical query timed out: {explorer.status.text()} / {view.info.text()}")

    def click(parent, title):
        next(b for b in parent.findChildren(Qt.QPushButton) if b.text() == title).click()

    try:
        window.resize(1120, 750)
        window.show()
        desktop = window.v4
        explorer = desktop.round_explorer
        panel = desktop.time_research
        view = panel.round_comparison
        wait(lambda: desktop.ready and window.live_ready)
        window.open_page("Round Explorer")
        wait(lambda: explorer.result is not None)
        explorer.filter_toggle.click()
        explorer.first[0].setDate(QtCore.QDate(REFERENCE))
        explorer.first[1].setTime(QtCore.QTime(13, 0, 30, 125))
        explorer.last[0].setDate(QtCore.QDate(REFERENCE))
        explorer.last[1].setTime(QtCore.QTime(13, 0, 31))
        explorer.identifier.setText("100")
        assert explorer.pending and not explorer.next.isEnabled()
        explorer.apply_button.click()
        assert not explorer.filters.isEnabled()
        wait(lambda: not explorer.pending)
        assert explorer.records.item(0, 0).text() == "feed-100"
        assert "end excluded" in explorer.status.text()
        explorer.records.selectRow(0)
        explorer.use_button.click()
        app.processEvents()
        assert window.shell.current_page == "Round Comparison"
        assert window.nav.currentItem().text() == "Round History"
        assert view.isVisible() and view.at.text() == "13:00:30.125"
        assert view.reference_id.text() == "feed-100"
        assert view.tolerance.currentData() == 30
        assert [view.tolerance.itemData(i) for i in range(view.tolerance.count())] == [0,5,10,15,30,60,120,300,-1]
        view.preset.setCurrentIndex(view.preset.findData(0))
        view.extra.setText(f"{PREVIOUS}, {EMPTY}")
        view.run_button.click()
        wait(lambda: view.result is not None)
        assert view.table.rowCount() == 13 and view.table.columnCount() == 9
        assert view.table.item(12, 8).text() == "No Match"
        assert "Conflicts 2" in view.info.text() and "Duplicates 1" in view.info.text()
        assert view.table.item(2, 6).text() == "+2" and view.table.item(2, 7).text() == "2"
        assert view.table.item(3, 3).text() == "Unavailable"
        assert view.table.item(3, 4).text() == "Unavailable"
        fixed = view.table.fixed
        view.table.horizontalScrollBar().setValue(view.table.horizontalScrollBar().maximum())
        app.processEvents()
        assert fixed.isVisible() and fixed.width() < view.table.viewport().width()
        assert fixed.columnViewportPosition(0) == 0
        opened = []
        monkeypatch.setattr(ui, "details", lambda _, record: opened.append(record))
        point = fixed.visualRect(fixed.model().index(1, 0)).center()
        QtTest.QTest.mouseClick(fixed.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=point)
        assert opened[0]["round_id"] == "feed-6"
        view.toggle_filters()
        view.tolerance.setCurrentIndex(view.tolerance.findData(0))
        assert view.result is None and not view.save_button.isEnabled()
        view.run_button.click()
        wait(lambda: view.result is not None)
        assert view.table.rowCount() == 3
        window.open_page("Time Research")
        panel.date_source.setCurrentIndex(panel.date_source.findData("rounds"))
        app.processEvents()
        assert view.isVisible() and view.table.rowCount() == 3
        window.open_page("Historical Comparison")
        click(window.shell.surfaces["Historical Comparison"], "Compare rounds by start time")
        assert window.shell.current_page == "Round Comparison" and view.isVisible()
        assert view.reference_id.text() == "feed-100"
        view.at.setText("13:00:30.126")
        assert not view.reference_id.text()
    finally:
        window.close()
        app.processEvents()


def test_receipt_cutoff_and_conflicting_reference_do_not_supply_a_clock(ledger):
    from n_crash.round_explorer import history

    before_result = "2026-11-25T10:00:31.000000+00:00"
    assert not browse(ledger, REFERENCE, identifier="feed-100", as_of=before_result)["items"]
    check = history(ledger, start="2026-11-25T13:00", end="2026-11-25T13:01", as_of=before_result)
    assert not check["rows"] and "Excluded" in check["empty_reason"]
    with pytest.raises(ValueError, match="Conflicting"):
        compare(ledger, Query(PREVIOUS, (EMPTY,), mode="score", reference_id="feed-153"))
    protected = date(2026, 11, 28)
    result = compare(ledger, Query(REFERENCE, (protected,), mode="score", reference_id="feed-100"))
    assert result["selection"]["protected_dates"] == [protected.isoformat()]
    assert result["rows"][-1]["round"] is None and "protected" in result["rows"][-1]["status"]


def test_explorer_never_takes_stop_from_a_different_score(ledger):
    from n_crash.round_explorer import history

    # Link a second crash with a different score to a fixture whose valid crash had no timestamp.
    with closing(connect(ledger)) as db, db:
        stamp = datetime.combine(PREVIOUS, time(13, 0, 34), ZONE).astimezone(UTC)
        observed = (stamp + timedelta(seconds=1)).isoformat()
        message = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                                VALUES (1,'fixture',99999,?,'incoming','json')""", (observed,)).lastrowid
        fields = {"l": 150, "ts": int(stamp.timestamp()*1000), "f": 9.0}
        db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json','OnCrash',?)",
                   (message, json.dumps({"arguments": [fields]})))
        db.execute("INSERT INTO round_events VALUES (1,'feed-150',?)", (message,))
        db.execute("UPDATE rounds SET crashed=? WHERE round_id='feed-150'", (stamp.isoformat(),))
    item, = history(ledger, start="2026-11-24T13:00", end="2026-11-24T13:01", identifier="150")["rows"]
    assert item["multiplier"] == 4.05
    assert item["stop"] is item["stop_original"] is item["duration_us"] is None
    assert browse(ledger, PREVIOUS, identifier="feed-150")["excluded"]["conflicting_id_or_event"] == 1

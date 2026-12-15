"""Tests for the sealed boundary and the read-only captured-clock view."""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import os

import pytest

from n_crash import captured_clock_comparison as captured
from n_crash.feed_rounds import LIVE
from n_crash.storage import connect, initialize


DATES = date(2026, 12, 10), date(2026, 12, 11)
NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def add_session(db, session, first_start, round_times):
    def stamp(dt):
        return dt.isoformat(timespec="microseconds")

    last_capture = max(instant for instant, _ in round_times) + timedelta(minutes=1)
    db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,?,'complete')",
               (session, stamp(first_start), stamp(last_capture)))
    db.execute("INSERT INTO connections VALUES (?,'socket',NULL,'local-control',?,?)",
               (session, stamp(first_start), stamp(last_capture)))
    for index, (instant, score) in enumerate(round_times, 1):
        identifier = session * 100 + index
        start = stamp(instant)
        crash = stamp(instant + timedelta(seconds=2))
        received = stamp(instant + timedelta(seconds=3))
        key = f"feed-{identifier}"
        db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                      VALUES (?,?,?,?,?,?,?)""", (session, key, start, start, crash, score, LIVE))
        message = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                                VALUES (?,'socket',?,?,'incoming','json')""", (session, index, received)).lastrowid
        db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json','OnCrash',?)",
                   (message, json.dumps({"arguments": [{"l": identifier, "f": score}]})))
        db.execute("INSERT INTO round_events VALUES (?,?,?)", (session, key, message))


def test_compare_reads_only_later_outcomes_and_uses_half_open_windows(tmp_path, monkeypatch):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    primary = datetime(2026, 11, 28, 8, tzinfo=timezone.utc)
    replication = primary + timedelta(days=1)
    a, b = (datetime(day.year, day.month, day.day, 3, tzinfo=timezone.utc) for day in DATES)
    with closing(connect(path)) as db, db:
        add_session(db, 1, primary, [(primary, 500), (primary + timedelta(minutes=1), 600)])
        add_session(db, 2, replication, [(replication, 700), (replication + timedelta(minutes=1), 800),
                                         (a + timedelta(minutes=1), 900)])
        add_session(db, 3, a - timedelta(minutes=1), [(a - timedelta(microseconds=1), 50),
                                                       (a + timedelta(minutes=2), 1.25),
                                                       (a + timedelta(hours=1), 55)])
        add_session(db, 4, b, [(b, 4), (b + timedelta(minutes=59, seconds=59, microseconds=999999), 5),
                               (b + timedelta(hours=1), 88)])
    monkeypatch.setattr(captured, "RESERVED", 2)
    original = captured.scan
    calls = []

    def trace(*args, **kwargs):
        calls.append(kwargs.get("outcomes_after"))
        return original(*args, **kwargs)

    monkeypatch.setattr(captured, "scan", trace)
    result = captured.compare_captured_dates(path, *DATES, 360, 420, now=NOW)
    assert calls[0] is None and calls[1:] == [calls[1]] * 2 and calls[1] is not None
    left, right = result["windows"]
    assert left["start"] == "2026-12-10T06:00:00+03:00"
    assert left["end_exclusive"] == "2026-12-10T07:00:00+03:00"
    assert (left["statistics"]["valid"], right["statistics"]["valid"]) == (1, 2)
    assert (left["statistics"]["median"], right["statistics"]["median"]) == (1.25, 4.5)
    assert result["rate_differences"][">2×"] == 1
    assert "wilson_95_iid_reference" not in right["statistics"]["rates"][">2×"]


def test_insufficient_reserve_never_requests_score_projection(tmp_path, monkeypatch):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    original = captured.scan

    def trace(*args, **kwargs):
        assert kwargs.get("outcomes_after") is None
        return original(*args, **kwargs)

    monkeypatch.setattr(captured, "scan", trace)
    with pytest.raises(ValueError, match="primary reserve cannot be bounded"):
        captured.compare_captured_dates(path, *DATES, 360, 420, now=NOW)


def test_requested_windows_and_populated_control_on_real_capture():
    path = os.environ.get("N_CRASH_TIME_TEST_DATABASE")
    if not path:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE to verify the real captured windows.")
    requested = captured.compare_captured_dates(path, *DATES, 360, 420, now=NOW)
    control = captured.compare_captured_dates(path, *DATES, 780, 840, now=NOW)
    with closing(connect(path, read_only=True)) as db:
        for day, empty, sample in zip(DATES, requested["windows"], control["windows"], strict=True):
            limits = (f"{day}T03:00:00", f"{day}T04:00:00")
            n = db.execute("""SELECT count(*) FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
                              WHERE s.source='live' AND r.started>=? AND r.started<?""", limits).fetchone()[0]
            assert empty["statistics"]["valid"] == n == 0
            assert not empty["statistics"]["rates"]
            earlier, later = f"{day}T10:00:00", f"{day}T11:00:00"
            raw = db.execute("""SELECT count(*),sum(r.multiplier>2)
                                FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
                                WHERE s.source='live' AND r.evidence=? AND r.crashed IS NOT NULL
                                AND r.multiplier IS NOT NULL AND r.started>=? AND r.started<?""",
                             (LIVE, earlier, later)).fetchone()
            assert raw[0] > 0 and sample["statistics"]["valid"] > 0
            assert sample["statistics"]["valid"] <= raw[0]
            assert sample["statistics"]["rates"][">2×"]["count"] <= raw[1]
            assert 0 < sample["occupied_minutes"] <= 60


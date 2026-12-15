"""Exact ID acceptance on original read-only capture records."""

from contextlib import closing
from datetime import date, datetime
import json
import os

import pytest

from n_crash.istanbul import ISTANBUL
from n_crash.round_comparison import STOP, capture
from n_crash.round_id_history import identifiers, lookup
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


FIRST_ID = expected.get("first_id", "feed-81000001")
SECOND_ID = expected.get("second_id", "feed-82000002")
REPEATED_ID = expected.get("repeated_id")
STOP_ONLY = expected.get("stop_only")
AS_OF = "2026-12-12T00:00:00+00:00"


@pytest.fixture
def real_capture():
    if not expected:
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings.")
    if not (path := os.environ.get("N_CRASH_TIME_TEST_DATABASE")):
        pytest.skip("Set N_CRASH_TIME_TEST_DATABASE to the existing read-only capture.")
    return path


def test_multiple_original_ids_exact_score_lookup_and_pagination(real_capture):
    query = expected["lookup_query"]
    page = lookup(real_capture, query, limit=1, as_of=AS_OF)
    assert page["total"] == 2 and page["next"] == 1
    assert page["rows"][0]["round_id"] == FIRST_ID
    assert [info["records"] for info in page["ids"]] == [1, 1, 0, 0]
    following = lookup(real_capture, query, offset=1, limit=1, as_of=page["as_of"])
    assert following["rows"][0]["round_id"] == SECOND_ID and following["next"] is None
    with closing(connect(real_capture, read_only=True)) as db:
        for result in (page, following):
            row, = result["rows"]
            stored = db.execute("""SELECT started,crashed,multiplier FROM rounds
                                   WHERE session_id=? AND round_id=?""",
                                (row["session_id"], row["round_id"])).fetchone()
            assert tuple(stored) == (row["start_original"], row["stop_original"], row["multiplier"])
            for clock, source in (("start", stored["started"]), ("stop", stored["crashed"])):
                assert datetime.fromisoformat(row[clock]) == datetime.fromisoformat(source).astimezone(ISTANBUL)
            assert row["date"] == row["start"][:10]
    assert page["rows"][0]["start"] == expected["round_id_history_12"]
    assert page["rows"][0]["stop"] == expected["round_id_history_11"]
    assert page["rows"][0]["multiplier"] == expected["round_id_history_10"]


def test_duplicate_capture_remains_separate_without_inventing_its_date(real_capture):
    result = lookup(real_capture, REPEATED_ID, as_of=AS_OF)
    assert result["ids"] == [{"round_id": REPEATED_ID, "records": 2, "dates": ["2026-11-26"]}]
    assert [(r["session_id"], r["multiplier"]) for r in result["rows"]] == [(expected["round_id_history_09"], expected["round_id_history_07"]), (expected["round_id_history_08"], expected["round_id_history_07"])]
    timed, history = result["rows"]
    assert timed["start"].endswith(expected["round_id_history_06"])
    assert history["date"] is history["start"] is history["stop"] is None
    assert history["evidence"] == "Game feed registration history"
    day = date(2026, 11, 26)
    filtered = lookup(real_capture, REPEATED_ID, day, day, as_of=AS_OF)
    assert filtered["rows"] == [timed]
    assert filtered["ids"][0]["records"] == 1


def test_dates_missing_start_and_ordering_against_recorded_ids(real_capture):
    ids = ",".join((FIRST_ID, SECOND_ID, STOP_ONLY))
    day = date(2026, 12, 10)
    result = lookup(real_capture, ids, day, day, as_of=AS_OF)
    assert [row["round_id"] for row in result["rows"]] == [FIRST_ID]
    assert [info["records"] for info in result["ids"]] == [1, 0, 0]
    for order, ordered_ids in (
        ("id", [STOP_ONLY, FIRST_ID, SECOND_ID]),
        ("newest", [SECOND_ID, FIRST_ID, STOP_ONLY]),
        ("date", [STOP_ONLY, FIRST_ID, SECOND_ID]),
        ("time", [FIRST_ID, SECOND_ID, STOP_ONLY]),
    ):
        result = lookup(real_capture, ids, order=order, as_of=AS_OF)
        assert [row["round_id"] for row in result["rows"]] == ordered_ids
    results = lookup(real_capture, ids, order="score", as_of=AS_OF)["rows"]
    assert [row["multiplier"] for row in results] == sorted((row["multiplier"] for row in results), reverse=True)
    row = next(row for row in results if row["round_id"] == STOP_ONLY)
    assert row["date_basis"] == "Stop event" and row["start"] is None
    assert row["date"] == "2026-11-19" and row["stop"] == expected["round_id_history_05"]


def test_protected_id_cannot_be_read_and_no_verified_cross_date_repeat_in_capture(real_capture):
    with capture(real_capture, AS_OF) as db:
        db.protect(db.as_of)
        assert db.frontier is not None
        # Check metadata only. Never select a protected multiplier to construct a test.
        blocked = db.db.execute("""
            SELECT r.round_id FROM rounds r
            WHERE r.session_id IN (SELECT value FROM json_each(?))
              AND receipt_instant(r.started)>=? AND receipt_instant(r.started)<=?
              AND (SELECT count(*) FROM rounds x WHERE x.round_id=r.round_id)=1 LIMIT 1
        """, (json.dumps(db.sessions), STOP, db.frontier)).fetchone()[0]
        repeated_date = db.db.execute("""
            SELECT r.round_id
            FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
            WHERE s.source='live' AND (
              (receipt_instant(s.started)<? AND receipt_instant(r.first_seen)<? AND
               receipt_instant(coalesce(r.started,r.crashed))<?)
              OR (receipt_instant(s.started)>? AND receipt_instant(r.first_seen)>? AND
                  receipt_instant(coalesce(r.started,r.crashed))>?))
              AND receipt_instant(r.first_seen)<?
            GROUP BY r.round_id
            HAVING count(DISTINCT date(coalesce(r.started,r.crashed),'+3 hours'))>1
            LIMIT 1
        """, (STOP, STOP, STOP, db.frontier, db.frontier, db.frontier, db.as_of)).fetchone()
        assert repeated_date is None
    assert lookup(real_capture, blocked, as_of=AS_OF)["total"] == 0


def test_id_syntax_is_literal():
    assert identifiers("81000001, feed-81000001; 82000002") == ("feed-81000001", "feed-82000002")
    for invalid in ("", "81000*", "feed-081000001", "-1", str(2**53)):
        with pytest.raises(ValueError):
            identifiers(invalid)

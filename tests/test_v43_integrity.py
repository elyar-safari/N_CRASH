from contextlib import closing
import sqlite3
from uuid import uuid4

import pytest

from n_crash import occurrences, tab_capture
from n_crash.analysis import forecast_for_db
from n_crash.browser_pairing import MemoryPairing
from n_crash.capture_delivery import summary
from n_crash.feed_rounds import server_time
from n_crash.formula_performance import compare_recent_forecasts, chart_rounds
from n_crash.live_formula_models import LiveModels
from n_crash.research_data import Round, fingerprint, microseconds, utc_text
from n_crash.storage import TARGET, connect, initialize
from n_crash.tab_capture import TabCapture
from test_browser_pairing import connect_browser, relay, wait_for


BASE = 1795705200000
OPEN = {"kind": "open", "connection": "feed", "frame": "root", "alreadyOpen": True}


def event(sequence, phase, provider=42, timestamp=None, score=None, connection="feed"):
    payload = {"target": phase, "l": provider}
    if timestamp is not None:
        payload["ts"] = timestamp
    if score is not None:
        payload["f"] = score
    return dict(kind="message", connection=connection, seq=sequence, direction="incoming", summary=[payload])


def envelope(first, events, *, ack=0, through=None):
    numbered = [dict(seq=i, event=item) for i, item in enumerate(events, first)]
    return dict(version=2, ack=ack, through=through if through is not None else first + len(events) - 1,
                events=numbered)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    return path


def test_reused_id_across_sessions_and_dates_scores_once_per_occurrence(database, monkeypatch):
    now = BASE
    monkeypatch.setattr(tab_capture, "utc", lambda: server_time(now))
    with closing(connect(database)) as db:
        capture = TabCapture(db, lambda _: None)
        ids = []
        for day, score in ((0, 1.94), (1, 7.23)):
            now = BASE + day * 86_400_000
            session_start = now
            capture.begin(TARGET)
            capture.batch([OPEN, event(1, "OnStage", timestamp=now)])
            occurrence = occurrences.occurrence(db, capture.session, "feed", "feed-42")["id"]
            ids.append(occurrence)
            with db:
                occurrences.save_prediction(db, "p" + str(day), occurrence, server_time(now + 1),
                                            server_time(now), "formula", "test", "1", "median", "a" * 64, 1.94)
            now += 3000
            capture.batch([event(2, "OnStart", timestamp=session_start + 1000),
                           event(3, "OnCrash", timestamp=session_start + 2000, score=score),
                           event(4, "OnCrash", timestamp=session_start + 2000, score=score)])
            assert occurrences.verdict(db, "p" + str(day), now * 1000)["actual"] == score
            capture.finish()
        assert len(set(ids)) == 2
        assert [r[0] for r in db.execute("SELECT actual FROM prediction_scores ORDER BY prediction_id")] == [1.94, 7.23]
        assert db.execute("SELECT count(*) FROM round_occurrence_evidence WHERE disposition='duplicate'").fetchone()[0] == 2
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("UPDATE predictions SET value='3' WHERE id='p0'")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("INSERT OR REPLACE INTO prediction_scores SELECT * FROM prediction_scores WHERE prediction_id='p0'")


def test_same_round_replay_conflict_and_later_cross_stream_result(database, monkeypatch):
    now = BASE
    monkeypatch.setattr(tab_capture, "utc", lambda: server_time(now))
    with closing(connect(database)) as db:
        capture = TabCapture(db, lambda _: None)
        capture.begin(TARGET)
        capture.batch([OPEN, event(1, "OnStage", timestamp=now)])
        first = occurrences.occurrence(db, capture.session, "feed", "feed-42")
        with db:
            occurrences.save_prediction(db, "original", first["id"], server_time(now + 1),
                                        server_time(now), "formula", "test", "1", "median", "f" * 64, 1.94)
        now += 4000
        alternate = dict(OPEN, connection="other")
        capture.batch([alternate, event(1, "OnStart", timestamp=BASE + 1000, connection="other"),
                       event(2, "OnCrash", timestamp=BASE + 2500, score=9., connection="other")])
        assert not db.execute("SELECT * FROM prediction_scores").fetchall()
        capture.batch([event(2, "OnCrash", timestamp=BASE + 2500, score=9.),
                       event(3, "OnStart", timestamp=BASE + 1000)])
        assert db.execute("SELECT count(*) FROM prediction_scores").fetchone()[0] == 1
        second = occurrences.occurrence(db, capture.session, "other", "feed-42")
        bound = [db.execute("SELECT duplicate_of FROM round_occurrences WHERE id=?", (identity,)).fetchone()[0]
                 for identity in (first["id"], second["id"])]
        assert sum(item is not None for item in bound) == 1
        # Contradictory original crash evidence is retained but cannot supply an actual.
        capture.batch([event(4, "OnCrash", timestamp=BASE + 2500, score=8.)])
        assert occurrences.verdict(db, "original", now * 1000)["status"].startswith("Quarantined")
        assert db.execute("SELECT count(*) FROM round_occurrence_evidence WHERE disposition='quarantined'").fetchone()[0] == 1


@pytest.mark.parametrize("created_offset,expected", [(999, True), (1000, False), (1001, False)])
def test_strict_start_boundary_and_crash_replay(database, monkeypatch, created_offset, expected):
    now = BASE
    monkeypatch.setattr(tab_capture, "utc", lambda: server_time(now))
    with closing(connect(database)) as db:
        capture = TabCapture(db, lambda _: None)
        capture.begin(TARGET)
        capture.batch([OPEN, event(1, "OnStage", timestamp=now)])
        identity = occurrences.occurrence(db, capture.session, "feed", "feed-42")["id"]
        with db:
            occurrences.save_prediction(db, "a", identity, server_time(BASE + created_offset),
                                        server_time(BASE), "formula", "test", "1", "median", "a" * 64, 3.)
        now += 4000
        capture.batch([event(2, "OnCrash", timestamp=BASE + 3000, score=2.1)])
        assert db.execute("SELECT count(*) FROM prediction_scores").fetchone()[0] == 0
        capture.batch([event(3, "OnStart", timestamp=BASE + 1000),
                       event(4, "OnCrash", timestamp=BASE + 3000, score=2.1)])
        assert db.execute("SELECT count(*) FROM prediction_scores").fetchone()[0] == int(expected)
        assert occurrences.verdict(db, "a", now * 1000)["status"] == (
            "Scored · pre-start" if expected else "Late · excluded")


def test_cutoff_excludes_full_future_rows_and_late_registration(database, monkeypatch):
    now = BASE
    monkeypatch.setattr(tab_capture, "utc", lambda: server_time(now))
    with closing(connect(database)) as db:
        capture = TabCapture(db, lambda _: None)
        capture.begin(TARGET)
        capture.batch([OPEN, event(1, "OnStart", provider=7, timestamp=BASE - 3000),
                       event(2, "OnCrash", provider=7, timestamp=BASE - 2000, score=1.94)])
        cutoff = server_time(BASE + 10)

        def fit():
            receipt = {}
            result = forecast_for_db(db, 2, before_round=42, cutoff=cutoff, fit_receipt=receipt)
            return result, receipt

        expected = fit()
        assert expected[0]["estimated_multiplier"] == 1.94
        now = BASE + 10
        capture.batch([event(3, "OnStart", provider=8, timestamp=BASE - 900),
                       event(4, "OnCrash", provider=8, timestamp=BASE - 500, score=777.)])
        now += 1
        capture.batch([event(5, "OnStart", provider=9, timestamp=BASE + 1),
                       dict(event(6, "OnRegistration"), summary=[{"target": "OnRegistration",
                                                                  "fs": [{"l": 9, "f": 555.}]}])])
        assert fit() == expected
        safe = Round("feed-7", 1, 2, 3, 1.94, 1)
        future = Round("feed-8", 5, 6, 10, 777., 1)
        rows = {row.identifier: row for row in (safe, future)}
        order = [(row.start, row.identifier) for row in rows.values()]
        selected = LiveModels.context(rows, order, 10)
        assert selected == (safe,)
        replacement = Round("feed-8", 4, 9, 10, 999., 2)
        assert fingerprint(LiveModels.context({**rows, future.identifier: replacement}, order, 10)) == fingerprint(selected)
        for mutated in (Round(safe.identifier, 0, 2, 3, 1.94, 1),
                        Round(safe.identifier, 1, 1, 3, 1.94, 1),
                        Round(safe.identifier, 1, 2, 4, 1.94, 1),
                        Round(safe.identifier, 1, 2, 3, 1.95, 1),
                        Round(safe.identifier, 1, 2, 3, 1.94, 2)):
            assert fingerprint((mutated,)) != fingerprint(selected)


def test_chart_and_performance_never_pair_reused_id_by_value():
    entries = [{"round_id": "feed-42", "occurrence_id": key, "verified_start_us": when, "session_id": session,
                "formulas": {"historical": {"value": estimate}}, "actual": score, "status": "Scored · pre-start"}
               for key, when, session, estimate, score in (("one", 10, 1, 1.94, 3.), ("two", 20, 2, 5., 3.))]
    performance = compare_recent_forecasts(entries, {})
    assert performance["rounds"] == 2
    plotted = chart_rounds([("feed-42", 3., (1, 10)), ("feed-42", 3., (2, 20)), ("feed-42", 3., (3, 30))],
                           performance["pairs"]["historical"])
    assert [p.estimate for p in plotted] == [1.94, 5., None]


def publish_start(browser, **kwargs):
    assert browser.post("/start", {"url": TARGET, "deliveryVersion": 2, **kwargs}) == 204


def test_signed_burst_overflow_lost_ack_conflict_and_out_of_order(database):
    with relay(database, MemoryPairing()) as (controls, ready):
        browser = connect_browser(ready, MemoryPairing())
        publish_start(browser)
        events = [OPEN] + [event(i, "OnCrash", provider=1000 + i, timestamp=BASE + i, score=2.) for i in range(1, 513)]
        first = envelope(1, events[:100])
        assert browser.post("/events", first) == 204  # Simulate a response lost after SQLite commits.
        assert browser.post("/events", first) == 204
        assert browser.post("/events", envelope(201, events[200:300], ack=100)) == 204
        assert controls.ui_snapshot()[1].state == "incomplete"
        assert browser.post("/events", envelope(101, events[100:200], ack=100)) == 204
        assert controls.ui_snapshot()[1].state == "connected"
        for offset in (300, 400, 500):
            assert browser.post("/events", envelope(offset + 1, events[offset:offset + 100], ack=offset)) == 204
        # Five records generated after the bounded queue was full never reached the desktop.
        assert browser.post("/events", envelope(514, [], ack=513, through=518)) == 204
        changed = event(1, "OnCrash", provider=1001, timestamp=BASE + 1, score=3.)
        assert browser.post("/events", envelope(2, [changed], through=518)) == 204
        assert controls.ui_snapshot()[1].state == "incomplete"
        with closing(connect(database, read_only=True)) as db:
            data = summary(db, browser.stream)
            assert (data["accepted"], data["acknowledged"], data["missing"], data["unresolved"]) == (513, 513, 5, 0)
            assert db.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 512
            assert db.execute("SELECT count(*) FROM relay_delivery_anomalies WHERE reason='duplicate delivery'").fetchone()[0] == 100
            assert db.execute("SELECT count(*) FROM relay_delivery_anomalies WHERE reason='conflicting delivery'").fetchone()[0] == 1


def test_browser_and_desktop_restart_and_interrupted_round(database):
    store = MemoryPairing()
    with relay(database, store) as (controls, ready):
        browser = connect_browser(ready, store)
        publish_start(browser)
        first = envelope(1, [OPEN, event(1, "OnStart", timestamp=BASE)])
        assert browser.post("/events", first) == 204
        stream = browser.stream
        session = controls.ui_snapshot()[1].session
    with relay(database, store) as (controls, ready):
        wait_for(lambda: controls.ui_snapshot()[1].state == "reconnecting")
        assert browser.hello() == 200
        assert ready.empty()
        publish_start(browser, interrupted=True)
        assert controls.ui_snapshot()[1].session == session
        assert browser.post("/events", first) == 204
        assert browser.post("/events", envelope(3, [event(2, "OnCrash", timestamp=BASE + 500, score=2.4)], ack=2)) == 204
        assert controls.ui_snapshot()[1].state == "incomplete"
        publish_start(browser, interrupted=True, recoveryOnly=True)
        assert browser.post("/events", envelope(4, [], ack=3)) == 204
        status = controls.ui_snapshot()[1]
        assert (status.state, status.attachment) == ("reconnecting", "detached")
        assert browser.post("/stop", {"interrupted": True}) == 204
        browser.stream = uuid4().hex
        publish_start(browser, interrupted=True)
        assert browser.post("/events", envelope(1, [OPEN, event(1, "OnCrash", timestamp=BASE + 500, score=2.4)])) == 204
        assert controls.ui_snapshot()[1].state == "incomplete"
        with closing(connect(database, read_only=True)) as db:
            assert summary(db, stream)["received"] == 3
            assert db.execute("SELECT count(*) FROM rounds WHERE round_id='feed-42'").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 3
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_unknown_socket_receipt_is_unresolved_until_replayed_with_topology(database):
    store = MemoryPairing()
    with relay(database, store) as (controls, ready):
        browser = connect_browser(ready, store)
        publish_start(browser)
        crash = event(1, "OnCrash", timestamp=BASE, score=2.)
        assert browser.post("/events", envelope(2, [crash])) == 204
        assert controls.ui_snapshot()[1].state == "incomplete"
        reordered = envelope(1, [OPEN, crash])
        reordered["events"].reverse()
        assert browser.post("/events", reordered) == 204
        assert controls.ui_snapshot()[1].state == "connected"
        with closing(connect(database, read_only=True)) as db:
            assert summary(db, browser.stream)["unresolved"] == 0
            assert db.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 1



def test_same_socket_reused_id_preserves_both_occurrences(database, monkeypatch):
    now = BASE
    monkeypatch.setattr(tab_capture, "utc", lambda: server_time(now))
    with closing(connect(database)) as db:
        capture = TabCapture(db, lambda _: None)
        capture.begin(TARGET)
        capture.batch([OPEN])
        for index, score in enumerate((1.9, 7.1)):
            start = BASE + index * 86_400_000
            now = start + 3000
            capture.batch([event(index * 3 + 1, "OnStage", timestamp=start - 2000),
                           event(index * 3 + 2, "OnStart", timestamp=start),
                           event(index * 3 + 3, "OnCrash", timestamp=start + 1000, score=score)])
        dates = db.execute("""SELECT start_ms,crash_ms,score,quarantined FROM round_occurrences
            WHERE provider_id='feed-42' ORDER BY start_ms""").fetchall()
        assert [tuple(row) for row in dates] == [
            (BASE, BASE + 1000, 1.9, 0), (BASE + 86_400_000, BASE + 86_401_000, 7.1, 0)]
        assert db.execute("SELECT multiplier FROM rounds WHERE round_id='feed-42'").fetchone()[0] == 1.9


def test_additive_migration_preserves_existing_scientific_records(database):
    with closing(connect(database)) as db, db:
        db.execute("DROP VIEW capture_rounds")
        for table in ("relay_delivery_anomalies", "relay_deliveries", "relay_streams", "prediction_scores",
                      "predictions", "round_occurrence_evidence", "round_occurrences"):
            db.execute(f"DROP TABLE {table}")
        db.execute("PRAGMA user_version=13")
        db.execute("INSERT INTO capture_sessions VALUES(1,'live',?,?,'stopped')",
                   (server_time(BASE), server_time(BASE + 1000)))
        db.execute("""INSERT INTO round_forecasts(session_id,round_id,created,threshold,probability,
            method,trained_rounds,estimated_multiplier,actual) VALUES(1,'feed-42',?,2,.4,'Historical baseline',99,1.94,7.8)""",
                   (server_time(BASE),))
        db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,multiplier,evidence)
            VALUES(1,'feed-42',?,7.8,'Game feed crash result')""", (server_time(BASE),))
        db.execute("INSERT INTO research_runs VALUES ('archive','created','hash','cutoff','old','{}','{}','digest')")
        sql = ["SELECT * FROM capture_sessions", "SELECT * FROM rounds", "SELECT * FROM round_forecasts",
               "SELECT * FROM research_runs"]
        before = [[tuple(row) for row in db.execute(stmt)] for stmt in sql]
    initialize(database)
    copies = list((database.parent / "backups").glob("*-before-v15-*.sqlite3"))
    assert len(copies) == 1
    for file, version in ((database, 15), (copies[0], 13)):
        with closing(connect(file, read_only=True)) as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == version
            assert [[tuple(row) for row in db.execute(stmt)] for stmt in sql] == before
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
    with closing(connect(database, read_only=True)) as db:
        assert db.execute("SELECT count(*) FROM round_occurrences").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM predictions").fetchone()[0] == 0



def test_model_cache_invalidates_when_a_full_row_changes(database):
    from types import SimpleNamespace

    from n_crash.live_formula_models import SOURCE_VERSIONS

    old = Round("feed-42", 10, 20, 25, 1.94, 1)
    changed = Round("feed-42", 10, 20, 26, 1.94, 2)
    models = LiveModels(database)
    try:
        models.bank = SimpleNamespace(fit_context=(old,))
        models.bindings = (None,) * len(SOURCE_VERSIONS)
        models.last_revision = 1
        with closing(connect(database, read_only=True)) as db:
            models.refresh(db, {old.identifier: old}, [(old.start, old.identifier)], 1, 50)
            assert models.bank is not None
            models.refresh(db, {changed.identifier: changed}, [(changed.start, changed.identifier)], 2, 50)
            assert models.bank is None
        assert models.estimate({changed.identifier: changed}, [(changed.start, changed.identifier)], 50, 2) == ({}, None)
    finally:
        models.close()


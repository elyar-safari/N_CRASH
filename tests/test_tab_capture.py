import json
import os
from contextlib import closing
from queue import Queue
from threading import Event, Thread

import pytest

from n_crash.storage import TARGET, connect, initialize
from n_crash.tab_capture import game_url, protocol_summary, serve_tab

from relay_client import RelayClient


def test_tab_scope_and_projection():
    assert game_url(TARGET + "?token=ignored") == TARGET
    assert game_url("https://ca.1xbet.com/tr/account") is None
    assert game_url("https://ca.1xbet.com.example/tr/games/crash") is None
    body = {"target": "OnBets", "bid": 1, "n": True, "q": ["private"]}
    assert json.loads(protocol_summary([body]).rstrip("\x1e")) == {
        "type": 1, "target": "OnBets", "arguments": [{"bid": 1}]
    }


@pytest.mark.skipif(os.getenv("N_CRASH_CHROME_TEST") != "1",
                    reason="Enable the local Chrome integration explicitly")
def test_tab_relay_preserves_scope_and_projects_events(tmp_path):
    path = tmp_path / "tab.sqlite3"
    initialize(path)
    stop = Event()
    pairing = Queue()
    status = []
    worker = Thread(target=serve_tab, args=(path, stop, status.append, pairing.put), daemon=True)
    worker.start()
    port, token = pairing.get(timeout=3).split(":")

    browser = RelayClient(port)

    try:
        assert browser.send("/start", b"[]", {"Authorization": "Bearer wrong"})[0] == 403
        assert browser.send("/start", b"", {}, origin="https://example.com")[0] == 403
        assert browser.enroll(token) == 200
        assert browser.hello() == 200
        post = browser.post
        assert post("/start", {"url": "https://ca.1xbet.com/tr/account"}) == 400
        assert post("/events", []) == 409
        assert post("/start", {"url": TARGET + "?token=tab-secret"}) == 204
        assert post("/start", {"url": TARGET}, stream="b" * 32) == 409
        message = {"kind": "message", "connection": "socket", "seq": 1, "direction": "incoming",
                   "summary": [{"target": "OnBets", "bid": 214, "n": 17, "username": "player-secret",
                                "q": [{"u": 1234}]}, {"target": "OnProfits", "win": 200}]}
        assert post("/events", [
            {"kind": "frame", "frame": "child", "parent": "root",
             "url": "https://frames.example/game?token=frame-secret"},
            {"kind": "open", "frame": "child", "connection": "socket",
             "url": "wss://games.example/account-secret?token=socket-secret"},
            message, message,
            {**message, "seq": 2, "direction": "outgoing"},
        ]) == 204
        assert post("/stop", None) == 204
        assert post("/events", []) == 409
    finally:
        stop.set()
        worker.join(timeout=4)

    assert not worker.is_alive()
    with closing(connect(path)) as db:
        assert db.execute("SELECT status FROM capture_sessions").fetchone()[0] == "stopped"
        urls = [row[0] for row in db.execute("SELECT url FROM frames ORDER BY rowid")]
        assert urls == [TARGET, "https://frames.example"]
        endpoint = db.execute("SELECT url,closed FROM connections").fetchone()
        assert endpoint["url"] == "wss://games.example" and endpoint["closed"]
        assert db.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 2
        bodies = [json.loads(row[0]) for row in db.execute(
            "SELECT body FROM parsed_events WHERE protocol='signalr-json' ORDER BY ordinal")]
        assert bodies == [
            {"target": "OnBets", "type": 1, "arguments": [{"bid": 214, "n": 17}]},
            {"target": "OnProfits", "type": 1, "arguments": []},
        ]

def test_history_ingestion_deduplicates_delivery_and_keeps_timing_unknown(tmp_path):
    from n_crash.analysis import completed, summarize
    from n_crash.tab_capture import TabCapture

    path = tmp_path / "history.sqlite3"
    initialize(path)
    with closing(connect(path)) as db:
        recorder = TabCapture(db, lambda _: None)
        assert recorder.begin(TARGET) == 204
        assert recorder.history([{"id": "invalid", "multiplier": float("nan")}]) == 400
        records = [{"id": "first", "multiplier": 1.0}, {"id": "second", "multiplier": 1.0}]
        assert recorder.history(records) == 204
        assert recorder.history(records) == 204
        pages = completed(db, recorder.session, "2000-01-01T00:00:00+00:00")
        assert [row["round_id"] for row in pages] == ["history-first", "history-second"]
        assert all(row["started"] is None and row["crashed"] is None for row in pages)
        assert summarize(pages, 2)["round_pairs_without_timing"] == 1
        assert completed(db, recorder.session, include_screen=False) == []

def test_relay_records_arrival_timing_once_per_message(tmp_path):
    from time import time_ns
    from n_crash.tab_capture import TabCapture

    path = tmp_path / "arrival.sqlite3"
    initialize(path)
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None)
        assert capture.begin(TARGET) == 204
        socket = {"kind": "open", "frame": "root", "connection": "s", "url": "wss://fixture.example"}
        message = {"kind": "message", "connection": "s", "seq": 1, "direction": "incoming",
                   "summary": [], "browserNs": 12_500_000, "observedMs": time_ns() // 1_000_000}
        legacy = {key: value for key, value in message.items() if key not in ("browserNs", "observedMs")}
        legacy["seq"] = 2
        assert capture.batch([socket, message, message, legacy]) == 204
        rows = db.execute("SELECT * FROM message_arrival ORDER BY message_id").fetchall()
        assert len(rows) == 2
        assert rows[0]["clock_id"] == rows[1]["clock_id"]
        assert 0 < rows[0]["monotonic_ns"] <= rows[1]["monotonic_ns"]
        assert rows[0]["browser_monotonic_ns"] == 12_500_000
        assert rows[0]["relay_delay_ms"] >= 0
        assert rows[1]["browser_monotonic_ns"] is None and rows[1]["relay_delay_ms"] is None


def test_forecast_is_saved_on_stage_and_skips_round_started_in_same_batch(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from hashlib import sha256
    from n_crash.forecast_records import read_forecast_records
    from n_crash.model_provenance import legacy_fit_id
    from n_crash.research import read_run
    from n_crash.tab_capture import TabCapture

    from n_crash import tab_capture
    from n_crash.research_data import microseconds, utc_text

    clock = microseconds(datetime.now(timezone.utc).isoformat())
    def tick():
        nonlocal clock
        clock += 1
        return utc_text(clock)

    monkeypatch.setattr(tab_capture, "utc", tick)
    path = tmp_path / "staged-forecast.sqlite3"
    initialize(path)
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None, forecast_threshold=lambda: 2)
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "frame": "root", "connection": "socket",
                               "url": "wss://fixture.example"}]) == 204

        def message(seq, name, **fields):
            return dict(kind="message", connection="socket", seq=seq, direction="incoming",
                        summary=[dict(target=name, **fields)])

        assert capture.batch([
            message(1, "OnRegistration", fs=[dict(l=10, f=3.0), dict(l=12, f=1.0)]),
            message(2, "OnStage", l=11),
        ]) == 204
        forecast = db.execute("SELECT * FROM round_forecasts").fetchone()
        assert forecast["round_id"] == "feed-11" and forecast["trained_rounds"] == 1
        identifier = legacy_fit_id(forecast["session_id"], "feed-11")
        receipt = read_run(path, identifier)
        assert receipt["fit_provenance"]["fitted_inputs"]["training_sha256"] == sha256(b"[[10,3.0]]").hexdigest()
        assert receipt["created"] == forecast["created"]
        fitted = receipt["fit"]
        for hits, key in (("threshold_hits", "probability"), ("over_five_hits", "over_five_probability")):
            reconstructed = (fitted[hits] + fitted["frequency_strength"] * fitted["frequency_prior"]) / (
                fitted["count"] + fitted["frequency_strength"])
            assert reconstructed == forecast[key]
        assert fitted["point"]["median"] == forecast["estimated_multiplier"]
        assert next(read_forecast_records(path, versions=(), include_legacy=True))["provenance"]["fit_record"] == identifier
        assert forecast["probability"] == pytest.approx(2 / 3) and not forecast["start_seen"]
        assert forecast["over_five_probability"] == forecast["over_five_baseline"] == pytest.approx(1 / 3)
        assert forecast["streak_pattern"] is None and not forecast["streak_probability_used"]
        started = clock // 1000 + 3000
        clock += 5_000_000
        assert capture.batch([message(3, "OnStart", l=11, ts=started),
                              message(4, "OnCrash", l=11, ts=started + 1000, f=2.25)]) == 204
        forecast = db.execute("SELECT * FROM round_forecasts").fetchone()
        assert forecast["started"] is None and forecast["actual"] is None
        scored = db.execute("SELECT * FROM prediction_scores").fetchone()
        assert scored["prediction_id"] == receipt["prediction_id"] and scored["actual"] == 2.25
        assert forecast["estimated_multiplier"] == 3.0
        assert forecast["over_five_probability"] == pytest.approx(1 / 3)
        assert capture.batch([message(5, "OnStage", l=13),
                              message(6, "OnStart", l=13, ts=started + 5000)]) == 204
        assert db.execute("SELECT count(*) FROM round_forecasts").fetchone()[0] == 1


def use_ticking_receipt_clock(monkeypatch):
    from datetime import datetime, timezone

    from n_crash import tab_capture
    from n_crash.research_data import microseconds, utc_text

    clock = microseconds(datetime.now(timezone.utc).isoformat())

    def tick():
        nonlocal clock
        clock += 1
        return utc_text(clock)

    monkeypatch.setattr(tab_capture, "utc", tick)


def test_stage_forecast_uses_only_completed_feed_activity(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from n_crash.tab_capture import TabCapture

    use_ticking_receipt_clock(monkeypatch)
    path = tmp_path / "feed-context.sqlite3"
    initialize(path)
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None, forecast_threshold=lambda: 2)
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "frame": "root", "connection": "socket",
                               "url": "wss://fixture.example"}]) == 204
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        phases = [
            dict(target="OnStage", l=100, ts=now - 14000),
            dict(target="OnBets", n=8, bid=24),
            dict(target="OnStart", l=100, ts=now - 6000),
            dict(target="OnBets", n=9999, bid=9999),
            dict(target="OnCashouts"), dict(target="OnProfits"),
            dict(target="OnCrash", l=100, ts=now - 3000, f=1.7),
            dict(target="OnStage", l=102, ts=now - 750),
            dict(target="OnBets", n=700, bid=1000),
        ]
        assert capture.batch([
            dict(kind="message", connection="socket", seq=1, direction="incoming", summary=phases),
        ]) == 204
        row = db.execute("SELECT round_id,feed_context FROM round_forecasts").fetchone()
        assert row["round_id"] == "feed-102"
        features = json.loads(row["feed_context"])
        assert features["previous_n"] == 3
        assert features["previous_bid"] == 4
        assert features["previous_bet_updates"] == features["previous_cashout_updates"] == 1
        assert features["previous_profit_updates"] == 1
        assert features["crash_to_stage"] == 9


def test_registration_recovers_result_for_a_round_that_was_already_started(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from n_crash.feed_rounds import HISTORY, LIVE
    from n_crash.tab_capture import TabCapture

    use_ticking_receipt_clock(monkeypatch)
    path = tmp_path / "recovered-round.sqlite3"
    initialize(path)
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None, forecast_threshold=lambda: 2)
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "frame": "root", "connection": "socket",
                               "url": "wss://fixture.example"}]) == 204

        def publish(seq, name, **fields):
            assert capture.batch([dict(
                kind="message", connection="socket", seq=seq, direction="incoming",
                summary=[dict(target=name, **fields)],
            )]) == 204

        publish(1, "OnRegistration", fs=[dict(l=10, f=2.1)])
        publish(2, "OnStage", l=11)
        started = int(datetime.now(timezone.utc).timestamp() * 1000) + 2000
        publish(3, "OnStart", l=11, ts=started)
        publish(4, "OnRegistration", fs=[dict(l=11, f=1.71)])
        publish(5, "OnRegistration", fs=[dict(l=11, f=2.0)])
        row = db.execute("SELECT * FROM rounds WHERE round_id='feed-11'").fetchone()
        assert row["evidence"] == HISTORY and row["multiplier"] == 1.71
        assert row["started"] and row["crashed"] is None
        forecast = db.execute("SELECT * FROM round_forecasts WHERE round_id='feed-11'").fetchone()
        assert forecast["actual"] is None and forecast["started"] is None
        assert db.execute("SELECT count(*) FROM prediction_scores").fetchone()[0] == 0
        publish(6, "OnCrash", l=11, f=1.71, ts=started + 1000)
        completed = db.execute("SELECT * FROM rounds WHERE round_id='feed-11'").fetchone()
        assert completed["evidence"] == LIVE and completed["crashed"]


def test_preround_forecast_saves_validated_streak_using_only_earlier_rounds(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from n_crash.feed_rounds import LIVE, store_round_event
    from n_crash.storage import save_message
    from n_crash.tab_capture import TabCapture

    use_ticking_receipt_clock(monkeypatch)
    path = tmp_path / "streak-forecast.sqlite3"
    initialize(path)
    with closing(connect(path)) as db:
        capture = TabCapture(db, lambda _: None, forecast_threshold=lambda: 2)
        assert capture.begin(TARGET) == 204
        assert capture.batch([{"kind": "open", "frame": "root", "connection": "socket",
                               "url": "wss://fixture.example"}]) == 204

        values = ((1.5, 1.5, 3.0, 6.0, 5.0, 2.0) * 180)[:-3]
        now = datetime.now(timezone.utc)
        start = now - timedelta(seconds=len(values) * 9 + 5)
        with db:
            for identifier, value in enumerate((*values, 90.0), 1):
                actual_id = identifier if identifier <= len(values) else 2001
                crashed = start + timedelta(seconds=2)
                db.execute(
                    """INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                       VALUES (?,?,?,?,?,?,?)""",
                    (capture.session, f"feed-{actual_id}", start.isoformat(), start.isoformat(),
                     crashed.isoformat(), value, LIVE),
                )
                fields = {"l": actual_id, "f": value, "ts": int(crashed.timestamp() * 1000)}
                received = (crashed + timedelta(milliseconds=200)).isoformat()
                message = save_message(db, capture.session, "socket", identifier + 10, received, "incoming",
                    json.dumps({"type": 1, "target": "OnCrash", "arguments": [fields]}))
                store_round_event(db, capture.session, message, received, "OnCrash", fields)
                start += timedelta(seconds=9)

        assert capture.batch([dict(kind="message", connection="socket", seq=1, direction="incoming",
                                   summary=[dict(target="OnStage", l=2000)])]) == 204
        row = db.execute("SELECT * FROM round_forecasts").fetchone()
        assert row["round_id"] == "feed-2000"
        assert row["trained_rounds"] == len(values)
        assert row["streak_pattern"] == "LA"
        assert row["streak_probability_used"]
        assert row["over_five_probability"] > 0.8

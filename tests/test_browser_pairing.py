from contextlib import closing, contextmanager
import json
from queue import Queue
import socket
import sys
from threading import Event, Thread
from time import sleep, time

import pytest

from n_crash.ai_assistant import delete_key, load_key
from n_crash.browser_pairing import MemoryPairing, WindowsPairing
from n_crash.capture_controls import CaptureControls
from n_crash.storage import TARGET, connect, initialize
from n_crash.tab_capture import serve_tab
from relay_client import ORIGIN, RelayClient


@contextmanager
def relay(path, store, diagnostic_path=None):
    stop = Event()
    ready = Queue()
    controls = CaptureControls()
    worker = Thread(target=serve_tab, args=(path, stop, lambda _: None, ready.put),
                    kwargs={"controls": controls, "pairing_store": store,
                            "diagnostic_path": diagnostic_path}, daemon=True)
    worker.start()
    try:
        yield controls, ready
    finally:
        stop.set()
        worker.join(timeout=5)
        assert not worker.is_alive()


def wait_for(predicate):
    for _ in range(200):
        if predicate():
            return
        sleep(.025)
    pytest.fail("The relay did not reach the expected state.")


def connect_browser(ready, store):
    port, code = ready.get(timeout=4).split(":")
    if not store.port:
        store.port = int(port)
    browser = RelayClient(port)
    assert browser.enroll(code) == 200
    assert browser.hello() == 200
    return browser


def deliver_round(browser):
    assert browser.post("/events", [
        {"kind": "open", "connection": "fixture", "frame": "root", "alreadyOpen": True},
        {"kind": "message", "connection": "fixture", "seq": 1, "direction": "incoming",
         "summary": [{"target": "OnCrash", "l": 42, "f": 1.52, "ts": 1794918578908}]}
    ]) == 204


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows Credential Manager.")
def test_persistent_relay_recovers_after_desktop_restart_without_another_code(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    store = WindowsPairing(path)
    try:
        with relay(path, store) as (controls, ready):
            port, code = ready.get(timeout=4).split(":")
            browser = RelayClient(port)
            assert browser.enroll(code) == 200
            assert browser.hello() == 200
            assert code not in load_key(store.target)
            assert browser.post("/start", {"url": TARGET}) == 204
            assert controls.connection_status()[0] != "connected"
            deliver_round(browser)
            assert controls.connection_status()[0] == "connected"
        with relay(path, WindowsPairing(path)) as (controls, ready):
            wait_for(lambda: controls.connection_status()[0] == "reconnecting")
            assert ready.empty()
            assert browser.post("/events", []) == 401
            assert browser.hello() == 200
            assert browser.post("/start", {"url": TARGET, "interrupted": True}) == 204
            deliver_round(browser)
        with closing(connect(path)) as db:
            assert db.execute("PRAGMA quick_check").fetchall()[0][0] == "ok"
            assert db.execute("SELECT count(*) FROM capture_sessions").fetchone()[0] == 2
            assert db.execute("SELECT count(*) FROM rounds WHERE round_id='feed-42'").fetchone()[0] == 1
            assert db.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 2
    finally:
        delete_key(store.target)


def test_pairing_expiration_revocation_signatures_and_single_capture(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    store = MemoryPairing()
    with relay(path, store) as (controls, ready):
        port, code = ready.get(timeout=4).split(":")
        browser = RelayClient(port)
        store.port = int(port)
        assert browser.enroll(code) == 200
        assert RelayClient(port).enroll(code) == 403
        assert browser.hello() == 200
        assert browser.post("/start", {"url": TARGET}) == 204
        assert browser.post("/start", {"url": TARGET}) == 204
        assert browser.post("/start", {"url": TARGET}, stream="a"*32) == 409
        assert browser.post("/events", [], stream="a"*32) == 409
        raw, headers = browser.signed("/events", [])
        assert browser.send("/events", raw, headers, origin="chrome-extension://"+"b"*32)[0] == 403
        assert browser.send("/events", b"[{}]", headers)[0] == 401
        assert browser.send("/events", raw, headers)[0] == 204
        assert browser.send("/events", raw, headers)[0] == 401
        assert browser.post("/events", [], stamp=str(int(time())-200)) == 401
        controls.revocation_requested.set()
        wait_for(lambda: controls.connection_status()[0] == "revoked")
        assert browser.hello() == 403
        assert not store.read()["key"]
        renewed = ""
        while not renewed:
            renewed = ready.get(timeout=2)
        _, renewed = renewed.split(":")
        replacement = RelayClient(port)
        assert replacement.enroll(renewed) == 200
        assert replacement.hello() == 200
    store.write({**store.read(), "expires": 1})
    with relay(path, store) as (controls, _):
        wait_for(lambda: controls.connection_status()[0] == "expired")
        assert replacement.hello() == 410
        assert replacement.post("/start", {"url": TARGET}) == 401
        assert store.read()["expires"] == 1


def test_heartbeat_timeout_and_resumption_records_a_collection_gap(tmp_path, monkeypatch):
    from n_crash import tab_capture
    monkeypatch.setattr(tab_capture, "HEARTBEAT_SECONDS", .3)
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    store = MemoryPairing()
    with relay(path, store) as (controls, ready):
        browser = connect_browser(ready, store)
        assert browser.post("/start", {"url": TARGET}) == 204
        deliver_round(browser)
        wait_for(lambda: controls.connection_status()[0] == "reconnecting")
        assert browser.post("/start", {"url": TARGET, "interrupted": True}) == 204
        deliver_round(browser)
        assert controls.connection_status()[0] == "incomplete"
    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM rounds WHERE round_id='feed-42'").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM capture_sessions").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM application_errors").fetchone()[0] > 0


def test_restart_finalizes_only_the_persisted_orphan_segment(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    store = MemoryPairing()
    with relay(path, store) as (_, ready):
        browser = connect_browser(ready, store)
    with closing(connect(path)) as db, db:
        other = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES ('live',?, 'observing')",
                           ("2026-11-20T00:00:00+00:00",)).lastrowid
        orphan = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES ('live',?, 'observing')",
                            ("2026-11-20T00:01:00+00:00",)).lastrowid
    store.write({**store.read(), "session": orphan})
    with relay(path, store) as (controls, _):
        wait_for(lambda: controls.connection_status()[0] == "reconnecting")
        assert store.read()["session"] is None
        assert browser.hello() == 200
        assert browser.post("/start", {"url": TARGET, "interrupted": True}) == 204
        deliver_round(browser)
    with closing(connect(path)) as db:
        statuses = {row["id"]: (row["status"], row["ended"]) for row in
                    db.execute("SELECT id,status,ended FROM capture_sessions")}
        assert statuses[other] == ("observing", None)
        assert statuses[orphan][0] == "interrupted" and statuses[orphan][1]
        assert db.execute("SELECT count(*) FROM rounds").fetchone()[0] == 1


def test_authenticated_tab_discovery_and_delayed_registration_do_not_change_pairing(tmp_path, monkeypatch):
    from n_crash import tab_capture
    monkeypatch.setattr(tab_capture, "HEARTBEAT_SECONDS", .75)
    database = tmp_path / "capture.sqlite3"
    diagnostics = tmp_path / "capture-transitions.jsonl"
    initialize(database)
    store = MemoryPairing()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        store.port = sock.getsockname()[1]
    browser = RelayClient(store.port)
    browser.key = bytes.fromhex("fe" * 32)
    store.write(dict(client=browser.client, key=browser.key.hex(), origin=ORIGIN,
                     expires=int(time()) + 60, auto=True))
    with relay(database, store, diagnostics) as (controls, ready):
        wait_for(lambda: controls.ui_snapshot()[1].state == "reconnecting")
        assert ready.empty()
        assert browser.hello() == 200
        assert browser.post("/waiting", {"tab": "missing", "attempt": 1}) == 204
        link = controls.ui_snapshot()[1]
        assert (link.state, link.pairing, link.extension, link.tab, link.attachment) == (
            "waiting_tab", "active", "online", "missing", "detached")
        assert link.session is None and link.last_seen and not link.last_heartbeat

        assert browser.post("/start", {"url": TARGET, "attempt": 1}) == 204
        link = controls.ui_snapshot()[1]
        assert (link.state, link.tab, link.attachment) == ("reconnecting", "eligible", "attaching")
        assert link.session and not link.last_heartbeat
        old_stream = browser.stream
        assert browser.post("/stop", {"reason": "attach_failed", "interrupted": True}) == 204
        link = controls.ui_snapshot()[1]
        assert (link.state, link.pairing, link.tab, link.attachment) == (
            "failed", "active", "attach_failed", "failed")

        browser.stream = "1" * 32
        assert browser.post("/start", {"url": TARGET, "attempt": 2}) == 204
        deliver_round(browser)
        link = controls.ui_snapshot()[1]
        assert (link.state, link.pairing, link.extension, link.tab, link.attachment) == (
            "connected", "active", "online", "eligible", "attached")
        assert link.last_heartbeat and link.session
        assert browser.post("/waiting", {"tab": "missing"}, stream=old_stream) == 409
        assert browser.post("/stop", {"reason": "navigation"}, stream=old_stream) == 409
        assert controls.ui_snapshot()[1] == link

        wait_for(lambda: controls.ui_snapshot()[1].state == "reconnecting")
        timed_out = controls.ui_snapshot()[1]
        assert (timed_out.pairing, timed_out.extension, timed_out.tab, timed_out.attachment) == (
            "active", "reconnecting", "unknown", "detached")
        assert timed_out.session is None and timed_out.last_heartbeat == link.last_heartbeat
        assert browser.post("/start", {"url": TARGET, "interrupted": True, "attempt": 3}) == 204
        deliver_round(browser)
        assert controls.ui_snapshot()[1].state == "incomplete"
        assert ready.empty()

    raw = diagnostics.read_text(encoding="utf-8")
    assert all(value not in raw for value in (browser.client, browser.key.hex(), ORIGIN, TARGET, "Authorization"))
    entries = list(map(json.loads, raw.splitlines()))
    assert len({row["correlation_id"] for row in entries}) == len({row["browser"] for row in entries}) == 1
    assert all(row["at"] and row["pairing"] == "active" for row in entries)
    assert {"tab_missing", "tab_registered", "attach_failed", "obsolete_standby_ignored", "obsolete_stop_ignored",
            "heartbeat_timeout", "heartbeat_verified", "relay_stopped"} <= {row["reason"] for row in entries}
    assert next(row for row in entries if row["reason"] == "heartbeat_timeout")["previous_session"] == link.session
    assert {row["reconnect_attempt"] for row in entries if row["reason"] == "tab_registered"} == {1, 2, 3}
    with closing(connect(database)) as db:
        assert db.execute("SELECT count(*) FROM rounds WHERE round_id='feed-42'").fetchone()[0] == 1

from contextlib import closing
import json
from threading import Event
from types import SimpleNamespace

import pytest

from n_crash import browser
from n_crash.diagnostics import OBSERVATION_DATABASE_RETRY, public_error_detail
from n_crash.gui import Window
from n_crash.reliability import ReliabilityRecorder
from n_crash.storage import connect, initialize, utc


def test_provider_page_missing_shows_waiting_instead_of_connected():
    badges, messages = [], []
    console = SimpleNamespace(chrome_controls=None, reliability=None, set_status=messages.append,
                              capture_badge=lambda name, state: badges.append((name, state)))
    Window.show_capture_status(console, "Google Chrome connected | HTTP 200")
    Window.show_capture_status(console, "Target displays a page-not-found screen. Waiting in Google Chrome.")
    assert badges == [("Capture connected", "live"), ("Provider page unavailable", "waiting")]
    assert messages[-1].endswith("Waiting in Google Chrome.")


@pytest.mark.parametrize("shutting_down", [False, True])
def test_cdp_observation_retries_a_real_sqlite_write_lock(tmp_path, monkeypatch, shutting_down):
    database = tmp_path / "capture.sqlite3"
    initialize(database)
    stop = Event()
    recorder = ReliabilityRecorder(database, tmp_path)
    status_messages = []
    console = SimpleNamespace(chrome_controls=None, reliability=recorder, set_status=status_messages.append)
    socket_events = {}
    page_events = {}
    url = "http://127.0.0.1/"
    monkeypatch.setattr(browser, "TARGET", url)

    class Frame:
        parent_frame = None

        def is_detached(self):
            return False

    frame = Frame()
    frame.url = url
    cdp = SimpleNamespace(on=socket_events.__setitem__,
                          send=lambda command: {"targetInfo": {"type": "page", "targetId": "local"}})
    page = SimpleNamespace(main_frame=frame, frames=[frame], on=page_events.__setitem__,
                           is_closed=lambda: False, goto=lambda *_args, **_options: SimpleNamespace(status=200),
                           get_by_text=lambda *_args, **_options: SimpleNamespace(count=lambda: 0))
    context = SimpleNamespace(pages=[page], new_cdp_session=lambda _page: cdp)
    published = []
    state = {"polls": 0}
    recovery_detail = "Observation database recovered after 1 write failure."

    with closing(connect(database)) as observer, closing(connect(database)) as blocker:
        with observer:
            session = observer.execute("INSERT INTO capture_sessions(source,started,status) VALUES (?,?,?)",
                                       ("live", utc(), "starting")).lastrowid
        observer.execute("PRAGMA busy_timeout=0")

        def collect(_milliseconds):
            state["polls"] += 1
            if state["polls"] == 1:
                blocker.execute("BEGIN IMMEDIATE")
                socket_events["Network.webSocketCreated"]({"requestId": "fixture-socket", "url": "ws://127.0.0.1/"})
                for number, value in ((101, 2.25), (102, 3.5)):
                    payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": number, "f": value}]})
                    socket_events["Network.webSocketFrameReceived"](
                        {"requestId": "fixture-socket", "response": {"opcode": 1, "payloadData": payload}})
                socket_events["Network.webSocketClosed"]({"requestId": "fixture-socket"})
                if shutting_down:
                    stop.set()
            elif not blocker.in_transaction and observer.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 2:
                stop.set()
            assert state["polls"] < 6

        def report(message):
            if message == OBSERVATION_DATABASE_RETRY:
                Window.show_capture_status(console, message)
                assert blocker.in_transaction and not observer.in_transaction
                assert observer.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 0
                assert not published
                blocker.rollback()

        page.wait_for_timeout = collect
        browser.capture_page(context, observer, session, stop, report, {"127.0.0.1"},
                             rounds_changed=lambda: published.append(True))
        rows = observer.execute("SELECT seq,direction FROM raw_messages ORDER BY seq").fetchall()
        assert [tuple(row) for row in rows] == [(1, "incoming"), (2, "incoming")]
        assert observer.execute("SELECT count(*) FROM ingress_normalization").fetchone()[0] == 2
        assert observer.execute("SELECT final_sequence FROM capture_watermarks").fetchone()[0] == 2
        assert observer.execute("SELECT count(*) FROM connections WHERE closed IS NOT NULL").fetchone()[0] == 1
        errors = [row[0] for row in observer.execute("SELECT detail FROM application_errors")]
        assert errors == [recovery_detail] and public_error_detail(recovery_detail) == recovery_detail
        assert recorder.errors == 1 and recorder.disconnects == 0 and status_messages == [OBSERVATION_DATABASE_RETRY]
        assert published == [True]
        assert observer.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert not observer.execute("PRAGMA foreign_key_check").fetchall()
    evidence = {"transient_sqlite_lock": True, "during_shutdown": shutting_down,
                "recovered_message_sequences": [row[0] for row in rows], "write_failures": recorder.errors,
                "disconnects": recorder.disconnects, "integrity_check": "ok", "foreign_key_violations": 0}
    (tmp_path / "observation-recovery.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")

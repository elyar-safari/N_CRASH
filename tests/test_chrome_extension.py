"""Chrome extension integration with an intercepted page and a loopback fixture."""

import base64
import json
import os
import time
from contextlib import closing
from queue import Queue
from threading import Event, Thread

import pytest
from playwright.sync_api import Error, sync_playwright

from n_crash.capture_controls import CaptureControls
from n_crash.storage import ROOT, TARGET, connect, initialize
from n_crash.tab_capture import serve_tab

pytestmark = pytest.mark.skipif(os.getenv("N_CRASH_CHROME_TEST") != "1",
                                reason="Enable the local Chrome integration explicitly")


def wait_for(control, lookup, timeout=7):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        control.send("Browser.getVersion")  # Pumps Playwright's CDP callbacks.
        if result := lookup():
            return result
        time.sleep(0.04)
    raise AssertionError("Timed out waiting for the Chrome integration fixture")


class TargetSession:
    def __init__(self, control, target):
        self.control = control
        self.key = control.send("Target.attachToTarget", {"targetId": target, "flatten": False})["sessionId"]
        self.responses = {}
        self.events = {}
        self.sequence = 0
        control.on("Target.receivedMessageFromTarget", self.receive)

    def receive(self, message):
        if message["sessionId"] != self.key:
            return
        packet = json.loads(message["message"])
        if "id" in packet:
            self.responses[packet["id"]] = packet
        elif handler := self.events.get(packet.get("method")):
            handler(packet["params"])

    def send(self, method, params=None):
        self.sequence += 1
        sequence = self.sequence
        self.control.send("Target.sendMessageToTarget", {
            "sessionId": self.key,
            "message": json.dumps({"id": sequence, "method": method, "params": params or {}}),
        })
        response = wait_for(self.control, lambda: self.responses.pop(sequence, None))
        assert "error" not in response, response
        return response.get("result", {})

    def evaluate(self, expression, *, await_promise=False):
        response = self.send("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                                 "awaitPromise": await_promise})
        assert "exceptionDetails" not in response, response
        return response["result"].get("value")


@pytest.mark.parametrize("visual", [
    False, True, "history", "already-open", "background-recovery", "own-window", "desktop-controls", "auto-recovery",
])
def test_existing_chrome_tab_sends_scoped_capture(tmp_path, monkeypatch, visual):
    if visual is True:
        pytest.importorskip("winrt.windows.media.ocr")
    from websockets.sync.server import serve

    socket_open = Event()
    send_scores = Event()
    send_after_expiry = Event()
    retried = Event()
    expired = Event()

    if visual == "background-recovery":
        from n_crash.tab_capture import TabCapture

        batch = TabCapture.batch

        def interrupt(capture, events, **kwargs):
            items = [item["event"] for item in events["events"]] if isinstance(events, dict) else events
            identifiers = {
                message.get("l")
                for event in items for message in event.get("summary", ())
            }
            if 42 in identifiers and not retried.is_set():
                retried.set()
                return 503
            if 43 in identifiers and not expired.is_set():
                expired.set()
                capture.finish()
                return 409
            return batch(capture, events, **kwargs)

        monkeypatch.setattr(TabCapture, "batch", interrupt)

    def send_fixture(socket):
        if visual == "already-open":
            socket_open.set()
            if not send_scores.wait(12):
                return
            socket.send('{"type":1,"target":"OnCrash","arguments":[{"l":42,"f":1.52,"ts":1794918578908}]}\x1e')
        socket.send('{"type":1,"target":"OnBets","arguments":[{"n":4,"bid":27,"username":"private"}]}\x1e')
        if visual in ("background-recovery", "own-window", "desktop-controls", "auto-recovery"):
            for identifier, trigger in ((42, send_scores), (43, send_after_expiry)):
                if not trigger.wait(12):
                    return
                socket.send(json.dumps({
                    "type": 1, "target": "OnCrash",
                    "arguments": [{"l": identifier, "f": 1.52, "ts": 1794918578908}],
                }) + "\x1e")
        if visual is False:
            socket.send('{"type":1,"target":"OnRegistration","arguments":[{"fs":[{"l":41,"f":2.25}]}]}\x1e')
            socket.send('{"type":1,"target":"OnCrash","arguments":[{"l":42,"f":1.52,"ts":1794918578908}]}\x1e')
            socket.send('{"type":1,"target":"OnStage","arguments":[{"l":43,"ts":1794918579908}]}\x1e')

    from n_crash import chart_ocr
    from n_crash.chart_rounds import ChartTracker

    status = []
    samples = []
    original = ChartTracker.sample

    def observe(tracker, value, tick, *args):
        samples.append((round(tick, 2), value))
        return original(tracker, value, tick, *args)

    if visual is True:
        parse = chart_ocr.multiplier_from_text
        def inspect(text):
            if ("ocr", text) not in samples:
                samples.append(("ocr", text))
            return parse(text)
        monkeypatch.setattr(chart_ocr, "multiplier_from_text", inspect)
        from io import BytesIO
        from PIL import Image
        from n_crash.chart_digits import groups, mask_for, signature, templates, distance

        reader = chart_ocr.recognize_digits
        def shape(png):
            result = reader(png)
            with Image.open(BytesIO(png)) as bitmap:
                glyphs = list(groups(mask_for(bitmap)))
                scores = []
                for glyph, bottom in glyphs:
                    observed = signature(glyph)
                    scores.append((glyph.size, bottom, sorted(
                        (round(min(distance(observed, font[c]) for font in templates()), 2), c)
                        for c in "0123456789xX"
                    )[:3]))
                tag = ("shape", bitmap.size, scores, result)
            if tag not in samples:
                samples.append(tag)
            return result
        monkeypatch.setattr(chart_ocr, "recognize_digits", shape)

        monkeypatch.setattr(ChartTracker, "sample", observe)
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    stop = Event()
    pairing = Queue()
    desktop_controls = CaptureControls() if visual in ("desktop-controls", "auto-recovery") else None
    if visual == "auto-recovery":
        from n_crash import capture_controls

        monkeypatch.setattr(capture_controls, "RECONNECT_GRACE", 0.25)
        desktop_controls.set_auto_recovery(True)
    options = {"controls": desktop_controls}
    if visual is False:
        options["forecast_threshold"] = lambda: 2
    capture_thread = Thread(
        target=serve_tab, args=(path, stop, status.append, pairing.put),
        kwargs=options,
        daemon=True,
    )
    capture_thread.start()
    code = pairing.get(timeout=5)
    try:
        with serve(send_fixture, "127.0.0.1", 0) as ws:
            Thread(target=ws.serve_forever, daemon=True).start()
            port = ws.socket.getsockname()[1]
            html = f'<button id="emit" onclick="new WebSocket(\'ws://127.0.0.1:{port}/fixture\')">Emit fixture</button>'
            if visual is True:
                html = '<body style="background:#151b38;color:white">' + html + (
                    '<div id="multiplier" style="position:absolute;left:140px;top:120px;'
                    'width:260px;height:92px;background:#152040;color:white;font: bold 63px Arial;'
                    'text-align:right;line-height:92px;padding-right:16px">1.00x</div>'
                )
            if visual == "history":
                html += (
                    '<div id="observed-history" style="position:absolute;top:120px;left:140px;'
                    'display:flex;gap:10px;font:24px Arial" onclick="window.historyClicks=(window.historyClicks??0)+1">'
                    '<span>1.52x</span><span>2.44x</span><span>3.00x</span><span>8.00x</span></div>'
                )
            with sync_playwright() as p, p.chromium.launch(
                channel="chrome", headless=True, ignore_default_args=["--disable-extensions"],
                args=["--enable-unsafe-extension-debugging"],
            ) as browser:
                control = browser.new_browser_cdp_session()
                extension = control.send("Extensions.loadUnpacked", {
                    "path": str(ROOT / "chrome_extension")
                })["id"]
                # The intercepted test page uses a synthetic loopback WebSocket.
                control.send("Browser.grantPermissions", {
                    "origin": "https://ca.1xbet.com", "permissions": ["loopbackNetwork"]
                })
                page_key = control.send("Target.createTarget", {"url": "about:blank"})["targetId"]
                page = TargetSession(control, page_key)
                page.events["Fetch.requestPaused"] = lambda request: page.send("Fetch.fulfillRequest", {
                    "requestId": request["requestId"], "responseCode": 200,
                    "responseHeaders": [{"name": "Content-Type", "value": "text/html"}],
                    "body": base64.b64encode(html.encode()).decode(),
                })
                page.send("Fetch.enable", {"patterns": [{"urlPattern": TARGET}]})
                page.send("Page.navigate", {"url": TARGET})
                wait_for(control, lambda: page.evaluate("Boolean(document.querySelector('#emit'))"))
                if visual == "already-open":
                    page.evaluate("document.querySelector('#emit').click();")
                    assert socket_open.wait(5)


                tab = control.send("Target.getTargets", {"filter": [{"type": "tab"}]})["targetInfos"][0]
                control.send("Extensions.triggerAction", {"id": extension, "targetId": tab["targetId"]})

                def popup_target():
                    targets = control.send("Target.getTargets", {"filter": [{"exclude": False}]})["targetInfos"]
                    return next((t["targetId"] for t in targets
                                 if t["url"] == f"chrome-extension://{extension}/popup.html"), None)

                popup = TargetSession(control, wait_for(control, popup_target))
                wait_for(control, lambda: popup.evaluate(
                    "document.readyState === 'complete' && document.querySelector('#stop').hidden && "
                    "!document.querySelector('#start').disabled"
                ))
                if desktop_controls:
                    page.evaluate("window.fixtureDocument = 'original';")
                    original_window = control.send("Browser.getWindowForTarget", {"targetId": page_key})["windowId"]
                    popup.evaluate(
                        "(async () => {const [tab] = await chrome.tabs.query({active: true, currentWindow: true});"
                        "await chrome.tabs.create({windowId: tab.windowId, url: 'about:blank', active: false});})()",
                        await_promise=True,
                    )
                popup.evaluate(
                    f"document.querySelector('#code').value = {json.dumps(code)};"
                    "document.querySelector('#start').click();"
                )
                if desktop_controls:
                    wait_for(control, lambda: desktop_controls.snapshot()[:3] == ("connected", "waiting", None))
                    moved_window = control.send("Browser.getWindowForTarget", {"targetId": page_key})["windowId"]
                    assert moved_window != original_window, desktop_controls.snapshot()
                    assert page.evaluate("window.fixtureDocument") == "original"
                else:
                    wait_for(control, lambda: popup.evaluate(
                        "/^(Connected|Waiting for feed)/.test(document.querySelector('#status').textContent)"
                    ), timeout=15)
                    assert popup.evaluate("document.querySelector('#history-status').textContent.startsWith('Waiting for game feed')")
                    assert not popup.evaluate("document.querySelector('#rounds details').open")
                page.send("Network.enable")
                diagnostics = []
                for event in ("Network.webSocketCreated", "Network.webSocketFrameError",
                              "Network.webSocketHandshakeResponseReceived", "Network.loadingFailed"):
                    page.events[event] = lambda params, event=event: diagnostics.append((event, params))
                if visual == "already-open":
                    send_scores.set()
                else:
                        page.evaluate("document.querySelector('#emit').click();")

                def captured():
                    with closing(connect(path)) as db:
                        return db.execute("SELECT body FROM parsed_events WHERE target='OnBets'").fetchone()

                try:
                    record = wait_for(control, captured)
                except AssertionError:
                    with closing(connect(path)) as db:
                        count = db.execute("SELECT count(*) FROM raw_messages").fetchone()[0]
                    pytest.fail(f"Expected the fixture frame in SQLite. Messages: {count}. CDP: {diagnostics}")
                assert json.loads(record[0])["arguments"] == [{"bid": 27, "n": 4}]
                if desktop_controls:
                    send_scores.set()
                    wait_for(control, lambda: desktop_controls.snapshot()[1] == "receiving")
                    assert desktop_controls.issue("show-window")
                    wait_for(control, lambda: desktop_controls.snapshot()[2] is None)
                    assert desktop_controls.snapshot()[3] == ""
                    assert control.send("Browser.getWindowForTarget", {"targetId": page_key})["windowId"] == moved_window
                    if visual == "auto-recovery":
                        # Let the initial socket finish its connection grace period before closing it.
                        started = time.monotonic()
                        wait_for(control, lambda: time.monotonic() - started >= 5.1)
                        assert page.evaluate("window.fixtureDocument") == "original"
                    send_after_expiry.set()
                    wait_for(control, lambda: desktop_controls.snapshot()[1] == "reconnecting")
                    if visual == "auto-recovery":
                        wait_for(control, lambda: desktop_controls.snapshot()[2] == "recover")
                    else:
                        assert desktop_controls.issue("reload")
                    wait_for(control, lambda: desktop_controls.snapshot()[2] is None)
                    feedback = "Crash page reloaded." if visual == "auto-recovery" else ""
                    assert desktop_controls.snapshot()[3] == feedback
                    assert page.evaluate("typeof window.fixtureDocument") == "undefined"
                    assert desktop_controls.issue("disconnect")
                    wait_for(control, stop.is_set)
                    return
                if visual == "background-recovery":
                    assert popup.evaluate(
                        "(async () => (await chrome.tabs.query({active: true, currentWindow: true}))[0].autoDiscardable)()",
                        await_promise=True,
                    ) is False
                    other = control.send("Target.createTarget", {"url": "about:blank"})["targetId"]
                    control.send("Target.activateTarget", {"targetId": other})
                    wait_for(control, lambda: page.evaluate("document.hidden"))

                    def stored(identifier):
                        with closing(connect(path)) as db:
                            return db.execute("SELECT session_id FROM rounds WHERE round_id=?",
                                              (f"feed-{identifier}",)).fetchone()

                    send_scores.set()
                    first = wait_for(control, lambda: stored(42), timeout=12)
                    assert retried.is_set()
                    send_after_expiry.set()
                    second = wait_for(control, lambda: stored(43), timeout=12)
                    assert expired.is_set() and first[0] == second[0]
                    assert page.evaluate("document.hidden")
                    page.send("Page.navigate", {"url": "about:blank"})
                    wait_for(control, lambda: any("disconnected" in line for line in status))
                    return
                if visual == "own-window":
                    def stored_round(identifier):
                        with closing(connect(path)) as db:
                            return db.execute("SELECT session_id FROM rounds WHERE round_id=?",
                                              (f"feed-{identifier}",)).fetchone()

                    send_scores.set()
                    first = wait_for(control, lambda: stored_round(42))
                    page.evaluate("window.fixtureDocument = 'original';")
                    original = control.send("Browser.getWindowForTarget", {"targetId": page_key})["windowId"]
                    popup.evaluate(
                        "(async () => {const [tab] = await chrome.tabs.query({active: true, currentWindow: true});"
                        "await chrome.tabs.create({windowId: tab.windowId, url: 'about:blank', active: false});})()",
                        await_promise=True,
                    )
                    popup.evaluate("document.querySelector('#separate-window').click();")
                    moved = wait_for(control, lambda: (
                        window_id if (window_id := control.send(
                            "Browser.getWindowForTarget", {"targetId": page_key},
                        )["windowId"]) != original else None
                    ))
                    assert moved != original and page.evaluate("window.fixtureDocument") == "original"
                    send_after_expiry.set()
                    second = wait_for(control, lambda: stored_round(43))
                    assert tuple(first) == tuple(second)
                    control.send("Extensions.triggerAction", {"id": extension, "targetId": tab["targetId"]})
                    popup = TargetSession(control, wait_for(control, popup_target))
                    wait_for(control, lambda: popup.evaluate(
                        "document.querySelector('#history-status')?.textContent.startsWith('The game connection closed') ?? false"
                    ))
                    assert popup.evaluate("document.querySelector('#status').textContent.includes('unresolved delivery gaps')")
                if visual is False or visual == "already-open":
                    expected = [("feed-42", 1.52)]
                    if visual is False:
                        expected.insert(0, ("feed-41", 2.25))

                    def scores():
                        with closing(connect(path)) as db:
                            return [tuple(row) for row in db.execute(
                                "SELECT round_id,multiplier FROM rounds ORDER BY rowid"
                            )] == expected

                    wait_for(control, scores)
                    wait_for(control, lambda: popup.evaluate(
                        f"document.querySelector('#feed-count').textContent === '{len(expected)}'"
                    ))
                    assert popup.evaluate("document.querySelector('#feed-count').textContent") == str(len(expected))
                    assert popup.evaluate("document.querySelector('#feed-last').textContent") == "1.52x"
                    if visual is False:
                        with closing(connect(path)) as db:
                            forecast = db.execute(
                                "SELECT round_id,trained_rounds,start_seen FROM round_forecasts"
                            ).fetchone()
                        assert tuple(forecast) == ("feed-43", 2, 0)
                    if visual == "already-open":
                        with closing(connect(path)) as db:
                            assert db.execute("SELECT url FROM connections").fetchone()[0] == "(already-open WebSocket)"
                if visual is True:
                    capture_fixture_chart(control, popup, page, path, samples, status)
                if visual == "history":
                    capture_fixture_history(control, popup, page, path)
                popup.evaluate("document.querySelector('#stop').click();")
                wait_for(control, lambda: popup.evaluate("document.querySelector('#stop').hidden"))
            ws.shutdown()
    finally:
        stop.set()
        capture_thread.join(timeout=5)


def capture_fixture_chart(control, popup, page, path, samples, status):
    from n_crash.chart_rounds import EVIDENCE

    view = page.send("Page.getLayoutMetrics")["cssVisualViewport"]
    rect = dict(x=135 / view["clientWidth"], y=116 / view["clientHeight"],
                width=292 / view["clientWidth"], height=105 / view["clientHeight"])
    calibration = popup.evaluate(
        "(async () => {"
        "const [tab] = await chrome.tabs.query({active: true, currentWindow: true});"
        "const preview = await chrome.runtime.sendMessage({action: 'chart-preview', tabId: tab.id});"
        "if (!preview.ok) return preview;"
        "return chrome.runtime.sendMessage({action: 'chart-select', tabId: tab.id,"
        f"rectangle: {json.dumps(rect)}}});"
        "})()",
        await_promise=True,
    )
    assert calibration["ok"], calibration
    page.evaluate(
        "['1.00x', '1.11x', '1.29x', '1.52x', '1.52x', '1.01x', '1.09x'].forEach("
        "(value, i) => setTimeout(() => document.querySelector('#multiplier').textContent = value, i * 900));"
        "true"
    )

    def result():
        with closing(connect(path)) as db:
            return db.execute("SELECT multiplier,evidence FROM rounds").fetchone()

    try:
        row = wait_for(control, result, timeout=14)
    except AssertionError:
        state = popup.evaluate(
            "chrome.tabs.query({active: true, currentWindow:true}).then(([tab]) => "
            "chrome.runtime.sendMessage({action:'status', tabId:tab.id}))", await_promise=True
        )
        pytest.fail(f"Expected a round. Chrome status: {state}. Desktop: {status}. Samples: {samples}")
    assert tuple(row) == (1.52, EVIDENCE)


def capture_fixture_history(control, popup, page, path):
    result = popup.evaluate(
        "chrome.tabs.query({active:true,currentWindow:true}).then(([tab]) => "
        "chrome.runtime.sendMessage({action:'history-pick',tabId:tab.id}))", await_promise=True
    )
    assert result["ok"], result

    for phase, buttons in (("mousePressed", 1), ("mouseReleased", 0)):
        page.send("Input.dispatchMouseEvent", {
            "type": phase, "x": 156, "y": 133, "button": "left", "buttons": buttons, "clickCount": 1
        })

    def read_status():
        return popup.evaluate("document.querySelector('#history-status').textContent")

    wait_for(control, lambda: "Watching 4 visible" in read_status())
    with closing(connect(path)) as db:
        assert db.execute("SELECT count(*) FROM rounds").fetchone()[0] == 0

    popup.evaluate("document.querySelector('#history-test').click()")
    wait_for(control, lambda: "1.52x" in popup.evaluate(
        "document.querySelector('#history-test-result').textContent"
    ))
    page.evaluate(
        "const box=document.querySelector('#observed-history');"
        "const repeat=document.createElement('span');repeat.textContent='1.52x';"
        "box.prepend(repeat);box.lastElementChild.remove();"
    )

    def history_result():
        with closing(connect(path)) as db:
            return db.execute("SELECT multiplier,started,crashed,evidence FROM rounds").fetchone()

    row = wait_for(control, history_result)
    assert tuple(row) == (1.52, None, None, "Visible completed-round history; observation time only")
    assert not page.evaluate("window.historyClicks ?? 0")
    wait_for(control, lambda: popup.evaluate("document.querySelector('#history-count').textContent") == "1")


def test_paired_chrome_recovers_after_relay_and_browser_restarts(tmp_path, monkeypatch):
    from contextlib import ExitStack
    from n_crash import tab_capture
    from n_crash.browser_pairing import MemoryPairing
    from test_browser_pairing import relay, wait_for as wait_relay
    from websockets.sync.server import serve

    monkeypatch.setattr(tab_capture, "HEARTBEAT_SECONDS", 2.5)
    database = tmp_path / "persistent.sqlite3"
    initialize(database)
    store = MemoryPairing()

    def result(websocket):
        identifier = int(websocket.request.path.rsplit("/", 1)[1])
        websocket.send(json.dumps({
            "type": 1, "target": "OnCrash",
            "arguments": [{"l": identifier, "f": 1.55, "ts": 1794918578900 + identifier}],
        }) + "\x1e")

    def has_round(identifier):
        with closing(connect(database)) as db:
            return bool(db.execute("SELECT 1 FROM rounds WHERE round_id=? AND multiplier IS NOT NULL",
                                   (f"feed-{identifier}",)).fetchone())

    def launch(p):
        context = p.chromium.launch_persistent_context(
            str(tmp_path/"chrome-profile"), channel="chrome", headless=True,
            ignore_default_args=["--disable-extensions"], args=["--enable-unsafe-extension-debugging"],
        )
        control = context.browser.new_browser_cdp_session()
        extension = control.send("Extensions.loadUnpacked", {"path": str(ROOT/"chrome_extension")})["id"]
        control.send("Browser.grantPermissions", {"origin": "https://ca.1xbet.com", "permissions": ["loopbackNetwork"]})
        return context, control, extension

    def open_fixture(control, *, fresh=False):
        targets = control.send("Target.getTargets")["targetInfos"]
        page_key = None if fresh else next((row["targetId"] for row in targets if row["type"] == "page"
                                            and row["url"] in ("about:blank", TARGET)), None)
        if page_key is None:
            page_key = control.send("Target.createTarget", {"url": "about:blank"})["targetId"]
        page = TargetSession(control, page_key)
        html = f"<script>window.sendRound = n => new WebSocket('ws://127.0.0.1:{port}/round/' + n)</script>"
        page.events["Fetch.requestPaused"] = lambda request: page.send("Fetch.fulfillRequest", {
            "requestId": request["requestId"], "responseCode": 200,
            "responseHeaders": [{"name": "Content-Type", "value": "text/html"}],
            "body": base64.b64encode(html.encode()).decode(),
        })
        page.send("Fetch.enable", {"patterns": [{"urlPattern": TARGET}]})
        page.send("Page.navigate", {"url": TARGET})
        wait_for(control, lambda: page.evaluate("typeof window.sendRound === 'function'"))
        return page

    def popup(control, extension):
        tabs = control.send("Target.getTargets", {"filter": [{"type": "tab"}]})["targetInfos"]
        target = next(row["targetId"] for row in tabs if row["url"] == TARGET)
        def activate():
            try:
                control.send("Extensions.triggerAction", {"id": extension, "targetId": target})
            except Error as error:
                if "No action found" not in str(error):
                    raise
                return False
            return True

        wait_for(control, activate, timeout=12)
        def lookup():
            targets = control.send("Target.getTargets", {"filter": [{"exclude": False}]})["targetInfos"]
            return next((row["targetId"] for row in targets
                         if row["url"] == f"chrome-extension://{extension}/popup.html"), None)
        return TargetSession(control, wait_for(control, lookup))

    with serve(result, "127.0.0.1", 0) as ws, sync_playwright() as p, ExitStack() as worker:
        Thread(target=ws.serve_forever, daemon=True).start()
        port = ws.socket.getsockname()[1]
        controls, invitations = worker.enter_context(relay(database, store))
        invitation = invitations.get(timeout=5)
        store.port = int(invitation.split(":")[0])
        context, control, extension = launch(p)
        try:
            page = open_fixture(control)
            pair_popup = popup(control, extension)
            wait_for(control, lambda: pair_popup.evaluate(
                "document.readyState === 'complete' && !document.querySelector('#pairing')?.hidden && "
                "!document.querySelector('#start').disabled"))
            pair_popup.evaluate(f"document.querySelector('#code').value={json.dumps(invitation)};"
                                "document.querySelector('#start').click()")
            wait_relay(lambda: controls.connection_status()[0] == "connected")
            page.evaluate("void window.sendRound(41)")
            wait_for(control, lambda: has_round(41))
            saved = pair_popup.evaluate("chrome.storage.local.get('browserPairingV2')", await_promise=True)
            assert invitation not in json.dumps(saved)
            pair_popup.evaluate("window.close()")

            worker.close()
            page.evaluate("void window.sendRound(42)")
            time.sleep(1.5)
            assert not has_round(42)
            controls, invitations = worker.enter_context(relay(database, store))
            wait_for(control, lambda: controls.connection_status()[0] == "incomplete", timeout=15)
            assert invitations.empty()
            wait_for(control, lambda: has_round(42))

            def worker_target():
                targets = control.send("Target.getTargets", {"filter": [{"exclude": False}]})["targetInfos"]
                return next((row["targetId"] for row in targets
                             if row["url"] == f"chrome-extension://{extension}/background.js"), None)

            old_worker = wait_for(control, worker_target)
            extensions_target = control.send("Target.createTarget", {
                "url": "chrome://extensions/", "background": True,
            })["targetId"]
            manager = TargetSession(control, extensions_target)
            toggle = """document.querySelector('extensions-manager')?.shadowRoot
                ?.querySelector('extensions-toolbar')?.shadowRoot?.querySelector('#devMode')"""
            wait_for(control, lambda: manager.evaluate(f"Boolean({toggle})"))
            manager.evaluate(f"if (!({toggle}).checked) ({toggle}).click()")
            wait_for(control, lambda: manager.evaluate(f"Boolean(({toggle})?.checked)"))
            wait_for(control, lambda: manager.evaluate(f"""(() => {{
                const roots = [document];
                for (const root of roots) {{
                    for (const el of root.querySelectorAll("*")) if (el.shadowRoot) roots.push(el.shadowRoot);
                    for (const item of root.querySelectorAll("extensions-item")) {{
                        if (item.data?.id !== {json.dumps(extension)}) continue;
                        const button = item.shadowRoot?.querySelector('[id*="reload"]');
                        if (!button || button.disabled) return false;
                        button.click();
                        return true;
                    }}
                }}
                return false;
            }})()"""), timeout=12)
            try:
                wait_for(control, lambda: (current := worker_target()) and current != old_worker, timeout=12)
            except AssertionError:
                detail = manager.evaluate(f"""new Promise(resolve => {{
                    chrome.developerPrivate.getExtensionInfo({json.dumps(extension)}, item => resolve(
                        item ? {{state:item.state, disableReasons:item.disableReasons,
                                 manifestErrors:item.manifestErrors?.map(e=>e.message),
                                 runtimeErrors:item.runtimeErrors?.map(e=>e.message),
                                 views:item.views?.map(v=>v.type)}} : {{available:false}}
                    ))
                }})""", await_promise=True)
                pytest.fail(f"Reloaded extension did not start its service worker: {detail!r}")
            def current_session():
                with closing(connect(database)) as db:
                    return db.execute("SELECT max(id) FROM capture_sessions").fetchone()[0]
            wait_for(control, lambda: current_session() >= 2 and controls.connection_status()[0] == "incomplete",
                     timeout=15)
            page.evaluate("void window.sendRound(43)")
            wait_for(control, lambda: has_round(43))
            page.send("Page.navigate", {"url": "about:blank"})
            def reported_missing_tab():
                link = controls.ui_snapshot()[1]
                return (link.state, link.pairing, link.extension, link.tab) == (
                    "waiting_tab", "active", "online", "missing")

            wait_for(control, reported_missing_tab)
            alternative = open_fixture(control, fresh=True)
            wait_for(control, lambda: controls.connection_status()[0] == "incomplete", timeout=15)
            alternative.evaluate("void window.sendRound(46)")
            wait_for(control, lambda: has_round(46))
            alternative.send("Page.reload")
            wait_for(control, lambda: alternative.evaluate("typeof window.sendRound === 'function'"))
            alternative.evaluate("void window.sendRound(47)")
            wait_for(control, lambda: has_round(47))
            alternative.send("Page.navigate", {"url": "about:blank"})
            wait_for(control, reported_missing_tab)
            page.send("Page.navigate", {"url": TARGET})
            wait_for(control, lambda: controls.connection_status()[0] == "incomplete", timeout=15)
            page.evaluate("void window.sendRound(44)")
            wait_for(control, lambda: has_round(44))
        finally:
            context.close()

        wait_relay(lambda: controls.ui_snapshot()[1].attachment == "detached")
        context, control, extension = launch(p)
        try:
            page = open_fixture(control)
            wait_for(control, lambda: controls.connection_status()[0] == "incomplete", timeout=15)
            page.evaluate("void window.sendRound(45)")
            wait_for(control, lambda: has_round(45))
        finally:
            context.close()
    with closing(connect(database)) as db:
        assert db.execute("SELECT count(*) FROM rounds WHERE round_id LIKE 'feed-%'").fetchone()[0] == 7
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"

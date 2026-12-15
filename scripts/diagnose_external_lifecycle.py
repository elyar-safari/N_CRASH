"""Compare headed browser lifecycles with a synthetic page and loopback feed."""

import argparse
import base64
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
from queue import Queue
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic

from playwright.sync_api import sync_playwright

from n_crash.storage import ROOT, TARGET, connect, initialize
from n_crash.tab_capture import serve_tab
from scripts.browser_fixture import browser_fixture, socket_page

# Reuse the production extension fixture's CDP transport and timing.
sys.path.insert(0, str(ROOT / "tests"))
from test_chrome_extension import TargetSession, wait_for


def exercise(playwright, channel, extension_enabled, database, base, socket_port):
    stop = Event()
    pairing = Queue()
    worker = None
    if extension_enabled:
        initialize(database)
        worker = Thread(target=serve_tab, args=(database, stop, lambda _: None, pairing.put), daemon=True)
        worker.start()
        code = pairing.get(timeout=5)
    try:
        settings = {"channel": channel, "headless": False, "args": ["--window-position=-1800,-1200"]}
        if extension_enabled:
            settings["args"].append("--enable-unsafe-extension-debugging")
            settings["ignore_default_args"] = ["--disable-extensions"]
        with playwright.chromium.launch(**settings) as browser:
            control = browser.new_browser_cdp_session()
            key = control.send("Target.createTarget", {"url": "about:blank"})["targetId"]
            page = TargetSession(control, key)
            socket_events = Counter()
            for event in ("webSocketCreated", "webSocketFrameReceived", "webSocketClosed", "webSocketFrameError"):
                page.events[f"Network.{event}"] = lambda _, name=event: socket_events.update([name])
            page.send("Network.enable")
            # The domain is intercepted locally in all three arms. No provider request is sent.
            # The enabled arm pairs before opening its socket so the listener sees its handshake.
            fixture = base64.b64encode(socket_page(socket_port, start=not extension_enabled).encode()).decode()
            page.events["Fetch.requestPaused"] = lambda request: page.send("Fetch.fulfillRequest", {
                "requestId": request["requestId"], "responseCode": 200,
                "responseHeaders": [{"name": "Content-Type", "value": "text/html"}], "body": fixture,
            })
            control.send("Browser.grantPermissions", {
                "origin": "https://ca.1xbet.com", "permissions": ["loopbackNetwork"],
            })
            page.send("Fetch.enable", {"patterns": [{"urlPattern": TARGET}]})
            control.send("Target.activateTarget", {"targetId": key})
            page.send("Page.navigate", {"url": TARGET})
            wait_for(control, lambda: page.evaluate("Boolean(window.documentId)"))
            if extension_enabled:
                extension = control.send("Extensions.loadUnpacked", {"path": str(ROOT / "chrome_extension")})["id"]
                tabs = control.send("Target.getTargets", {"filter": [{"type": "tab"}]})["targetInfos"]
                tab = next(item for item in tabs if item["url"] == TARGET)
                control.send("Extensions.triggerAction", {"id": extension, "targetId": tab["targetId"]})

                def popup():
                    return next((target["targetId"] for target in control.send("Target.getTargets", {
                        "filter": [{"exclude": False}],
                    })["targetInfos"] if target["url"] == f"chrome-extension://{extension}/popup.html"), None)

                action = TargetSession(control, wait_for(control, popup))
                wait_for(control, lambda: action.evaluate("document.readyState === 'complete'"))
                action.evaluate(f"document.querySelector('#code').value={json.dumps(code)};"
                                "document.querySelector('#start').click();")
                wait_for(control, lambda: action.evaluate("!document.querySelector('#stop').hidden"))
                control.send("Target.closeTarget", {"targetId": popup()})
                page.evaluate("socket()")
            document = page.evaluate("window.documentId")
            wait_for(control, lambda: page.evaluate("window.pulses") > 1)
            other = control.send("Target.createTarget", {"url": base + "/next", "background": True})["targetId"]
            owner = control.send("Browser.getWindowForTarget", {"targetId": key})["windowId"]

            samples = []
            for name, action in (
                ("foreground", lambda: control.send("Target.activateTarget", {"targetId": key})),
                ("another tab", lambda: control.send("Target.activateTarget", {"targetId": other})),
                ("minimized", lambda: control.send("Browser.setWindowBounds",
                                                 {"windowId": owner, "bounds": {"windowState": "minimized"}})),
                ("restored", lambda: control.send("Browser.setWindowBounds",
                                                {"windowId": owner, "bounds": {"windowState": "normal"}})),
                ("foreground again", lambda: control.send("Target.activateTarget", {"targetId": key})),
            ):
                action()
                baseline, opened = page.evaluate("window.pulses"), monotonic()
                wait_for(control, lambda: monotonic() - opened >= 1.5)
                state = page.evaluate("({pulses, closes, visibility: document.visibilityState,"
                                      " hasFocus: document.hasFocus(), documentId})")
                samples.append({"condition": name, "new_frames": state["pulses"] - baseline,
                                "same_document": state["documentId"] == document,
                                "visibility": state["visibility"], "focused": state["hasFocus"],
                                "socket_closes": state["closes"]})
            status = {"browser": channel, "version": browser.version, "extension": extension_enabled,
                      "samples": samples, "socket_events": dict(socket_events),
                      "visibility_changes": page.evaluate("visibilityChanges"),
                      "focus_changes": page.evaluate("focusChanges")}
            if extension_enabled:
                page.send("Page.navigate", {"url": base + "/next"})
                with closing(connect(database)) as db:
                    status["relay_frames"] = db.execute("SELECT count(*) FROM raw_messages").fetchone()[0]
                    wait_for(control, lambda: db.execute(
                        "SELECT status FROM capture_sessions ORDER BY id DESC LIMIT 1"
                    ).fetchone()[0] == "stopped")
                status["paired_route_exit_stopped_relay"] = True
            return status
    finally:
        stop.set()
        if worker:
            worker.join(timeout=4)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    results = []
    with TemporaryDirectory(dir=args.output.parent) as folder, browser_fixture() as (base, port, _):
        with sync_playwright() as playwright:
            for channel, enabled in (("chrome", False), ("chrome", True), ("msedge", False)):
                data = exercise(playwright, channel, enabled, Path(folder) / "relay.sqlite3", base, port)
                results.append(data)
                args.output.write_text(json.dumps(results, indent=2), encoding="utf-8")
                print(json.dumps(data), flush=True)


if __name__ == "__main__":
    main()

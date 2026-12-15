"""Run an isolated Qt Chromium soak or a public-page diagnostic without signing in."""

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from PySide6 import QtCore, QtWidgets as Qt

from n_crash.embedded_browser import EmbeddedBrowser
from n_crash.storage import TARGET


def spin(app, seconds):
    until = monotonic() + seconds
    while monotonic() < until:
        app.processEvents()
        sleep(.03)


def snapshot(browser):
    return {
        "url": browser.url_summary,
        "loading": browser.navigation,
        "renderer": browser.renderer,
        "lifecycle": browser.page.lifecycleState().name if browser.page else None,
        "visibility": browser.page_visibility,
        "network": browser.network,
        "session": browser.session,
        "last_document_load": browser.loaded_at,
        "websocket_attempts": browser.handshakes,
        "interruptions": browser.interruptions,
        "navigation_error": browser.navigation_error,
        "site_observation": browser.site_status,
        "console_categories": list(browser.console),
    }


def javascript(app, browser, expression):
    result = []
    browser.page.runJavaScript(expression, result.append)
    until = monotonic() + 3
    while not result and monotonic() < until:
        spin(app, .03)
    return result[0] if result else None


def fixture_soak(app, browser, stack, fixture, seconds):
    base, _, paused = fixture
    browser.open_address(base)
    spin(app, 3)
    origin = javascript(app, browser, "window.documentId")
    pid = browser.page.renderProcessPid()
    samples = []
    for i in range(4):
        before = javascript(app, browser, "window.pulses")
        stack.setCurrentIndex(1)
        if i == 1:
            stack.showMinimized()
        if i == 2:
            paused.set()
            spin(app, 1)
            paused.clear()
        spin(app, seconds / 4)
        stack.showNormal()
        stack.setCurrentWidget(browser)
        spin(app, .2)
        payload = javascript(app, browser, "JSON.stringify({id: documentId, pulses, closes})")
        state = json.loads(payload) if payload else None
        assert state and state["id"] == origin and browser.page.renderProcessPid() == pid
        assert before is not None and state["pulses"] - before > seconds / 4
        samples.append({"sample": i + 1, "new_messages": state["pulses"] - before, "socket_closes": state["closes"]})
    assert samples[-1]["socket_closes"] > 0
    return {"fixture_seconds": seconds, "same_document_and_renderer": True, "samples": samples,
            "diagnostics": snapshot(browser)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--public-control", action="store_true")
    parser.add_argument("--seconds", type=int, default=120)
    args = parser.parse_args()
    if args.live:
        context = nullcontext()
    else:
        from scripts.browser_fixture import browser_fixture
        context = browser_fixture()
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = Qt.QApplication([])
    with TemporaryDirectory(dir=args.output.parent, ignore_cleanup_errors=True) as folder, context as fixture:
        stack = Qt.QStackedWidget()
        stack.resize(1000, 700)
        stack.move(-1500, -1000)
        browser = EmbeddedBrowser(Path(folder) / "profile")
        stack.addWidget(browser)
        stack.addWidget(Qt.QLabel("Offline research fixture"))
        stack.show()
        try:
            if args.live:
                result = []
                routes = [TARGET, TARGET.replace("/tr/", "/en/")]
                if args.public_control:
                    routes.append("https://example.com/")
                for url in routes:
                    browser.open_address(url)
                    spin(app, args.seconds)
                    result.append(snapshot(browser))
                result = {"public_pages": result, "seconds_per_route": args.seconds, "signed_in": False}
            else:
                result = fixture_soak(app, browser, stack, fixture, args.seconds)
            result["engine"] = browser.engine.engine_version()
            result["events"] = list(browser.events)
        finally:
            browser.shutdown()
            stack.close()
            app.processEvents()
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()

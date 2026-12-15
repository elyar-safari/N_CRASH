import os
from pathlib import Path
from time import monotonic, sleep

import pytest
from PySide6 import QtCore, QtWidgets as Qt

from n_crash import gui


browser_integration = pytest.mark.skipif(os.getenv("N_CRASH_BROWSER_TEST") != "1",
                                        reason="Enable Qt Chromium and loopback integration explicitly")


def wait(app, check, timeout=12):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        app.processEvents()
        if check():
            return
        sleep(.02)
    assert check()


def javascript(app, browser, expression):
    received = []
    browser.page.runJavaScript(expression, received.append)
    wait(app, received.__len__)
    return received[0]


def test_diagnostic_url_drops_private_navigation_data():
    from n_crash.embedded_engine import diagnostic_url, web_url

    url = QtCore.QUrl("https://name:password@example.com/private-token/form?code=secret#state")
    assert not web_url(url)
    assert diagnostic_url(url) == "https://example.com/[path hidden]"
    assert diagnostic_url(QtCore.QUrl("https://ca.1xbet.com/tr/games/crash?code=secret")) == (
        "https://ca.1xbet.com/tr/games/crash"
    )


@browser_integration
def test_browser_navigation_persistence_and_recovery(monkeypatch, tmp_path):
    from urllib.error import HTTPError
    from urllib.request import urlopen

    psutil = pytest.importorskip("psutil")
    pytest.importorskip("websockets")
    from scripts.browser_fixture import browser_fixture
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --host-resolver-rules=MAP n-crash.invalid ~NOTFOUND")
    monkeypatch.setattr(gui, "DATABASE", tmp_path / "capture.sqlite3")
    if Qt.QApplication.instance() is None:
        QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = Qt.QApplication.instance() or Qt.QApplication([])
    with browser_fixture() as (base, _port, paused):
        with pytest.raises(HTTPError) as denied:
            urlopen(base + "/require-profile", timeout=4)
        assert denied.value.code == 401
        window = gui.Window()
        browser = window.embedded_browser
        browser.profile_path = tmp_path / "browser"
        browser.address.setText(base + "/seed")
        window.show()
        try:
            assert browser.page is None
            window.open_page("Built-in Browser")
            wait(app, lambda: browser.navigation == "Loaded" and browser.handshakes > 0)
            page = browser.page
            wait(app, lambda: javascript(app, browser, "window.pulses") > 2)
            initial_doc = javascript(app, browser, "window.documentId")
            initial_pid = page.renderProcessPid()
            initial_pulses = javascript(app, browser, "window.pulses")
            window.nav.setCurrentRow(0)
            wait(app, lambda: javascript(app, browser, "window.pulses") > initial_pulses)
            window.open_page("Built-in Browser")
            assert browser.page is page and page.renderProcessPid() == initial_pid
            assert javascript(app, browser, "window.documentId") == initial_doc
            window.showMinimized()
            wait(app, window.isMinimized)
            browser.observe()
            window.showNormal()
            wait(app, lambda: not window.isMinimized())
            browser.observe()
            assert any("Window minimized" in row for row in browser.events)
            assert javascript(app, browser, "window.documentId") == initial_doc
            browser.address.setFocus()
            app.processEvents()
            browser.view.setFocus()
            app.processEvents()
            browser.observe()
            assert any("browser focus" in row for row in browser.events)

            browser.zoom_in.click()
            assert page.zoomFactor() == 1.1
            browser.zoom_out.click()
            assert page.zoomFactor() == 1.
            browser.detach_button.click()
            wait(app, lambda: browser.view.window() is browser.detached)
            browser.fullscreen_button.click()
            wait(app, browser.detached.isFullScreen)
            browser.exit_fullscreen()
            assert not browser.detached.isFullScreen()
            browser.detach_button.click()
            assert browser.view.window() is window and browser.page is page
            assert javascript(app, browser, "window.documentId") == initial_doc

            before_close = javascript(app, browser, "window.closes")
            paused.set()
            wait(app, lambda: javascript(app, browser, "window.closes") > before_close)
            paused.clear()
            before = javascript(app, browser, "window.pulses")
            wait(app, lambda: javascript(app, browser, "window.pulses") > before + 2)

            renderer = psutil.Process(page.renderProcessPid())
            assert renderer.name().casefold() == "qtwebengineprocess.exe"
            assert psutil.Process().pid in {ancestor.pid for ancestor in renderer.parents()}
            renderer.kill()
            wait(app, lambda: browser.renderer.startswith("Terminated"))
            browser.reload_button.click()
            wait(app, lambda: browser.renderer == "Running" and browser.navigation == "Loaded")
            wait(app, lambda: javascript(app, browser, "window.pulses") > 1)

            browser.open_address("https://n-crash.invalid/")
            wait(app, lambda: browser.navigation == "Load failed")
            assert browser.content.currentWidget() is browser.placeholder
            assert "Website unavailable" in browser.placeholder.text()
            assert window.isVisible()
            browser.open_address(base + "/seed")
            wait(app, lambda: browser.navigation == "Loaded" and browser.content.currentWidget() is browser.view)

            browser.open_address(base + "/private-path?code=fixture-private-query")
            wait(app, lambda: browser.navigation == "Loaded" and bool(browser.console))
            browser.show_diagnostics.setChecked(True)
            browser.refresh_diagnostics()
            diagnostics = browser.diagnostics.toPlainText()
            assert "[path hidden]" in diagnostics and "JavaScript console error" in diagnostics
            assert "fixture-private" not in diagnostics
            assert browser.back_button.isEnabled()
            browser.back_button.click()
            wait(app, lambda: browser.navigation == "Loaded" and page.url().path() == "/seed")
            browser.forward_button.click()
            wait(app, lambda: browser.navigation == "Loaded" and page.url().path() == "/private-path")
            browser.open_address(base + "/unauthorized")
            wait(app, lambda: "401" in browser.session)
            for route, phrase in (("/expired", "expired session"), ("/unsupported", "unsupported browser"),
                                  ("/missing", "page-not-found")):
                browser.open_address(base + route)
                wait(app, lambda: phrase in browser.status.text())
            browser.open_address(base + "/slow")
            wait(app, lambda: browser.stop_button.isEnabled())
            browser.stop_button.click()
            wait(app, lambda: browser.navigation == "Stopped")
            browser.clear_cache()
            wait(app, lambda: not browser.cache_clearing)
            browser.mode.setCurrentIndex(browser.mode.findData("msedge"))
            browser.open_external_capture()
            assert window.nav.currentItem().text() == "Browser"
            assert window.capture_browser.currentData() == "msedge"
        finally:
            window.close()
            app.processEvents()

        from n_crash.embedded_browser import EmbeddedBrowser
        restored = EmbeddedBrowser(Path(tmp_path / "browser"))
        restored.show()
        try:
            restored.open_address(base + "/require-profile")
            wait(app, lambda: restored.navigation == "Loaded")
            wait(app, lambda: javascript(app, restored, "window.pulses") > 1)
            assert "fixture_session_only" not in javascript(app, restored, "document.cookie")
            monkeypatch.setattr(Qt.QMessageBox, "question", lambda *a: Qt.QMessageBox.StandardButton.No)
            restored.clear_cookies()
            assert "fixture_persistent" in javascript(app, restored, "document.cookie")
            monkeypatch.setattr(Qt.QMessageBox, "question", lambda *a: Qt.QMessageBox.StandardButton.Yes)
            restored.clear_cookies()
            wait(app, lambda: "fixture_persistent" not in javascript(app, restored, "document.cookie"))
        finally:
            restored.shutdown()
            restored.close()
            app.processEvents()

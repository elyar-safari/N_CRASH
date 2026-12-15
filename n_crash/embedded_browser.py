"""The optional browser workspace. Offline research never starts Chromium."""

from collections import deque
import json
import os
from pathlib import Path
from time import monotonic

from PySide6 import QtCore, QtGui, QtWidgets as Qt

from .storage import TARGET, utc
from .ui_theme import label


# Read status flags only. Do not return page text, form values, cookie data or URLs.
PAGE_STATUS = """JSON.stringify((() => {
  const text = document.body?.innerText?.slice(0, 18000)?.toLowerCase() || "";
  return {
    online: navigator.onLine === true,
    visibility: document.visibilityState,
    expired: /session (has )?expired|oturum süreniz doldu|oturumunuzun süresi doldu/.test(text),
    missing: /page not found|aradığınız sayfa bulunamadı|404 hata/.test(text),
    denied: /browser (is )?not supported|unsupported browser|embedded browser (is )?not supported|tarayıcınız desteklenmiyor/.test(text),
    connecting: /bağlanıyor[.…]|connecting[.…]/.test(text)
  };
})())"""

MODES = (("Integrated Qt Chromium", "integrated"), ("External Google Chrome", "chrome"),
         ("External Microsoft Edge", "msedge"))


def external_executable(channel):
    application = {"chrome": ("Google", "Chrome", "chrome.exe"), "msedge": ("Microsoft", "Edge", "msedge.exe")}
    vendor, product, name = application[channel]
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        root = os.environ.get(key)
        if root:
            path = Path(root) / vendor / product / "Application" / name
            if path.is_file():
                return path
    return None


class EmbeddedBrowser(Qt.QWidget):
    external_capture = QtCore.Signal(str)
    renderer_failure = QtCore.Signal(str)

    def __init__(self, profile_path):
        super().__init__()
        self.profile_path = profile_path
        self.profile = self.view = self.page = self.profile_lock = self.engine = None
        self.detached = self.detached_shortcut = None
        self.fullscreen_from_dock = False
        self.entered = False
        self.navigation = "Idle"
        self.load_started = None
        self.progress = 0
        self.reported_slow_load = False
        self.session = "Unobserved"
        self.renderer = "Not started"
        self._renderer_pid = 0
        self.network = "Unobserved"
        self.site_status = ""
        self.page_visibility = "Unknown"
        self.loaded_at = "—"
        self.url_summary = "—"
        self.last_address = QtCore.QUrl()
        self.navigation_error = "—"
        self.interruptions = self.handshakes = self.document = 0
        self.events = deque(maxlen=35)
        self.console = deque(maxlen=12)
        self.cache_clearing = False
        self._resources = None
        self._observed_state = None

        layout = Qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        address_row = Qt.QHBoxLayout()
        self.back_button = self.button(address_row, "Back", lambda: self.browser_action("Back"))
        self.forward_button = self.button(address_row, "Forward", lambda: self.browser_action("Forward"))
        self.reload_button = self.button(address_row, "Reload", self.reload)
        self.stop_button = self.button(address_row, "Stop", lambda: self.browser_action("Stop"))
        self.address = Qt.QLineEdit(TARGET)
        self.address.setAccessibleName("Website address")
        self.address.returnPressed.connect(self.open_address)
        address_row.addWidget(self.address, 1)
        open_button = self.button(address_row, "Open", self.open_address)
        open_button.setProperty("role", "primary")
        layout.addLayout(address_row)

        tools = Qt.QHBoxLayout()
        self.mode = Qt.QComboBox()
        self.mode.setAccessibleName("Browser mode")
        for name, identifier in MODES:
            self.mode.addItem(name, identifier)
        tools.addWidget(self.mode)
        self.zoom_out = self.button(tools, "−", lambda: self.zoom(-.1))
        self.zoom_out.setAccessibleName("Zoom out")
        self.zoom_in = self.button(tools, "+", lambda: self.zoom(.1))
        self.zoom_in.setAccessibleName("Zoom in")
        self.fullscreen_button = self.button(tools, "Full screen", self.fullscreen)
        self.fullscreen_button.setToolTip("Open full screen. Press Esc to exit.")
        self.detach_button = self.button(tools, "Separate window", self.toggle_window)
        tools.addStretch()
        settings = Qt.QPushButton("Settings")
        menu = Qt.QMenu(settings)
        menu.addAction("Open Crash site", lambda: self.open_address(TARGET))
        menu.addAction("External capture setup", self.open_external_capture)
        menu.addSeparator()
        self.clear_cache_action = menu.addAction("Clear browser cache", self.clear_cache)
        self.clear_cookies_action = menu.addAction("Clear cookies…", self.clear_cookies)
        menu.addAction("Reset browser zoom", self.reset_zoom)
        settings.setMenu(menu)
        tools.addWidget(settings)
        self.show_diagnostics = Qt.QCheckBox("Diagnostics")
        tools.addWidget(self.show_diagnostics)
        layout.addLayout(tools)

        self.status = label("Open a website to start Chromium.", "muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.content = Qt.QStackedWidget()
        self.placeholder = label("", "muted")
        self.placeholder.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.content.addWidget(self.placeholder)
        layout.addWidget(self.content, 1)
        self.diagnostics = Qt.QPlainTextEdit()
        self.diagnostics.setAccessibleName("Redacted browser diagnostics")
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setMaximumHeight(205)
        self.diagnostics.hide()
        layout.addWidget(self.diagnostics)
        self.show_diagnostics.toggled.connect(self.diagnostics.setVisible)
        self.show_diagnostics.toggled.connect(self.refresh_diagnostics)
        self.mode.currentIndexChanged.connect(self.mode_changed)

        self.timer = QtCore.QTimer(self, interval=2500)
        self.timer.timeout.connect(self.observe)
        self.navigation_timeout = QtCore.QTimer(self, interval=20000, singleShot=True)
        self.navigation_timeout.timeout.connect(self.load_timed_out)
        self.timed_out = False
        self.mode_changed()

    @staticmethod
    def button(layout, text, callback):
        button = Qt.QPushButton(text)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def enter(self):
        if not self.entered:
            self.entered = True
            if self.address.text().strip() not in ("", TARGET):
                self.open_address()

    def mode_changed(self):
        integrated = self.mode.currentData() == "integrated"
        if not integrated and self.detached:
            self.detached.close()
        if integrated:
            self.placeholder.setText("Open a website to start the built-in browser.")
            if self.view and not self.detached and self.navigation == "Loaded":
                self.content.setCurrentWidget(self.view)
            self.show_status()
        else:
            self.placeholder.setText("Open starts the selected browser in its regular profile.")
            self.content.setCurrentWidget(self.placeholder)
            self.status.setText("Use Settings → External capture setup to collect rounds from an external browser.")
        self.sync_controls()
        self.refresh_diagnostics()

    def start_engine(self):
        if self.page:
            return True
        try:
            from . import embedded_engine
            self.profile_path.mkdir(parents=True, exist_ok=True)
            lock = QtCore.QLockFile(str(self.profile_path / "profile.lock"))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                self.status.setText("The browser profile is in use. Close the other N_CRASH browser or choose an external browser.")
                return False
            self.profile_lock = lock
            try:
                self.profile, self.interceptor, self.view, self.page = embedded_engine.create_browser(
                    self.profile_path, self.content,
                )
            except Exception:
                self.profile_lock.unlock()
                self.profile_lock = None
                raise
        except (ImportError, OSError, RuntimeError):
            self.show_failure("Qt Chromium could not start. Choose external Chrome or Edge in Browser mode.")
            return False
        self.engine = embedded_engine
        self.content.addWidget(self.view)
        self.page.urlChanged.connect(self.url_changed)
        self.page.loadingChanged.connect(self.loading_changed)
        self.page.loadProgress.connect(self.load_progress)
        self.page.lifecycleStateChanged.connect(lambda state: self.record(f"Page lifecycle · {state.name}"))
        self.page.recommendedStateChanged.connect(lambda state: self.record(f"Qt recommended lifecycle · {state.name}"))
        self.page.visibleChanged.connect(lambda visible: self.record(f"Page visibility · {'visible' if visible else 'hidden'}"))
        self.page.renderProcessPidChanged.connect(self.renderer_changed)
        self.page.renderProcessTerminated.connect(self.renderer_stopped)
        self.page.notice.connect(self.record)
        self.page.console_error.connect(self.console_error)
        self.page.authenticationRequired.connect(self.authentication_required)
        self.interceptor.attempted.connect(self.socket_attempt, QtCore.Qt.ConnectionType.QueuedConnection)
        self.profile.clearHttpCacheCompleted.connect(self.cache_cleared)
        app = Qt.QApplication.instance()
        app.focusChanged.connect(self.observe_window)
        app.applicationStateChanged.connect(self.observe_window)
        self.timer.start()
        self.sync_controls()
        return True

    def open_address(self, address=None):
        value = address if isinstance(address, str) else self.address.text().strip()
        if not value:
            value = TARGET
        url = QtCore.QUrl.fromUserInput(value)
        if not (url.isValid() and url.scheme() in ("http", "https") and url.host() and not url.userInfo()):
            self.status.setText("Enter an HTTP or HTTPS address without credentials.")
            return
        self.address.setText(url.toDisplayString())
        channel = self.mode.currentData()
        if channel == "integrated":
            if self.start_engine():
                self.view.load(url)
        else:
            executable = external_executable(channel)
            if executable is not None and QtCore.QProcess.startDetached(str(executable), [url.toString()])[0]:
                self.status.setText(f"Opened in {self.mode.currentText().removeprefix('External ')}.")
            else:
                self.status.setText("The selected external browser could not be opened.")

    def open_external_capture(self):
        channel = self.mode.currentData()
        self.external_capture.emit("chrome" if channel == "integrated" else channel)

    def sync_controls(self):
        enabled = bool(self.page and self.mode.currentData() == "integrated")
        for widget in (self.reload_button, self.zoom_in, self.zoom_out, self.fullscreen_button, self.detach_button):
            widget.setEnabled(enabled)
        self.back_button.setEnabled(enabled and self.page.history().canGoBack())
        self.forward_button.setEnabled(enabled and self.page.history().canGoForward())
        self.stop_button.setEnabled(enabled and self.page.isLoading())
        self.clear_cache_action.setEnabled(bool(self.profile and not self.cache_clearing))
        self.clear_cookies_action.setEnabled(bool(self.profile))

    def browser_action(self, action):
        if self.page:
            self.page.triggerAction(getattr(self.page.WebAction, action))

    def reload(self):
        if (self.page and (self.renderer.startswith("Terminated") or self.navigation == "Load failed")
                and self.engine.web_url(self.last_address)):
            self.view.load(self.last_address)
        else:
            self.browser_action("Reload")

    def url_changed(self, url):
        if self.mode.currentData() == "integrated" and not self.address.hasFocus():
            self.address.setText(url.toDisplayString())
        self.url_summary = self.engine.diagnostic_url(url)
        self.sync_controls()

    def loading_changed(self, info):
        if self.page is None:
            return
        stage = info.status().name
        self.url_summary = self.engine.diagnostic_url(info.url())
        if stage == "LoadStartedStatus":
            if self.engine.web_url(info.url()):
                self.last_address = info.url()
            self.document += 1
            self.timed_out = False
            self.navigation = "Loading"
            self.navigation_timeout.start()
            self.load_started = monotonic()
            self.progress = 0
            self.reported_slow_load = False
            self.navigation_error = "—"
            self.session, self.network, self.site_status = "Unobserved", "Unobserved", ""
            self.placeholder.setText("Connecting to the website…")
            self.page_visibility = "Unknown"
        elif stage == "LoadSucceededStatus":
            self.navigation_timeout.stop()
            self.navigation = "Loaded"
            if not self.detached and self.mode.currentData() == "integrated":
                self.content.setCurrentWidget(self.view)
            self.renderer_changed(self.page.renderProcessPid())
            self.loaded_at = utc()
            self.record("Document loaded")
            self.observe_page()
        elif stage == "LoadStoppedStatus":
            self.navigation_timeout.stop()
            if not self.timed_out:
                self.navigation = "Stopped"
        else:
            self.navigation_timeout.stop()
            self.navigation = "Load failed"
            domain = info.errorDomain().name
            code = info.errorCode()
            self.navigation_error = f"{domain} · {code}"
            if domain in ("ConnectionErrorDomain", "DnsErrorDomain"):
                self.network = "Document connection failed"
                self.interruptions += 1
            if domain in ("HttpErrorDomain", "HttpStatusCodeDomain") and code in (401, 403):
                self.session = ("HTTP 401 · Authentication required or expired" if code == 401
                                else "HTTP 403 · Access denied")
                self.site_status = "This browser session could not open the page. External Chrome or Edge is available."
            self.show_failure(self.site_status or "Website unavailable. Check the address or network, then select Reload.")
            self.record(f"Navigation failed · {self.navigation_error}")
        self.show_status()
        self.sync_controls()
        self.refresh_diagnostics()

    def show_failure(self, message):
        self.site_status = message
        self.placeholder.setText(message)
        if not self.detached:
            self.content.setCurrentWidget(self.placeholder)
        self.status.setText(message)

    def load_timed_out(self):
        if self.navigation != "Loading" or self.page is None:
            return
        self.timed_out = True
        self.navigation = "Load failed"
        self.navigation_error = "Navigation timed out"
        self.record(self.navigation_error)
        self.show_failure("The website did not respond. Select Reload to try again.")
        self.browser_action("Stop")

    def load_progress(self, progress):
        self.progress = progress
        self.show_status()

    def authentication_required(self, _url, _authenticator):
        self.session = "HTTP authentication challenge"
        self.record("An HTTP authentication challenge was observed.")
        self.refresh_diagnostics()

    def renderer_changed(self, pid):
        if pid and (self.renderer != "Running" or self._renderer_pid != pid):
            self.renderer = "Running"
            self.record("Renderer started")
        elif not pid and self.renderer == "Running":
            self.renderer = "Stopped"
        self._renderer_pid = pid
        self.refresh_diagnostics()

    def renderer_stopped(self, status, code):
        self.navigation_timeout.stop()
        self.renderer = f"Terminated · {status.name} ({code})"
        self._renderer_pid = 0
        self.interruptions += 1
        self.show_failure("The renderer ended. Select Reload to recover this page.")
        self.record(self.renderer)
        self.show_status()
        self.refresh_diagnostics()
        if status.name != "NormalTerminationStatus":
            self.renderer_failure.emit({"CrashedTerminationStatus": "renderer-crashed",
                                        "KilledTerminationStatus": "renderer-killed"}.get(status.name,
                                                                                          "renderer-abnormal-exit"))

    def socket_attempt(self):
        self.handshakes += 1

    def console_error(self, message):
        self.console.append(f"{utc()[11:19]} UTC · {message}")

    def record(self, message):
        self.events.append(f"{utc()[11:19]} UTC · {message}")

    def observe(self):
        self.observe_window()
        if self.navigation == "Loading":
            self.show_status()
        if self.page and self.navigation == "Loaded" and not self.renderer.startswith("Terminated"):
            self.renderer_changed(self.page.renderProcessPid())
        self.observe_page()
        self.refresh_diagnostics()

    def observe_window(self):
        if not self.page:
            return
        host = self.view.window()
        widget = Qt.QApplication.focusWidget()
        focused = widget is not None and (widget is self.view or self.view.isAncestorOf(widget))
        state = (host.isMinimized(), host.isActiveWindow(), self.view.isVisible(), focused,
                 Qt.QApplication.applicationState().name)
        if state != self._observed_state:
            minimized, active, visible, focus, app = state
            self.record(f"Window {'minimized' if minimized else 'restored'} · app {app} · "
                        f"window {'active' if active else 'inactive'} · view {'visible' if visible else 'hidden'} · "
                        f"browser focus {'yes' if focus else 'no'}")
            self._observed_state = state

    def observe_page(self):
        if self.page and self.navigation == "Loaded" and self.renderer == "Running":
            generation = self.document
            self.page.runJavaScript(PAGE_STATUS, self.engine.APPLICATION_WORLD,
                                    lambda flags: self.accept_status(generation, flags))

    def accept_status(self, generation, flags):
        if not self.page or generation != self.document or not isinstance(flags, str) or not flags:
            return
        try:
            flags = json.loads(flags)
        except ValueError:
            return
        if not isinstance(flags, dict):
            return
        visible = flags.get("visibility")
        if visible in ("visible", "hidden"):
            self.page_visibility = visible
        network = "Browser online" if flags.get("online") is True else "Browser offline"
        if network != self.network:
            if network == "Browser offline":
                self.interruptions += 1
            self.network = network
            self.record(network)
        if flags.get("expired"):
            self.session = "Page reports session expired"
        else:
            self.session = "Unobserved"
        if flags.get("denied"):
            status = "The page reports an unsupported browser. Choose external Chrome or Edge."
        elif flags.get("missing"):
            status = "The site displays a page-not-found message. Try the route in your usual browser."
        elif flags.get("expired"):
            status = "The page reports an expired session. Sign in on the site."
        elif flags.get("connecting"):
            status = "The page displays Connecting. Game-feed connectivity is unconfirmed."
        else:
            status = ""
        if status and status != self.site_status:
            self.record(status)
        self.site_status = status
        self.show_status()
        self.refresh_diagnostics()

    def show_status(self):
        if self.mode.currentData() != "integrated":
            return
        status = self.navigation
        if self.navigation == "Loading":
            status = f"Loading · {self.progress}%"
            if self.load_started is not None and monotonic() - self.load_started >= 15:
                if not self.reported_slow_load:
                    self.reported_slow_load = True
                    self.record("Document still loading after 15 seconds")
                status += " · Still waiting for the document. Reload or choose an external browser."
        elif self.navigation == "Load failed":
            status += f" · {self.navigation_error}"
        self.status.setText(self.site_status or status)

    def refresh_diagnostics(self):
        if not self.show_diagnostics.isChecked():
            return
        page = self.page
        state = [
            f"Mode   {self.mode.currentText()}",
            f"Engine   {self.engine.engine_version() if self.engine else 'Qt Chromium not started'}",
            f"Page URL   {self.url_summary}",
            f"Loading   {self.navigation}{f' ({self.progress}%)' if self.navigation == 'Loading' else ''}"
            f"   ·   Last document loaded   {self.loaded_at}",
            f"Lifecycle   {page.lifecycleState().name if page else '—'}   ·   "
            f"DOM visibility   {self.page_visibility}",
            f"Renderer   {self.renderer}",
            f"Network   {self.network}   ·   Observed interruptions   {self.interruptions}   ·   "
            f"WebSocket requests   {self.handshakes} (attempts only)",
            f"Session   {self.session}   ·   Navigation error   {self.navigation_error}",
            self.process_resources(),
        ]
        if self.mode.currentData() != "integrated":
            state.append("External browser internals are outside these diagnostics.")
        state.extend(("", "Recent browser events", *reversed(self.events),
                      "", "Recent console errors (categories only)", *reversed(self.console)))
        display = "\n".join(state)
        if self.diagnostics.toPlainText() != display:
            bar = self.diagnostics.verticalScrollBar()
            offset = bar.value()
            self.diagnostics.setPlainText(display)
            bar.setValue(offset)

    def process_resources(self):
        try:
            import psutil
            process = psutil.Process()
            renderers = [child for child in process.children(recursive=True)
                         if child.name().lower() == "qtwebengineprocess.exe"]
            processes = [process, *renderers]
            cpu = sum(sum(item.cpu_times()[:2]) for item in processes)
            rss = sum(item.memory_info().rss for item in processes) / (1024 * 1024)
        except ImportError:
            return "CPU and memory diagnostics require psutil."
        except psutil.Error:
            return "CPU and memory sample unavailable."
        now = monotonic()
        previous = self._resources
        if previous is None or now - previous[0] >= 2:
            usage = None if previous is None else max(0., cpu - previous[1]) * 100 / (now - previous[0])
            self._resources = now, cpu, usage
        usage = self._resources[2]
        return f"App and Chromium helpers   CPU {'sampling' if usage is None else f'{usage:.1f}%'}   ·   RAM {rss:,.0f} MiB RSS"

    def zoom(self, change):
        if self.page:
            self.page.setZoomFactor(max(.5, min(3., round(self.page.zoomFactor() + change, 2))))

    def reset_zoom(self):
        if self.page:
            self.page.setZoomFactor(1.)

    def toggle_window(self):
        if self.detached:
            self.detached.close()
        elif self.view:
            self.open_window()

    def open_window(self):
        dialog = Qt.QDialog(self, QtCore.Qt.WindowType.Window)
        dialog.setWindowTitle("N_CRASH Browser")
        pane = Qt.QVBoxLayout(dialog)
        pane.setContentsMargins(0, 0, 0, 0)
        pane.addWidget(self.view)
        dialog.resize(1100, 740)
        dialog.finished.connect(self.dock_browser)
        self.detached_shortcut = QtGui.QShortcut(QtGui.QKeySequence("Esc"), dialog)
        self.detached_shortcut.activated.connect(self.exit_fullscreen)
        self.detached = dialog
        self.detach_button.setText("Return browser")
        self.placeholder.setText("The browser is open in a separate window.")
        self.content.setCurrentWidget(self.placeholder)
        dialog.show()
        self.view.show()
        self.observe()

    def dock_browser(self):
        if self.detached:
            dialog = self.detached
            self.detached = self.detached_shortcut = None
            self.fullscreen_from_dock = False
            self.content.addWidget(self.view)
            self.content.setCurrentWidget(self.view)
            self.detach_button.setText("Separate window")
            dialog.deleteLater()
            self.observe()

    def fullscreen(self):
        if not self.view:
            return
        if self.detached and self.detached.isFullScreen():
            self.exit_fullscreen()
            return
        if not self.detached:
            self.open_window()
            self.fullscreen_from_dock = True
        self.detached.showFullScreen()

    def exit_fullscreen(self):
        if self.detached and self.detached.isFullScreen():
            if self.fullscreen_from_dock:
                self.detached.close()
            else:
                self.detached.showNormal()

    def clear_cache(self):
        if self.profile and not self.cache_clearing:
            self.cache_clearing = True
            self.profile.clearHttpCache()
            self.sync_controls()

    def cache_cleared(self):
        self.cache_clearing = False
        self.record("Browser cache cleared")
        self.status.setText("Browser cache cleared.")
        self.sync_controls()
        self.refresh_diagnostics()

    def clear_cookies(self):
        if self.profile and Qt.QMessageBox.question(
            self, "Clear browser cookies", "Clear all cookies in the built-in profile? This can sign you out of websites.",
            Qt.QMessageBox.StandardButton.Yes | Qt.QMessageBox.StandardButton.No, Qt.QMessageBox.StandardButton.No,
        ) == Qt.QMessageBox.StandardButton.Yes:
            self.profile.cookieStore().deleteAllCookies()
            self.session = "Cookie deletion requested"
            self.record("Cookie deletion requested")
            self.refresh_diagnostics()

    def shutdown(self):
        self.navigation_timeout.stop()
        if not self.view:
            return
        from shiboken6 import delete
        self.timer.stop()
        self.browser_action("Stop")
        if self.detached:
            self.detached.close()
        view, profile = self.view, self.profile
        self.view = self.page = self.profile = self.interceptor = None
        delete(view)
        delete(profile)
        self.profile_lock.unlock()
        self.profile_lock = None

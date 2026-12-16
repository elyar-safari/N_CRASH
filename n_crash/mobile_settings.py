"""Studio settings card for the Windows-only companion controls."""

import json
from pathlib import Path
import sys
from time import time

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets as Qt

from .storage import DATA, ROOT
from .ui_theme import card, label


class MobileSettings(Qt.QWidget):
    def __init__(self):
        super().__init__()
        self.state = DATA / "mobile"
        self.process = QtCore.QProcess(self)
        self.operation = ""
        self.code = None
        self.expires = 0
        self.running = False
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        outer = Qt.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel, contents = card()
        outer.addWidget(panel)
        contents.addWidget(label("Mobile Companion", "section"))
        self.status = label("Set up the Windows mobile service to enable pairing.", "muted")
        self.status.setWordWrap(True)
        contents.addWidget(self.status)
        self.addresses = label("", "muted")
        self.addresses.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.addresses.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        contents.addWidget(self.addresses)
        self.security = label("", "muted")
        self.security.setWordWrap(True)
        contents.addWidget(self.security)

        actions = Qt.QHBoxLayout()
        self.start = Qt.QPushButton("Start server")
        self.start.clicked.connect(lambda: self.call("start"))
        self.stop = Qt.QPushButton("Stop server")
        self.stop.clicked.connect(lambda: self.call("stop"))
        self.diagnose = Qt.QPushButton("Check remote connection")
        self.diagnose.clicked.connect(lambda: self.call("diagnose-remote"))
        self.route = Qt.QComboBox()
        self.route.setAccessibleName("Mobile pairing address")
        self.pair = Qt.QPushButton("Generate pairing QR")
        self.pair.clicked.connect(lambda: self.call("pair", self.route.currentData()))
        for control in (self.start, self.stop, self.route, self.pair):
            actions.addWidget(control)
        actions.addStretch()
        contents.addLayout(actions)
        contents.addWidget(self.diagnose, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)

        self.qr = Qt.QLabel()
        self.qr.setAccessibleName("Scan this QR code to pair the mobile app")
        self.qr.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        self.qr.hide()
        contents.addWidget(self.qr)
        self.copy = Qt.QPushButton("Copy pairing code")
        self.copy.clicked.connect(self.copy_code)
        self.copy.hide()
        contents.addWidget(self.copy, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        self.devices = Qt.QComboBox()
        self.devices.setAccessibleName("Authorized mobile devices")
        self.revoke = Qt.QPushButton("Revoke selected device")
        self.revoke.clicked.connect(lambda: self.call("revoke", self.devices.currentData()))
        self.devices.currentIndexChanged.connect(self.update_controls)
        device_row = Qt.QHBoxLayout()
        device_row.addWidget(label("Authorized devices", "muted"))
        device_row.addWidget(self.devices, 1)
        device_row.addWidget(self.revoke)
        contents.addLayout(device_row)
        self.feedback = label("", "muted")
        self.feedback.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        contents.addWidget(self.feedback)

        self.refresh_timer = QtCore.QTimer(self, interval=5000)
        self.refresh_timer.timeout.connect(self.refresh)
        self.update_controls()

    @property
    def python(self):
        bundled = ROOT / "runtime" / "mobile-python" / "python.exe"
        if bundled.is_file():
            return bundled
        return self.state / "venv" / "Scripts" / "python.exe"

    def showEvent(self, event):
        super().showEvent(event)
        self.publish()
        self.refresh()
        self.refresh_timer.start()

    def hideEvent(self, event):
        self.refresh_timer.stop()
        self.clear_pairing()
        super().hideEvent(event)

    def publish(self):
        if not (self.state / "config.json").is_file():
            return
        current = self.window().capture_state.property("state") or "idle"
        output = QtCore.QSaveFile(str(self.state / "collector.json"))
        if output.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
            output.write(json.dumps({"state": current, "time": time()}).encode("utf-8"))
            output.commit()

    def refresh(self):
        if self.code and time() >= self.expires:
            self.clear_pairing()
            self.feedback.setText("Pairing code expired. Generate a new code.")
        self.call("status")

    def call(self, command, argument=None):
        if self.process.state() != QtCore.QProcess.ProcessState.NotRunning:
            return
        if not self.python.is_file():
            self.status.setText("Run Setup_N_CRASH_Mobile.ps1 from the Windows source folder.")
            return
        if command in ("pair", "revoke") and argument is None:
            return
        if command == "pair":
            self.clear_pairing()
        source = ROOT
        if getattr(sys, "frozen", False):
            try:
                source = (ROOT / json.loads((self.state / "config.json").read_text(encoding="utf-8"))["source"]).resolve()
            except (OSError, ValueError, KeyError):
                pass
        self.operation = command
        if command != "status":
            self.feedback.setText("Working…")
        self.process.setWorkingDirectory(str(source))
        self.process.start(str(self.python), ["-m", "n_crash.mobile_runtime", "--state", str(self.state),
                                              command, *([argument] if argument is not None else [])])
        self.update_controls()

    def process_error(self, error):
        if error == QtCore.QProcess.ProcessError.FailedToStart:
            self.operation = ""
            self.feedback.setText("Unable to launch the companion. Review the Windows setup.")
            self.update_controls()

    def finished(self, exit_code, _exit_status):
        command, self.operation = self.operation, ""
        output = bytes(self.process.readAllStandardOutput())
        errors = bytes(self.process.readAllStandardError())
        try:
            data = json.loads(output if exit_code == 0 else errors)
        except (UnicodeError, ValueError):
            data = {"error": "Companion control failed. Review its Windows setup and server log."}
        if error := data.get("error"):
            self.feedback.setText(error)
        elif command == "pair" and self.isVisible():
            self.display_pairing(data)
        elif command == "revoke":
            self.feedback.setText("Device revoked." if data.get("revoked") else "Device was already removed.")
            self.refresh()
        elif command == "diagnose-remote":
            self.feedback.setText(data["detail"])
        elif command in ("status", "start", "stop"):
            self.display_status(data)
            if command != "status":
                self.feedback.clear()
        self.update_controls()

    def display_status(self, data):
        self.running = data["running"]
        self.status.setText("Server running" if self.running else "Server stopped")
        self.addresses.setText(f"Local · {data['local'] or 'Not configured'}\n"
                               f"Remote · {data['remote'] or 'Not configured'}")
        self.security.setText(data["security"])
        if not self.running:
            self.clear_pairing()
        self.fill(self.route, [(name.title(), name) for name in ("remote", "local") if data.get(name)])
        self.fill(self.devices, [(f"{item['label']} · {'recently active' if item['recent'] else 'authorized'} "
                                  f"· {item['origin']}", item["id"]) for item in data["devices"]])

    @staticmethod
    def fill(combo, options):
        previous = combo.currentData()
        with QtCore.QSignalBlocker(combo):
            combo.clear()
            for title, value in options:
                combo.addItem(title, value)
            combo.setCurrentIndex(max(0, combo.findData(previous)))

    def update_controls(self):
        busy = bool(self.operation and self.operation != "status")
        available = self.python.is_file() and not busy
        self.start.setEnabled(available and not self.running and self.route.count() > 0)
        self.stop.setEnabled(available and self.running)
        self.diagnose.setEnabled(available)
        self.pair.setEnabled(available and self.running and self.route.currentData() is not None)
        self.revoke.setEnabled(available and self.devices.currentData() is not None)

    def display_pairing(self, data):
        self.code, self.expires = data["code"], data["expires"]
        renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(data["svg"].encode()))
        pixmap = QtGui.QPixmap(240, 240)
        pixmap.fill(QtGui.QColor("white"))
        with QtGui.QPainter(pixmap) as painter:
            renderer.render(painter)
        self.qr.setPixmap(pixmap)
        self.qr.show()
        self.copy.show()
        self.feedback.setText("Scan with iPhone Camera or paste the code in the Home Screen app. Expires in five minutes.")

    def clear_pairing(self):
        self.code = None
        self.qr.clear()
        self.qr.hide()
        self.copy.hide()

    def copy_code(self):
        if self.code and time() < self.expires:
            Qt.QApplication.clipboard().setText(self.code)
            self.feedback.setText("Pairing code copied. Paste it into the mobile app.")

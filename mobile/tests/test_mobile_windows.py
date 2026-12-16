from datetime import date, datetime, timezone
from datetime import time as clock_time
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep

import pytest

from conftest import WEB, append_round


def test_windows_settings_pair_and_revoke(monkeypatch, dataset, tmp_path):
    if sys.platform != "win32" or not (WEB / "index.html").exists():
        pytest.skip("The built Windows Studio companion is required.")
    from n_crash.mobile_runtime import is_up

    if is_up():
        pytest.skip("Stop the active Windows companion before the isolated settings test.")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    qt = pytest.importorskip("PySide6.QtWidgets")
    from n_crash import gui, mobile_settings
    from n_crash.mobile_auth import Devices
    from n_crash.mobile_runtime import ROOT, write_json

    monkeypatch.setattr(gui, "DATABASE", dataset[0])
    monkeypatch.setattr(gui, "DATA", tmp_path)
    monkeypatch.setattr(mobile_settings, "DATA", tmp_path)
    monkeypatch.setattr(mobile_settings.MobileSettings, "python", property(lambda _self: Path(sys.executable)))
    state = tmp_path / "mobile"
    state.mkdir()
    origin = "https://fixture.example.ts.net:8443"
    write_json(state / "config.json", {"source": str(ROOT), "database": str(dataset[0]), "remote": origin})
    app = qt.QApplication.instance() or qt.QApplication([])
    window = gui.Window()

    def wait(predicate, seconds=15):
        stop_at = monotonic() + seconds
        while monotonic() < stop_at:
            app.processEvents()
            if predicate():
                return
            sleep(.025)
        pytest.fail(window.mobile_settings.feedback.text() or window.mobile_settings.status.text())

    try:
        window.show()
        window.open_page("Settings and Logs")
        panel = window.mobile_settings
        wait(panel.start.isEnabled)
        panel.start.click()
        wait(panel.pair.isEnabled)
        assert "Server running" in panel.status.text()
        assert origin in panel.addresses.text()
        screenshot_folder = os.environ.get("N_CRASH_MOBILE_SCREENSHOTS")
        if screenshot_folder:
            destination = Path(screenshot_folder)
            destination.mkdir(parents=True, exist_ok=True)
            assert window.grab().save(str(destination / "windows-settings.png"))
        panel.pair.click()
        wait(lambda: panel.code is not None)
        assert panel.qr.pixmap() and not panel.qr.pixmap().isNull()
        devices = Devices(state / "devices.sqlite3")
        assert devices.claim(panel.code, "Test iPhone", origin)
        panel.refresh()
        wait(panel.revoke.isEnabled)
        assert "Test iPhone" in panel.devices.currentText()
        panel.revoke.click()
        wait(lambda: not panel.revoke.isEnabled() and not devices.list())
        assert json.loads((state / "collector.json").read_text())["state"] == "idle"
    finally:
        panel = window.mobile_settings
        if (state / "service.json").is_file() and is_up():
            wait(lambda: panel.process.state().value == 0)
            panel.call("stop")
            wait(lambda: not is_up() and panel.process.state().value == 0)
        window.close()
        app.processEvents()


def test_daily_scores_agrees_with_windows_completed_rounds(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    qt = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import Qt
    from contextlib import closing
    from n_crash import gui
    from n_crash.feed_rounds import CRASH_RECEIPT
    from n_crash.istanbul import istanbul
    from n_crash.mobile_data import StudioData
    from n_crash.storage import connect, initialize

    database = tmp_path / "capture.sqlite3"
    initialize(database)
    receipt = "2026-10-17T21:00:01.076534+00:00"
    append_round(database, 723, 17.25, datetime(2026, 10, 17, 20, 59, 59, 600000, tzinfo=timezone.utc), received=receipt)
    monkeypatch.setattr(gui, "DATA", tmp_path)
    monkeypatch.setattr(gui, "DATABASE", database)
    app = qt.QApplication.instance() or qt.QApplication([])
    window = gui.Window(v4=True)
    try:
        window.show()
        window.open_page("Round Tracker")
        table = window.tables["Round Tracker"]
        deadline = monotonic() + 12
        while table.rowCount() == 0 and monotonic() < deadline:
            app.processEvents()
            sleep(.025)
        assert table.rowCount() == 1
        raw = [table.item(0, column).data(Qt.ItemDataRole.UserRole) for column in (0, 2, 3, 4)]
        data = StudioData(database, tmp_path)
        assert data.daily_scores(date(2026, 10, 17), 30, "newest", "", None)["total"] == 0
        assert data.daily_scores(date(2026, 10, 18), 30, "newest", "", None,
                                 start_time=clock_time(0, 1), end_time=clock_time(0, 2))["total"] == 0
        scores = data.daily_scores(date(2026, 10, 18), 30, "newest", "", None,
                                   start_time=clock_time.min, end_time=clock_time.min)
        completed = istanbul(raw[2]).isoformat(timespec="milliseconds")
        with closing(connect(database, read_only=True)) as db:
            stored_receipt = db.execute(f"SELECT {CRASH_RECEIPT} FROM rounds r WHERE r.round_id=?", (raw[0],)).fetchone()[0]
        assert stored_receipt == receipt
        assert scores["items"] == [{"id": raw[0], "occurrence_id": table.item(0, 6).data(Qt.ItemDataRole.UserRole),
                                    "completed_istanbul": completed, "multiplier": float(raw[3]),
                                    "started_istanbul": istanbul(raw[1]).isoformat(timespec="milliseconds"),
                                    "received_istanbul": istanbul(stored_receipt).isoformat(), "timing_approximate": False}]
        assert scores["first_completed_istanbul"] == scores["last_completed_istanbul"] == completed
        assert istanbul(raw[1]).date().isoformat() == "2026-10-17"
        start_scores = data.daily_scores(date(2026, 10, 17), 30, "newest", "", None, basis="start",
                                         start_time=clock_time(23, 59), end_time=clock_time(23, 59))
        assert start_scores["items"] == scores["items"]
        assert start_scores["first_started_istanbul"] == "2026-10-17T23:59:59.600+03:00"
        assert data.daily_scores(date(2026, 10, 18), 30, "newest", "", None, basis="start")["total"] == 0
        assert table.item(0, 3).text() == "18 Oct 00:00:00"
        assert table.item(0, 4).text() == "17.25×"
    finally:
        window.close()
        app.processEvents()

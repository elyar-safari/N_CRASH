import csv
import json
import math
import os
from pathlib import Path
from time import perf_counter, sleep
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets as Qt
from n_crash.gui import Window
from n_crash.studio.v4_desktop import ResearchDesktop
from n_crash.time_research import TimeResearchEngine, WEEKDAYS



def main():
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = Qt.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    scratch = Path(os.environ["N_CRASH_DATA_DIR"]).resolve()
    source = Path(os.environ["N_CRASH_TIME_TEST_DATABASE"]).resolve()
    if scratch == source.parent or scratch in source.parents or (scratch / "databases/capture.sqlite3").exists():
        raise ValueError("Choose a fresh disposable application data directory.")
    output = Path("reports/time-research").resolve()
    output.mkdir(exist_ok=True, parents=True)
    with patch.object(ResearchDesktop, "start_worker"):
        window = Window(v4=True)
    panel = window.v4.time_research
    panel.engine = TimeResearchEngine(source)
    beats, checks = [], []
    timer = QtCore.QTimer(timerType=QtCore.Qt.TimerType.PreciseTimer, interval=20)
    timer.timeout.connect(lambda: beats.append(perf_counter()))
    timer.start()
    window.resize(1536, 950)
    window.show()

    def wait(label, condition, seconds=15):
        start = perf_counter()
        while perf_counter() - start < seconds:
            app.processEvents()
            if condition():
                checks.append({"check": label, "seconds": round(perf_counter() - start, 4)})
                return
            sleep(.008)
        raise AssertionError((label, panel.status.text()))

    def click(widget):
        assert widget.isVisible() and widget.isEnabled(), widget.text()
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def button(text):
        return next(btn for btn in panel.findChildren(Qt.QPushButton) if btn.text() == text and btn.isVisible())

    def select(tab):
        panel.tabs.setCurrentIndex(tab)
        app.processEvents()

    def shot(name):
        app.processEvents()
        assert window.grab().save(str(output / (name + ".png")))

    try:
        with patch.object(ResearchDesktop, "start_worker"):
            wait("V4 desktop initialized in an isolated data directory", lambda: window.v4.ready)
        # Read-only historical acceptance.

        window.open_page("Time Research")

        wait("Mathematics / Time Research initial real-data analysis", lambda: panel.result is not None and panel.cancel is None)
        assert panel.summary.rowCount() == 24
        assert panel.result["observation_count"] > 10000
        assert panel.apply.isVisible() and panel.tabs.isVisible()
        shot("01-hourly-research")
        select(1)
        assert panel.heat.rowCount() == 1
        panel.view.setCurrentIndex(1)
        assert panel.heat.rowCount() == 7
        shot("02-weekday-heatmap")
        candidates = panel.result["groups"]["weekday_hour"]
        name = max(candidates, key=lambda key: candidates[key]["valid"])
        day, hour = name.split()
        chosen = panel.heat.item(WEEKDAYS.index(day), int(hour[:2]) + 1)
        panel.heat.scrollToItem(chosen)
        rect = panel.heat.visualItemRect(chosen)
        QtTest.QTest.mouseClick(panel.heat.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=rect.center())
        wait("Clicking weekday heatmap opened the observation page", lambda: panel.tabs.currentIndex() == 4 and panel.cancel is None)
        assert name == panel.observation_label.text()
        assert panel.observations.rowCount() == 100
        before = panel.observations.item(0, 0).text()
        click(panel.pagers["observations"][1])
        wait("Underlying observations paged on the desktop", lambda: panel.cancel is None and panel.observations.item(0, 0).text() != before)
        csv_path = scratch / "window-observations.csv"
        with patch("n_crash.studio.v4_time_research.export_target", return_value=csv_path):
            click(button("Export observations"))
            wait("Observation export includes the whole selected group", lambda: csv_path.exists() and panel.cancel is None)
        with csv_path.open(encoding="utf-8-sig", newline="") as stream:
            exported = list(csv.DictReader(stream))
        assert len(exported) == candidates[name]["valid"]
        assert "UTC collector receipt" in exported[0]
        select(1)
        for index in range(panel.view.count()):
            panel.view.setCurrentIndex(index)
            app.processEvents()
            if index >= 3:
                assert panel.plot.figure.series(), index
        panel.start.setTime(QtCore.QTime(6, 0))
        panel.end.setTime(QtCore.QTime(6, 59))
        click(panel.apply)
        wait("Combined filters generated independent same-hour dates", lambda: panel.cancel is None and panel.query.start == 360)
        assert len(panel.result["groups"]["date"]) == 7
        panel.view.setCurrentIndex(3)
        shot("03-same-hour-cross-date")
        select(2)
        assert panel.comparison.rowCount() > 0
        index = next(i for i, item in enumerate(panel.visible_evidence) if item.get('unavailable','').startswith('Insufficient continuous'))
        panel.show_comparison(index, 0)
        assert "Insufficient continuous matched blocks" in panel.inference.toPlainText()
        shot("04-inference-limits")
        def choose_two_dates():
            dialog = app.activeModalWidget()
            choices = dialog.findChild(Qt.QListWidget)
            choices.item(0).setSelected(True)
            choices.item(choices.count() - 1).setSelected(True)
            dialog.accept()

        QtCore.QTimer.singleShot(50, choose_two_dates)
        click(button("Choose dates…"))
        click(panel.apply)
        wait("Date picker repeats the same clock window on two chosen dates",
             lambda: panel.cancel is None and len(panel.query.dates) == 2)
        assert len(panel.result["groups"]["date"]) == 2
        click(button("Last 7 days"))
        panel.start.setTime(QtCore.QTime(0, 0))
        panel.end.setTime(QtCore.QTime(23, 59))
        click(panel.apply)
        wait("Restored all-day analysis", lambda: panel.cancel is None and panel.query.start == 0)
        select(3)
        click(button("Open archive"))
        wait("Formula Lab archive opened and verified against original observations", lambda: panel.archive and panel.cancel is None)
        assert len(panel.archive[1]) == 3491
        assert panel.candidates.count() >= 2
        panel.candidates.item(0).setSelected(True)
        panel.candidates.item(1).setSelected(True)
        click(button("Compare selected formulas"))
        wait("Two formulas scored on exactly the same archived holdout", lambda: panel.formula_result and panel.cancel is None)
        assert panel.formula_table.rowCount() == 2
        assert panel.formula_result["matched_count"] == 3473
        panel.formula_dimension.setCurrentIndex(2)
        assert panel.formula_table.rowCount() > 2
        shot("05-formula-holdout")
        target = scratch / "time-research-export.json"
        with patch("n_crash.studio.v4_time_research.export_target", return_value=target):
            click(panel.export_button)
            wait("Export written through the real desktop control", lambda: target.exists() and panel.cancel is None)
        saved = json.loads(target.read_text(encoding="utf-8"))
        assert saved["formula_holdout"]["matched_count"] == 3473
        assert saved["scope_sha256"] == panel.result["scope_sha256"]
        click(panel.refresh_button)
        click(panel.cancel_button)
        wait("Cancel stopped snapshot refresh and kept the previous result", lambda: panel.cancel is None)
        assert panel.status.text() == "Research cancelled."
        assert panel.result["scope_sha256"] == saved["scope_sha256"]
        readings = sorted((b-a)*1000 for a,b in zip(beats,beats[1:]))
        info = {"checks": checks, "gui_heartbeat_samples": len(readings),
                "gui_heartbeat_p95_ms": readings[math.ceil(len(readings)*.95)-1],
                "gui_heartbeat_max_ms": max(readings),
                "real_eligible_observations": panel.result["source_records"],
                "selected_holdout_count": 3473, "screenshots": sorted(path.name for path in output.glob("*.png"))}
        (output / "native-acceptance.json").write_text(json.dumps(info,indent=2),encoding="utf-8")
        print(json.dumps(info,indent=2),flush=True)
    finally:
        timer.stop()
        window.close()
        app.processEvents()



if __name__ == '__main__':
    main()




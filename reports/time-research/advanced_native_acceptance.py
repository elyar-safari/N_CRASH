from contextlib import closing
from pathlib import Path
from time import monotonic, perf_counter, sleep
import json
from math import ceil

from PySide6 import QtCore, QtTest, QtWidgets as Qt

from n_crash import experiments
from n_crash.datasets import create_dataset
from n_crash.gui import DATA, DATABASE, Window
from n_crash.research_data import microseconds
from n_crash.temporal_research import METHOD
from n_crash.time_research import TimeResearchEngine
from n_crash.v4_store import research_path
from n_crash.v4_verification import receipt


def main():
    source = Path("data/databases/capture.sqlite3").resolve()
    assert not DATABASE.exists() and DATA not in source.parents
    prep = perf_counter()
    data = create_dataset(source, research_path(DATABASE))
    preparation_seconds = perf_counter() - prep
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = Qt.QApplication([])
    app.setQuitOnLastWindowClosed(False)
    win = Window(v4=True)
    win.resize(1510, 925)
    win.show()
    desktop = win.v4
    panel = desktop.time_research
    panel.engine = TimeResearchEngine(source)
    intel = panel.intelligence
    checks = []
    beats = []
    heartbeat = QtCore.QTimer(timerType=QtCore.Qt.TimerType.PreciseTimer, interval=20)
    heartbeat.timeout.connect(lambda: beats.append(monotonic()))
    heartbeat.start()

    def wait(name, predicate, timeout=40):
        start = monotonic()
        while monotonic() - start < timeout:
            app.processEvents()
            if predicate():
                checks.append({"check": name, "seconds": monotonic() - start})
                return
            sleep(.01)
        raise AssertionError((name,panel.status.text(),intel.status.text()))

    def click(button):
        app.processEvents()
        assert button.isEnabled() and button.isVisible(),button.text()
        QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
        app.processEvents()

    def button(parent, name):
        return next(item for item in parent.findChildren(Qt.QPushButton) if item.isVisible() and item.text()==name)

    def shot(name):
        app.processEvents()
        assert win.grab().save(f"reports/time-research/{name}.png")

    try:
        wait("Windows desktop and research worker ready",lambda: desktop.ready and desktop.process and desktop.process.is_alive())
        win.open_page("Time Research")
        wait("Development snapshot reproduced",lambda: panel.result is not None and panel.cancel is None)
        assert panel.result["source_records"]==19390
        panel.tabs.setCurrentIndex(1)
        panel.view.setCurrentIndex(8)
        assert panel.heat.rowCount()==3 and panel.heat.columnCount()==21
        shot("07-minute-heatmap")
        panel.heat_selected(0, 1)
        wait("Minute heatmap opened actual observation page",lambda: panel.tabs.currentIndex()==4 and panel.cancel is None)
        assert panel.observations.rowCount()>0 and panel.observation_label.text()=="00"
        panel.tabs.setCurrentWidget(intel)
        wait("Saved development dataset available in Research Intelligence",lambda: intel.dataset.findData(data["id"])>=0)
        intel.dataset.setCurrentIndex(intel.dataset.findData(data["id"]))
        assert intel.dates[3].date().toString("yyyy-MM-dd")=="2026-11-28"
        panel.thresholds=(2.,3.)
        click(button(intel,"Queue batch"))
        wait("Temporal job persisted from the desktop",lambda: bool(intel.studies.currentData()))
        job=intel.studies.currentData()
        wait("Existing worker archived real-data batch",lambda: next(j["state"] for j in experiments.jobs(desktop.research) if j["id"]==job) == "completed")
        click(button(intel,"Refresh"))
        wait("Pattern list reopened from its immutable archive",lambda: intel.archive and intel.patterns.rowCount()==16)
        assert intel.archive["result"]["dataset"]["fingerprint"]==data["fingerprint"]
        intel.views.setCurrentIndex(1)
        indexes = intel.patterns.visualItemRect(intel.patterns.item(0,0))
        QtTest.QTest.mouseClick(intel.patterns.viewport(), QtCore.Qt.MouseButton.LeftButton,pos=indexes.center())
        wait("Pattern history reopened by stable ID",lambda: bool(intel.history))
        assert len(intel.history)==1
        shot("08-pattern-results")
        intel.views.setCurrentIndex(2)
        shot("09-pattern-stability")
        intel.views.setCurrentIndex(4)
        intel.regime_view.setCurrentIndex(1)
        assert intel.regime_chart.figure.series()
        shot("10-regime-timeline")
        click(button(intel,"Verification"))
        wait("Verification opened the same experiment",lambda: desktop.science.job.currentData()==job)
        click(button(desktop.science,"Verify experiment"))
        wait("Independent references passed on the archived batch",lambda: bool((receipt(desktop.research,job) or {}).get("passed")))
        proof=receipt(desktop.research,job)
        archive=experiments.read(desktop.research,job)
        findings=archive["result"]["calculation"]["findings"]
        assert proof["checks"]["temporal_research_references"]
        assert all(x["status"]=="Insufficient data" for x in findings["patterns"])
        assert findings["sequences"]["pairs"]==0 and findings["regimes"]["exploratory_detectors"]["status"]=="unavailable"
        win.open_page("Time Research")
        intel.tabs.setCurrentIndex(1)
        intel.views.setCurrentIndex(0)
        intel.refresh(selected_job=job)
        wait("Verified study reopened with a briefing",lambda: "Independent replay passed" in intel.summary.text())
        shot("11-research-briefing")
        intervals=sorted((right-left)*1000 for left,right in zip(beats,beats[1:]))
        result={"checks":checks,"p95_ms":intervals[ceil(.95*len(intervals))-1],"max_ms":intervals[-1],
                "samples":len(intervals),"preparation_seconds":preparation_seconds,"dataset_count":data["count"],
                "dataset_sha256":data["fingerprint"],"batch_seconds":archive["result"]["elapsed_seconds"],
                "result_sha256":archive["result_sha256"],"references":len(proof["references"]),
                "partitions":findings["partitions"],"grid_count":findings["grid_count"],
                "candidate_count":len(findings["patterns"]),"conclusion":findings["conclusion"],
                "sequences":findings["sequences"]["pairs"],"regime_status":findings["regimes"]["exploratory_detectors"]["status"]}
        Path("reports/time-research/advanced-native-acceptance.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
        print(json.dumps(result,indent=2),flush=True)
    finally:
        heartbeat.stop()
        win.close()
        app.processEvents()


if __name__ == "__main__":
    main()


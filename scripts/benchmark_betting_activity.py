"""Measure a native Betting Activity load from a read-only SQLite snapshot."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
from time import perf_counter
from unittest.mock import patch


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("disposable_data", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.disposable_data.exists() or args.output.exists():
        parser.error("Choose unused destinations for the disposable data and evidence.")
    args.snapshot = args.snapshot.resolve(strict=True)
    os.environ["N_CRASH_DATA_DIR"] = str(args.disposable_data.resolve())

    from PySide6 import QtCore, QtTest, QtWidgets as Qt

    from n_crash.betting_activity import activity_report
    from n_crash.gui import DATABASE, Window
    from n_crash.storage import initialize

    before = digest(args.snapshot)
    initialize(DATABASE)
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = Qt.QApplication([])
    window = Window(v4=True)
    window.show()
    app.setQuitOnLastWindowClosed(False)
    desktop = window.v4
    activity = desktop.quality.betting_activity
    samples = []
    launched, last_sample = None, None
    reset = perf_counter()
    timer = QtCore.QTimer(window, interval=16, timerType=QtCore.Qt.TimerType.PreciseTimer)
    result = {}

    def tick():
        nonlocal launched, last_sample
        now = perf_counter()
        if not window.isVisible() or now - reset > 120:
            app.exit(1)
        elif launched is None and desktop.ready:
            window.open_page("V4 Data Intelligence")
            desktop.quality.tabs.setCurrentWidget(activity)
            button = next(item for item in activity.findChildren(Qt.QPushButton) if item.text() == "Load betting activity")
            QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
            launched = last_sample = now
        elif launched is not None:
            samples.append((now - last_sample) * 1000)
            last_sample = now
            if activity.receipt is not None:
                ordered = sorted(samples)
                result.update(seconds=now - launched, heartbeat_samples=len(samples),
                              heartbeat_p95_ms=ordered[(len(ordered) - 1) * 95 // 100],
                              heartbeat_max_ms=max(ordered), on_bets=activity.receipt["target_counts"]["OnBets"],
                              qualified_rows=activity.receipt["qualified_betting_feature_rows"],
                              input_sha256=activity.receipt["input_sha256"])
                app.exit(0)

    timer.timeout.connect(tick)
    timer.start()
    def load_snapshot(_path, cutoff):
        return activity_report(args.snapshot, cutoff)

    # The input override applies only to this panel. All other services keep their disposable profile.
    with patch("n_crash.studio.v4_betting.activity_report", load_snapshot):
        code = app.exec()
    timer.stop()
    window.close()
    result["snapshot_unchanged"] = before == digest(args.snapshot)
    if code or not result["snapshot_unchanged"] or result.get("heartbeat_p95_ms", 100) >= 100 or not result.get("on_bets"):
        code = 1
    result["exit_code"] = code
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, allow_nan=False, indent=2)
    return code


if __name__ == "__main__":
    raise SystemExit(main())

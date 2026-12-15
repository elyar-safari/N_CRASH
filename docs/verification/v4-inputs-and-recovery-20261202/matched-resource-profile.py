"""Matched local Windows workload with an actual Studio window and research worker."""

from contextlib import closing
from dataclasses import asdict
from hashlib import file_digest
from http.server import ThreadingHTTPServer
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import statistics
import sys
from threading import Event, Thread
from time import perf_counter, sleep

import psutil


PROFILES = ("Low resource", "Balanced", "Performance")
RECEIPTS = 500
SEEDS = (301, 302, 303, 304, 305, 306)


def measured_milliseconds(function):
    start = perf_counter()
    result = function()
    return result, (perf_counter() - start) * 1000


def p95(points):
    return statistics.quantiles(points, n=100, method="inclusive")[94]


def digest(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def run(profile, fixture, root):
    root.mkdir()
    os.environ["N_CRASH_DATA_DIR"] = str(root.resolve())
    from PySide6 import QtCore, QtWidgets
    from n_crash import experiments, gui
    from n_crash.feed_rounds import store_cdp_rounds
    from n_crash.model_provenance import software_identity, state_digest
    from n_crash.reliability import browser_usage
    from n_crash.storage import connect, save_message, utc
    from n_crash.studio.v4_acceptance import FixtureHTTP
    from n_crash.v4_health import resources, save_resource_profile

    store = root / "databases"
    store.mkdir()
    capture = store / "capture.sqlite3"
    source_sha = digest(fixture)
    with closing(connect(fixture, read_only=True)) as old, closing(sqlite3.connect(capture)) as new:
        old.backup(new)
    selection = resources(profile)
    save_resource_profile(root / "research-v4/resources.json", selection)
    app = QtWidgets.QApplication([])
    window = gui.Window(v4=True)
    window.show()
    desktop = window.v4
    parent = psutil.Process()
    stop = Event()
    write_times, failures, heartbeats, chart_times, child_samples = [], [], [], [], []

    def wait(check, seconds=35):
        deadline = perf_counter() + seconds
        while perf_counter() < deadline:
            app.processEvents()
            if check():
                return
            sleep(.01)
        raise RuntimeError("The local Windows fixture did not finish preparing.")

    def ingest():
        try:
            with closing(connect(capture)) as db:
                with db:
                    session = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES (?,?,?)",
                                         ("live", utc(), "observing")).lastrowid
                    db.execute("INSERT INTO connections VALUES (?,?,?,?,?,NULL)",
                               (session, "matched-workload", None, "ws://127.0.0.1", utc()))
                for sequence in range(1, RECEIPTS+1):
                    if stop.wait(.027):
                        break

                    def commit():
                        with db:
                            now = utc()
                            payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [
                                {"l": 95000 + sequence, "f": 1.25 + (sequence % 29) / 10}]})
                            message = save_message(db, session, "matched-workload", sequence, now, "incoming",
                                                   payload, source="browser_cdp")
                            if message is not None:
                                store_cdp_rounds(db, session, message, now)

                    _, duration = measured_milliseconds(commit)
                    write_times.append(duration)
                    if sequence % 8 == 0:
                        window.rounds_committed.emit()
        except (ValueError, OSError, sqlite3.Error) as exception:
            failures.append(type(exception).__name__)

    worker = Thread(target=ingest, name="disposable-matched-ingress", daemon=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), FixtureHTTP) as server:
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            wait(lambda: desktop.ready and desktop.worker_limit.value == selection.ram_mib and
                 "SQLite connected" in window.stats_header.text())
            address = f"http://127.0.0.1:{server.server_port}"
            window.embedded_browser.address.setText(address)
            window.open_page("Built-in Browser")
            wait(lambda: window.embedded_browser.navigation == "Loaded" and browser_usage(parent)["children"] > 0)
            window.open_page("V4 Data Intelligence")
            quality = desktop.quality
            quality.audit()
            wait(lambda: quality.last is not None)
            quality.tabs.setCurrentWidget(quality.timeline)
            children_before = browser_usage(parent)
            worker_process = psutil.Process(desktop.process.pid)
            desktop_cpu_before = sum(parent.cpu_times()[:2])
            worker_cpu_before = sum(worker_process.cpu_times()[:2])
            jobs = [experiments.create(desktop.research, "Matched seeded workload", "simulation",
                                       config=experiments.Configuration(seed=seed, draws=400, size=256,
                                                                        numerical_threads=6))
                    for seed in SEEDS]
            loop = QtCore.QEventLoop()
            timer = QtCore.QTimer(interval=20, timerType=QtCore.Qt.TimerType.PreciseTimer)
            states = {}
            browser_replies = []
            overlap = False
            last_poll = started = previous = perf_counter()
            finished = None

            def tick():
                nonlocal previous, last_poll, overlap, finished
                now = perf_counter()
                heartbeats.append((now - previous) * 1000)
                previous = now
                if len(heartbeats) % 10 == 0:
                    def repaint():
                        metric = quality.timeline.metric
                        metric.setCurrentIndex((metric.currentIndex() + 1) % metric.count())
                        quality.timeline.chart.grab()

                    _, duration = measured_milliseconds(repaint)
                    chart_times.append(duration)
                if len(heartbeats) % 50 == 0:
                    window.embedded_browser.page.runJavaScript("document.body.clientWidth", browser_replies.append)
                if now - last_poll >= .35:
                    last_poll = now
                    states.update({item["id"]: item["state"] for item in experiments.jobs(desktop.research)})
                    child_samples.append(browser_usage(parent))
                    overlap |= "running" in states.values() and 0 < len(write_times) < RECEIPTS
                    if all(states.get(job) == "completed" for job in jobs) and finished is None:
                        finished = now - started
                if failures or "failed" in states.values() or now - started > 120 or (
                        finished is not None and len(write_times) == RECEIPTS):
                    loop.quit()

            timer.timeout.connect(tick)
            worker.start()
            for job in jobs:
                experiments.request(desktop.research, job, "queued")
            timer.start()
            loop.exec()
            timer.stop()
            assert not failures and len(write_times) == RECEIPTS and finished is not None and overlap, (
                failures, len(write_times), finished, overlap, states)
            assert desktop.process.pid == worker_process.pid and worker_process.is_running()
            returned = [experiments.read(desktop.research, job)["result"] for job in jobs]
            with closing(connect(capture, read_only=True)) as check:
                stored = check.execute("SELECT count(*) FROM raw_messages WHERE connection='matched-workload'").fetchone()[0]
                assert stored == RECEIPTS and check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert digest(fixture) == source_sha
            assert all(row["resource_allocation"]["numerical_thread_ceiling"] == selection.workers for row in returned)
            assert all(sample["children"] > 0 for sample in child_samples)
            browser_replies = [value for value in browser_replies if isinstance(value, (int, float)) and value > 0]
            assert len(browser_replies) >= 3
            result = {"build": software_identity(), "profile": profile, "configuration": asdict(selection),
                      "source_fixture_sha256": source_sha, "seeds": SEEDS, "verified_capture_writes": stored,
                      "completed_jobs": len(jobs), "processing_with_ingress": overlap, "queue_seconds": finished,
                      "heartbeat_samples": len(heartbeats), "gui_heartbeat_p95_ms": p95(heartbeats),
                      "write_p95_ms": p95(write_times), "chart_interactions": len(chart_times),
                      "chart_p95_ms": p95(chart_times), "chromium_before": children_before,
                      "chromium_peak_rss_bytes": max(sample["rss_bytes"] for sample in child_samples),
                      "chromium_loopback_probes_completed": len(browser_replies),
                      "desktop_cpu_seconds": sum(parent.cpu_times()[:2]) - desktop_cpu_before,
                      "worker_cpu_seconds": sum(worker_process.cpu_times()[:2]) - worker_cpu_before,
                      "worker_rss_bytes": worker_process.memory_info().rss,
                      "calculation_hashes": [state_digest(row["calculation"]) for row in returned]}
            (root / "receipt.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
        finally:
            stop.set()
            if worker.is_alive():
                worker.join(8)
            window.close()
            app.processEvents()
            server.shutdown()
            server_thread.join(5)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _, profile, fixture, target = sys.argv
    if profile not in PROFILES:
        raise SystemExit("Select a supported resource profile.")
    run(profile, Path(fixture), Path(target))

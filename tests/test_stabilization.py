from contextlib import closing
from pathlib import Path
from subprocess import PIPE, Popen
import json
import sys
from threading import Event

from n_crash.desktop_workers import CaptureWorker, DesktopJobs
from n_crash.exporting import sanitized_record
from n_crash.forecast_records import read_forecast_records
from n_crash.reliability import ReliabilityRecorder, database_health, day_summary
from n_crash.storage import connect, initialize, inspect_database


def test_capture_worker_cancels_and_clears_pairing():
    entered, cleared = Event(), Event()
    statuses = []
    capture = CaptureWorker()

    def work(stop):
        entered.set()
        assert stop.wait(3)

    assert capture.start(work, lambda: None, statuses.append, cleared.set)
    assert entered.wait(3)
    assert not capture.start(work, lambda: None, statuses.append, cleared.set)
    capture.request_stop(lambda callback: callback())
    capture.worker.join(3)
    assert not capture.running and cleared.is_set()
    assert statuses == ["Capture stopped"]


def test_studio_queue_bounds_and_cancels_pending_work():
    gate, entered, second = Event(), Event(), Event()
    queue = DesktopJobs(capacity=2)

    def running():
        entered.set()
        gate.wait(3)

    assert queue.submit(running, lambda _: None)
    assert entered.wait(3)
    assert queue.submit(second.set, lambda _: None)
    assert not queue.submit(lambda: None, lambda _: None)
    queue.shutdown()
    gate.set()
    assert not queue.submit(lambda: None, lambda _: None)
    assert not second.wait(.1)


def test_abrupt_process_exit_recovers_wal_without_uncommitted_write(tmp_path):
    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    program = """
import sqlite3,sys,threading
db=sqlite3.connect(sys.argv[1])
db.execute("INSERT INTO capture_sessions VALUES (901,'recorded','synthetic',NULL,'ended')")
db.commit()
db.execute("INSERT INTO capture_sessions VALUES (902,'recorded','synthetic',NULL,'ended')")
print('uncommitted',flush=True)
threading.Event().wait(15)
"""
    process = Popen([sys.executable, "-B", "-c", program, str(path)], stdout=PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == "uncommitted"
        process.kill()
        assert process.wait(5) != 0
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)
    assert inspect_database(path)["ok"]
    with closing(connect(path, read_only=True)) as db:
        assert [r[0] for r in db.execute("SELECT id FROM capture_sessions")] == [901]


def test_reliability_reports_only_aggregates_and_counts_completed_rows(tmp_path):
    class Process:
        def cpu_percent(self):
            return 0.
        def memory_info(self):
            return type("Info", (), {"rss": 100})()

    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    recorder = ReliabilityRecorder(path, tmp_path)
    recorder.beat()
    recorder.sample(Process())
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'recorded','synthetic',NULL,'ended')")
        db.execute("INSERT INTO rounds(session_id,round_id,first_seen,multiplier,evidence) "
                   "VALUES(1,'fixture-private-id','now',2.5,'fixture')")
    recorder.beat()
    recorder.event("disconnects")
    result = recorder.sample(Process())
    assert result["collector_disconnects_this_day"] == 1
    assert result["completed_rows_observed_this_day"] == 1
    assert result["gui_heartbeat_p95_ms"] is not None
    assert database_health(path)["latest_research_digest"] == "none"
    day = result["istanbul_day"]
    (tmp_path/f"{day}-fixture.json").write_text(json.dumps(result), encoding="utf-8")
    assert "fixture-private-id" not in json.dumps(result)
    assert day_summary(tmp_path, day)["completed_rows_observed_this_day"] == 1


def test_legacy_identifies_baseline_and_equal_experimental_point_without_rewriting(tmp_path):
    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES(1,'recorded','synthetic',NULL,'ended')")
        for ordinal, name, point in ((1, "Historical median", 1.94), (2, "Streak-adjusted median", 1.94), (3, None, None)):
            db.execute("""INSERT INTO round_forecasts(session_id,round_id,created,threshold,probability,method,
                trained_rounds,estimated_multiplier,baseline_multiplier,multiplier_method)
                VALUES(1,?,?,7,.1,'legacy',10,?,1.94,?)""", (str(ordinal), f"2026-11-27T13:00:0{ordinal}+00:00", point, name))
    output = list(read_forecast_records(path, include_legacy=True, versions=(), legacy_limit=3))
    assert [row["kind"] for row in output] == ["unavailable", "legacy-estimate", "legacy-baseline"]
    assert output[1]["record"]["estimated_multiplier"] == output[2]["record"]["estimated_multiplier"] == 1.94


def test_export_withholds_unknown_free_form_text_values():
    record = sanitized_record({"url": "wss://fixture.invalid/private/token",
                               "parsed": '{"note":"fixture-private-contact","event_code":2,"target":"OnCrash"}',
                               "payload": '{"account": {"email":"fixture-private-contact"}}'})
    assert "fixture-private" not in json.dumps(record)
    assert json.loads(record["parsed"]) == {"note":"[text withheld]","event_code":2,"target":"OnCrash"}
    assert record["url"] == "wss://fixture.invalid"

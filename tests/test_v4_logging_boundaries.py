from contextlib import closing
import json
from threading import Event
from types import SimpleNamespace
import sqlite3

from playwright.sync_api import Error
import pytest

from n_crash import browser, experiments
from n_crash.desktop_workers import CaptureWorker
from n_crash.diagnostics import (OBSERVATION_DATABASE_RETRY, application_history, audit_failure_text,
                                 log_application_error, record_renderer_failure, worker_history)
from n_crash.experiment_worker import run_worker
from n_crash.reliability import ReliabilityRecorder
from n_crash.storage import connect, initialize, utc
from n_crash.tab_capture import LocalRelay, TabCapture


CANARY = "fixture-secret-account-241"


def test_collector_database_retry_and_recovery_keep_private_resource_paths_out(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    status = []
    stop = Event()
    with closing(connect(path)) as db, closing(connect(path)) as writer:
        db.execute("PRAGMA busy_timeout=0")
        with db:
            session = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES ('live',?,'starting')",
                                 (utc(),)).lastrowid
        class Frame:
            url = "about:blank"
            parent_frame = None

            def is_detached(self):
                return False

        class Page:
            main_frame = Frame()
            frames = [main_frame]

            def __init__(self):
                self.events = {}
                self.waits = 0

            def on(self, name, action):
                self.events[name] = action

            def goto(self, *_args, **_kwargs):
                request = SimpleNamespace(url=f"https://fixture.invalid/{CANARY}.js?token={CANARY}", resource_type="script")
                self.events["request"](request)
                return SimpleNamespace(status=200)

            def is_closed(self):
                return False

            def get_by_text(self, *_args, **_kwargs):
                writer.execute("BEGIN IMMEDIATE")
                return SimpleNamespace(count=lambda: 0)

            def wait_for_timeout(self, _):
                self.waits += 1
                writer.rollback()
                if self.waits == 2:
                    stop.set()

        def attachment(_):
            raise Error(f"Injected private target error {CANARY}")

        browser.capture_page(SimpleNamespace(pages=[Page()], new_cdp_session=attachment), db, session, stop,
                             status.append, {"fixture.invalid"})
        assert OBSERVATION_DATABASE_RETRY in status
        errors = application_history(db.execute("SELECT observed,detail FROM application_errors"))
        assert {row["code"] for row in errors} == {"collector-write-recovered", "collector-queue-loss"}
        origin, = db.execute("SELECT origin FROM resource_observations").fetchone()
        assert origin == "https://fixture.invalid"
        assert CANARY not in repr(errors) + repr(status) + origin


def test_capture_worker_and_relay_use_fixed_failure_messages(tmp_path, capsys):
    messages = []
    worker = CaptureWorker()

    def fail(_):
        raise OSError(CANARY)

    assert worker.start(fail, lambda: None, messages.append, lambda: None)
    worker.worker.join(5)
    assert not worker.running
    assert messages[0].startswith("Capture failed · unavailable")
    with LocalRelay(("127.0.0.1", 0), None) as server:
        server.status = messages.append
        try:
            raise RuntimeError(CANARY)
        except RuntimeError:
            server.handle_error(None, ("127.0.0.1", 0))
    assert messages[-1] == "A Chrome tab relay request failed."
    assert CANARY not in repr(messages) + capsys.readouterr().err

    path = tmp_path / "capture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        session = db.execute("INSERT INTO capture_sessions(source,started,status) VALUES ('live',?,'starting')",
                             (utc(),)).lastrowid
        capture = TabCapture(db, messages.append)
        capture.session = session
        capture.record({"kind": "overflow", "detail": CANARY}, {})
        log_application_error(db, utc(), f"Untrusted application error {CANARY}")
    record_renderer_failure(path, "renderer-crashed")
    with closing(connect(path, read_only=True)) as db:
        stored = db.execute("SELECT observed,detail FROM application_errors ORDER BY id").fetchall()
        assert [entry["code"] for entry in application_history(stored)] == [
            "collector-buffer-overflow", "application-history", "renderer-crashed"]
        assert all(CANARY not in row["detail"] for row in stored)


def test_worker_progress_failure_recovery_and_legacy_log_projections(tmp_path, monkeypatch):
    path = tmp_path / "research.sqlite3"
    config = experiments.Configuration(draws=20)
    saved = experiments.create(path, "Preserved control", "simulation", config=config)
    experiments.request(path, saved, "queued")
    experiments.run_one(path)
    archive = experiments.read(path, saved)
    bad = experiments.create(path, "Failing control", "simulation", config=config)
    experiments.request(path, bad, "queued")
    calculate = experiments.calculate

    def fail(*args, callback, **kwargs):
        callback(.1, detail="Validating immutable data")
        callback(.2, detail=CANARY)
        raise sqlite3.DatabaseError(CANARY)

    monkeypatch.setattr(experiments, "calculate", fail)
    assert experiments.run_one(path) == bad
    with closing(connect(path, read_only=True)) as db:
        raw = [row[0] for row in db.execute(
            "SELECT detail FROM v4_experiment_events WHERE experiment=? ORDER BY sequence", (bad,))]
    assert "Validating immutable data" in raw and "Research calculation in progress." in raw
    assert "database-unavailable" in raw[-1] and CANARY not in str(raw)
    monkeypatch.setattr(experiments, "calculate", calculate)
    recovered = experiments.create(path, "Recovered control", "simulation", config=config)
    experiments.request(path, recovered, "queued")
    assert experiments.claim(path, "expired") == recovered
    with closing(connect(path)) as db, db:
        db.execute("UPDATE v4_experiments SET lease='2000-01-01T00:00:00+00:00' WHERE id=?", (recovered,))
        db.execute("DROP TRIGGER v4_events_no_update")
        db.execute("UPDATE v4_experiment_events SET detail=? WHERE experiment=? AND new_state='failed'",
                   (f"database-unavailable — {CANARY}", bad))
        db.execute("UPDATE v4_experiments SET detail=? WHERE id=?", (CANARY, bad))
    assert experiments.run_one(path) == recovered
    summary = worker_history(path)
    assert {row["code"] for row in summary} == {"worker-database-unavailable", "worker-lease-expired"}
    for public in (summary, experiments.jobs(path), experiments.read(path, bad)):
        assert CANARY not in str(public)
    assert experiments.read(path, saved) == archive
    with closing(connect(path, read_only=True)) as db:
        assert CANARY in db.execute("SELECT detail FROM v4_experiment_events WHERE experiment=? AND new_state='failed'",
                                    (bad,)).fetchone()[0]


def test_startup_and_audit_diagnostics_omit_private_exception_and_paths(tmp_path, monkeypatch, caplog):
    def fail(*_):
        raise OSError(f"C:\\private\\{CANARY}\\research.sqlite3")

    monkeypatch.setattr(experiments, "worker_loop", fail)
    for setting in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS"):
        monkeypatch.setenv(setting, "2")
    with pytest.raises(SystemExit) as closed:
        run_worker(tmp_path / "research.sqlite3", None, None, None)
    assert closed.value.code == 1
    assert "Research worker · unavailable" in caplog.text and CANARY not in caplog.text
    with pytest.raises(OSError) as error:
        fail()
    text = audit_failure_text(error.value)
    assert text.startswith("unavailable") and CANARY not in text and "Traceback" not in text


def test_reliability_report_records_known_state_and_redacts_publisher_error(tmp_path, monkeypatch, caplog):
    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    directory = tmp_path / "reliability"
    recorder = ReliabilityRecorder(capture, directory)
    recorder.connection(CANARY)
    recorder.close()
    recorder._run()
    payload = json.loads(next(directory.glob("*.json")).read_bytes())
    assert payload["collector_status"] == "unknown"
    assert CANARY not in str(payload)

    def denied(*_):
        raise PermissionError(CANARY)

    monkeypatch.setattr(recorder, "sample", denied)
    recorder._run()
    assert "Could not publish the sanitized reliability summary." in caplog.text
    assert CANARY not in caplog.text

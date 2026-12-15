"""Session-scoped, observation-only reliability reports from a read-only database."""

from collections import deque
from contextlib import closing
from datetime import date
import json
import logging
from pathlib import Path
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from .istanbul import istanbul
from .leakage import intact_record
from .storage import connect, utc


def database_health(path):
    with closing(connect(path, read_only=True)) as db:
        db.execute("BEGIN")
        rounds = db.execute("""SELECT count(multiplier),
            count(CASE WHEN started IS NOT NULL AND multiplier IS NULL THEN 1 END) FROM rounds""").fetchone()
        duplicates = db.execute("""SELECT coalesce(sum(n-1),0) FROM (
            SELECT count(*) n FROM rounds r JOIN capture_sessions s ON s.id=r.session_id
            WHERE s.source='live' AND r.multiplier IS NOT NULL GROUP BY r.round_id HAVING count(*)>1)""").fetchone()[0]
        archive = db.execute("""SELECT * FROM research_runs
            WHERE model_version IN ('formula-catalog-1','formula-lab-1','adaptive-time-1') ORDER BY rowid DESC LIMIT 1""")
        latest = archive.fetchone()
        return {"completed_rows_total": rounds[0], "started_without_result": rounds[1], "duplicate_round_rows": duplicates,
                "latest_research_digest": "none" if latest is None else "valid" if intact_record(latest) else "invalid"}


def browser_usage(process):
    """Cumulative CPU and current RSS for embedded Chromium children."""
    if not hasattr(process, "children"):
        return {}
    import psutil

    cpu, rss, count = 0., 0, 0
    for child in process.children(recursive=True):
        try:
            if child.name().casefold() != "qtwebengineprocess.exe":
                continue
            times = child.cpu_times()
            cpu += times.user + times.system
            rss += child.memory_info().rss
            count += 1
        except (psutil.Error, OSError):
            continue
    return {"children": count, "cpu_seconds_current_children": round(cpu, 3), "rss_bytes": rss}


class ReliabilityRecorder:
    def __init__(self, database, directory, *, interval=60.0, timings=None):
        self.database = database
        self.directory = Path(directory)
        self.interval = interval
        self.session = uuid4().hex[:16]
        self.started = monotonic()
        self.lock = Lock()
        self.done = Event()
        self.heartbeats = deque(maxlen=4096)
        self.last_beat = None
        self.disconnects = 0
        self.errors = 0
        self.completed = None
        self.report_day = None
        self.day_start = self.started
        self.base_disconnects = 0
        self.base_errors = 0
        self.day_completed = 0
        self.timings = timings
        self.collector = "idle"
        self.connected_at = None
        self.connected_seconds = 0.
        self.interrupted_at = None
        self.recoveries = 0
        self.last_recovery_seconds = None
        self.latest = None
        self.worker = Thread(target=self._run, name="studio-reliability")

    def start(self):
        self.worker.start()

    def close(self):
        self.done.set()

    def beat(self):
        now = monotonic()
        with self.lock:
            if self.last_beat is not None:
                self.heartbeats.append((now-self.last_beat)*1000)
            self.last_beat = now

    def event(self, metric):
        if metric not in ("disconnects", "errors"):
            raise ValueError("Unknown observation counter")
        with self.lock:
            setattr(self, metric, getattr(self, metric)+1)

    def connection(self, status):
        if status not in ("idle", "connected", "error", "waiting", "reconnecting", "disconnected", "unknown"):
            status = "unknown"
        with self.lock:
            if self.collector == status:
                return
            now = monotonic()
            if self.connected_at is not None:
                self.connected_seconds += now - self.connected_at
                self.connected_at = None
                self.interrupted_at = now
            if status == "connected":
                self.connected_at = now
                if self.interrupted_at is not None:
                    self.last_recovery_seconds = now - self.interrupted_at
                    self.recoveries += 1
                    self.interrupted_at = None
            elif status == "idle":
                self.interrupted_at = None
            self.collector = status

    def progress(self):
        with self.lock:
            status, summary = self.collector, self.latest
        if summary is None:
            return f"Observation active · collector {status} · waiting for first sample"
        return (f'Observation active · collector {status} · {summary["uptime_seconds"]:.0f} s · '
                f'{summary["completed_rows_observed_this_day"]:,} completed rows observed this day')

    def sample(self, process):
        captured = utc()
        day = istanbul(captured).date()
        metrics = {}
        try:
            metrics = (self.timings.call("reliability-db", database_health, self.database)
                       if self.timings else database_health(self.database))
        except (OSError, sqlite3.Error, ValueError):
            self.event("errors")
        with self.lock:
            beats = sorted(self.heartbeats)
            disconnects, errors, collector = self.disconnects, self.errors, self.collector
            now = monotonic()
            connected = self.connected_seconds + (now - self.connected_at if self.connected_at is not None else 0.)
            interrupted = now - self.interrupted_at if self.interrupted_at is not None else None
            recoveries, last_recovery = self.recoveries, self.last_recovery_seconds
        if day != self.report_day:
            if self.report_day is not None:
                self.day_start = now
                self.base_disconnects, self.base_errors = disconnects, errors
            self.report_day = day
            self.day_completed = 0
        if "completed_rows_total" in metrics:
            completed = metrics["completed_rows_total"]
            if self.completed is not None:
                self.day_completed += max(0, completed-self.completed)
            self.completed = completed
        return {"schema": "studio-reliability-1", "session": self.session, "istanbul_day": day.isoformat(),
                "observed_at_utc": captured, "uptime_seconds": round(now-self.started, 2),
                "seconds_observed_this_day": round(now-self.day_start, 2),
                "completed_rows_observed_this_day": self.day_completed,
                "collector_disconnects_this_day": disconnects-self.base_disconnects,
                "database_or_worker_errors_this_day": errors-self.base_errors,
                "gui_heartbeat_p95_ms": round(beats[int(.95*(len(beats)-1))], 3) if beats else None,
                "gui_heartbeat_sample_count": len(beats),
                "process_cpu_pct": process.cpu_percent(), "process_rss_bytes": process.memory_info().rss,
                "collector_status": collector, "collector_connected_seconds_this_process": round(connected, 3),
                "collector_recoveries_this_process": recoveries, "collector_last_recovery_seconds": last_recovery,
                "collector_open_interruption_seconds": interrupted, "browser_resources": browser_usage(process),
                "worker_resources": self.timings.snapshot() if self.timings else {}, **metrics}

    def _run(self):
        import psutil

        proc = psutil.Process()
        proc.cpu_percent()
        stopping = False
        while True:
            try:
                summary = self.sample(proc)
                self.directory.mkdir(parents=True, exist_ok=True)
                path = self.directory / f"{summary['istanbul_day']}-{self.session}.json"
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
                temp.replace(path)
                with self.lock:
                    self.latest = summary
            except (OSError, psutil.Error):
                logging.getLogger(__name__).warning("Could not publish the sanitized reliability summary.")
            if stopping:
                return
            stopping = self.done.wait(self.interval)


def day_summary(directory, day):
    day = date.fromisoformat(day).isoformat()
    records = [json.loads(path.read_text(encoding="utf-8")) for path in Path(directory).glob(f"{day}-*.json")]
    return {"schema": "studio-reliability-day-1", "istanbul_day": day, "sessions": len(records),
            **{field: sum(record[field] for record in records) for field in
               ("seconds_observed_this_day", "completed_rows_observed_this_day",
                "collector_disconnects_this_day", "database_or_worker_errors_this_day")},
            "max_reported_heartbeat_p95_ms": max((r["gui_heartbeat_p95_ms"] for r in records
                                                  if r["gui_heartbeat_p95_ms"] is not None), default=None),
            "max_latest_cpu_pct": max((r["process_cpu_pct"] for r in records), default=None),
            "max_latest_rss_bytes": max((r["process_rss_bytes"] for r in records), default=None),
            "max_latest_collector_recovery_seconds": max((value for r in records
                if (value := r.get("collector_last_recovery_seconds")) is not None), default=None),
            "max_reported_missing_results": max((r["started_without_result"] for r in records
                                                  if "started_without_result" in r), default=None),
            "max_reported_duplicate_rows": max((r["duplicate_round_rows"] for r in records
                                                 if "duplicate_round_rows" in r), default=None),
            "latest_research_integrity_reports": {
                state: sum(r.get("latest_research_digest") == state for r in records)
                for state in ("valid", "invalid", "none")}}


if __name__ == "__main__":
    import argparse
    from .storage import DATA

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("istanbul_day")
    parser.add_argument("--directory", type=Path, default=DATA / "reliability")
    args = parser.parse_args()
    print(json.dumps(day_summary(args.directory, args.istanbul_day), indent=2, allow_nan=False))

"""Bounded local timing and failure information safe for display and export."""

from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import sqlite3
import re
from threading import Lock
from time import perf_counter, thread_time
from traceback import walk_tb

from .export_io import ExportWriteError
from .research_control import ResearchCancelled


@dataclass(frozen=True)
class Failure:
    code: str
    detail: str


class InsufficientData(ValueError):
    """A calculation lacks an eligible input cohort."""

    def __init__(self, message, *, minimum=None):
        super().__init__(message)
        self.minimum = minimum


class InvalidProvenance(ValueError):
    """A saved or reconstructed input fails its historical checks."""


WORKER_FAILURE_DETAILS = {
    "missing-dependency": "Required research dependency is unavailable. Check the build configuration.",
    "memory-exhausted": "A memory allocation failed. Check the worker commit budget and retry.",
    "numerical-failure": "Fit or evaluation did not produce a stable result. Check input ranges and sample size.",
    "unsupported-method": "This runtime cannot execute the requested method.",
    "insufficient-data": "The training cohort lacks the observations required to fit this method.",
    "invalid-provenance": "Saved inputs could not be reproduced. Check the archive and dataset fingerprints.",
    "invalid-input": "Input values or available history do not meet this method's requirements.",
    "export-write-failed": "Report export could not be written. Choose a writable destination and retry.",
    "database-busy": "The local database is busy. Retry after the current operation finishes.",
    "database-unavailable": "The local database could not be read or written. Check database integrity and retry.",
    "unavailable": "Storage or a local dependency could not be opened. Check database integrity and retry.",
}
UNEXPECTED_CALCULATION_FAILURE = "Calculation stopped unexpectedly. Retry with a local fixture and check the diagnostics."


def calculation_failure(error):
    if isinstance(error, ResearchCancelled):
        return Failure("cancelled", "Research cancelled at a checkpoint.")
    if isinstance(error, ImportError):
        return Failure("missing-dependency", WORKER_FAILURE_DETAILS["missing-dependency"])
    if isinstance(error, MemoryError) or (isinstance(error, OSError) and getattr(error, "winerror", None) in (8, 14, 1455)):
        return Failure("memory-exhausted", WORKER_FAILURE_DETAILS["memory-exhausted"])
    if isinstance(error, (ArithmeticError, TimeoutError)) or type(error).__name__ == "LinAlgError":
        return Failure("numerical-failure", WORKER_FAILURE_DETAILS["numerical-failure"])
    if isinstance(error, NotImplementedError):
        return Failure("unsupported-method", WORKER_FAILURE_DETAILS["unsupported-method"])
    if isinstance(error, InsufficientData):
        if type(error.minimum) is int and error.minimum > 0:
            return Failure("insufficient-data", f"Collect at least {error.minimum} verified, timed rounds before fitting.")
        return Failure("insufficient-data", WORKER_FAILURE_DETAILS["insufficient-data"])
    if isinstance(error, InvalidProvenance):
        return Failure("invalid-provenance", WORKER_FAILURE_DETAILS["invalid-provenance"])
    if isinstance(error, ValueError):
        return Failure("invalid-input", WORKER_FAILURE_DETAILS["invalid-input"])
    if isinstance(error, ExportWriteError):
        return Failure("export-write-failed", WORKER_FAILURE_DETAILS["export-write-failed"])
    if isinstance(error, sqlite3.Error):
        code = (getattr(error, "sqlite_errorcode", 0) or 0) & 0xff
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return Failure("database-busy", WORKER_FAILURE_DETAILS["database-busy"])
        return Failure("database-unavailable", WORKER_FAILURE_DETAILS["database-unavailable"])
    if isinstance(error, OSError):
        return Failure("unavailable", WORKER_FAILURE_DETAILS["unavailable"])
    return Failure("unavailable", UNEXPECTED_CALCULATION_FAILURE)


def audit_failure_text(error):
    failure = calculation_failure(error)
    lines = [f"{failure.code} · {failure.detail}"]
    for frame, line in walk_tb(error.__traceback__):
        module = frame.f_globals.get("__name__", "")
        if re.fullmatch(r"n_crash(?:\.[a-z_0-9]+)+", module):
            lines.append(f"{module} · line {line}")
    return "\n".join(lines) + "\n"


OBSERVATION_DATABASE_RETRY = "Observation database write delayed. Pending receipts will be retried."

_BROWSER_ERRORS = ("ABORTED|NAME_NOT_RESOLVED|CONNECTION_CLOSED|CONNECTION_RESET|CONNECTION_REFUSED|"
                   "CONNECTION_TIMED_OUT|INTERNET_DISCONNECTED|NETWORK_CHANGED|TIMED_OUT")
RENDERER_FAILURES = {
    "renderer-crashed": "The browser renderer crashed. Reload the page to start a new renderer.",
    "renderer-killed": "The browser renderer was terminated. Reload the page to start a new renderer.",
    "renderer-abnormal-exit": "The browser renderer ended unexpectedly. Reload the page to recover.",
}
_CAPTURE_CODES = {
    "Browser operation failed. Retrying in 5 seconds.": "collector-browser-retry",
    "Capture worker stopped after an internal error": "collector-stopped",
    "Chrome tab capture buffer overflowed": "collector-buffer-overflow",
    OBSERVATION_DATABASE_RETRY: "collector-write-delayed",
    "Browser reported a WebSocket frame error": "collector-frame-error",
}
_APPLICATION_WITHHELD = "Historical application error · private diagnostic detail withheld."
WORKER_LEASE_EXPIRED = "Worker lease expired. Persisted progress retained."
_WORKER_ACTIVITIES = frozenset((
    "Initializing the selected discovery backend", "Validating immutable data", "Saving discovery diagnostics and evidence",
    "Starting isolated PySR source runtime", "Initializing local Julia", "Searching with PySR",
    "PySR returned its equation table", "Searching with the local PySR adapter", "Searching with the local gplearn adapter",
))
DISCOVERY_FAILED = "Discovery did not complete. Open the archived diagnostics for details."


def worker_activity(detail):
    if isinstance(detail, str) and (detail in _WORKER_ACTIVITIES or re.fullmatch(
            r"Searching with (?:Native|gplearn|PySR) · [0-9]{1,4} expressions evaluated|"
            r"Evaluating · [0-9]{1,4} expressions searched", detail)):
        return detail
    return "Research calculation in progress."


def public_worker_failure(detail):
    code, _, text = (detail or "").partition(" — ")
    if code == "plan-budget":
        return "Research plan calculation time budget expired."
    if code == "insufficient-data" and re.fullmatch(
            r"Collect at least [1-9][0-9]{0,8} verified, timed rounds before fitting\.", text):
        return detail
    if code == "unavailable" and text == UNEXPECTED_CALCULATION_FAILURE:
        return detail
    if code in WORKER_FAILURE_DETAILS:
        return f"{code} — {WORKER_FAILURE_DETAILS[code]}"
    return DISCOVERY_FAILED if detail == DISCOVERY_FAILED else "Research task failed. Open its archived diagnostics."


def browser_retry_detail(error):
    code = re.search(rf"\bnet::ERR_(?:{_BROWSER_ERRORS})\b", str(error))
    return f"{code[0] if code else 'Browser operation failed'}. Retrying in 5 seconds."


def public_error_detail(detail):
    return application_failure(detail)[2]


def application_failure(detail):
    if detail in RENDERER_FAILURES:
        return "Renderer", detail, RENDERER_FAILURES[detail]
    if detail in _CAPTURE_CODES:
        return "Collector", _CAPTURE_CODES[detail], detail
    if re.fullmatch(rf"net::ERR_(?:{_BROWSER_ERRORS})\. Retrying in 5 seconds\.", detail or ""):
        return "Collector", "collector-browser-retry", detail
    if re.fullmatch(r"Observation database recovered after [1-9][0-9]{0,11} write failures?\.", detail or ""):
        return "Collector", "collector-write-recovered", detail
    if re.fullmatch(r"Queue drops: [0-9]{1,12}; target attachment errors: [0-9]{1,12}", detail or ""):
        return "Collector", "collector-queue-loss", detail
    if detail in ("Target displays a page-not-found screen. Waiting in Google Chrome.",
                  "Target displays a page-not-found screen. Waiting in Microsoft Edge."):
        return "Collector", "collector-route-unavailable", detail
    return "Application", "application-history", _APPLICATION_WITHHELD


def log_application_error(db, observed, detail, *, session=None):
    """Store an allowlisted diagnostic or a fixed redaction marker."""
    _, code, description = application_failure(detail)
    persisted = code if code in RENDERER_FAILURES else description
    db.execute("INSERT INTO application_errors(session_id,observed,detail) VALUES (?,?,?)",
               (session, observed, persisted))


def diagnostic_time(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc).isoformat() if stamp.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def application_history(rows):
    history = []
    for observed, detail in rows:
        if observed := diagnostic_time(observed):
            source, code, safe_detail = application_failure(detail)
            history.append(dict(at=observed, source=source, code=code, detail=safe_detail))
    return history


def worker_history(path, *, limit=10):
    from contextlib import closing

    from .storage import connect

    if not path.is_file():
        return []
    with closing(connect(path, read_only=True)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            return []
        rows = db.execute("""SELECT created,new_state,detail FROM (
                               SELECT created,new_state,detail,sequence FROM v4_experiment_events
                               ORDER BY sequence DESC LIMIT 1024
                             ) WHERE new_state='failed' OR detail=? ORDER BY sequence DESC LIMIT ?""",
                          (WORKER_LEASE_EXPIRED, limit)).fetchall()
    history = []
    for observed, state, detail in rows:
        if observed := diagnostic_time(observed):
            if detail == WORKER_LEASE_EXPIRED and state in ("queued", "cancelled", "completed"):
                code, summary = "worker-lease-expired", WORKER_LEASE_EXPIRED
            else:
                original = (detail or "").partition(" — ")[0]
                code = f"worker-{original}" if original in WORKER_FAILURE_DETAILS else "worker-failed"
                summary = "A scheduled research task failed. Open the saved experiment for its archived state."
            history.append(dict(at=observed, source="Worker", code=code, detail=summary))
    return history


def record_renderer_failure(path, code):
    from contextlib import closing

    from .storage import connect, utc

    if code not in RENDERER_FAILURES:
        raise ValueError("Unknown renderer failure code.")
    with closing(connect(path)) as db, db:
        log_application_error(db, utc(), code)


class Timings:
    def __init__(self):
        self.lock = Lock()
        self.measurements = defaultdict(lambda: deque(maxlen=512))
        self.queues = {}

    def queue(self, name, size):
        with self.lock:
            self.queues[name] = size

    def call(self, name, action, *args, **kwargs):
        with self.measure(name):
            return action(*args, **kwargs)

    @contextmanager
    def measure(self, name):
        wall, cpu = perf_counter(), thread_time()
        try:
            yield
        finally:
            sample = ((perf_counter() - wall) * 1000, (thread_time() - cpu) * 1000)
            with self.lock:
                self.measurements[name].append(sample)

    def snapshot(self):
        with self.lock:
            queues = self.queues.copy()
            samples = {name: tuple(values) for name, values in self.measurements.items()}
        return {"queue_depth": queues, "timings": {
            name: {"samples": len(values), "wall_p95_ms": round(sorted(v[0] for v in values)[int(.95*(len(values)-1))], 3),
                   "thread_cpu_ms": round(sum(v[1] for v in values), 3)}
            for name, values in samples.items()}}

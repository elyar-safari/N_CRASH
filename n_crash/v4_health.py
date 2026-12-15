"""Resource measurements and safe SQLite snapshot/restore for Studio."""

from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import file_digest
import json
import re
import shutil
import sqlite3
import subprocess
from time import monotonic, perf_counter
from uuid import uuid4

import psutil

from .diagnostics import application_history, worker_history
from .istanbul import istanbul
from .reliability import browser_usage, database_health, day_summary
from .storage import connect, utc


@dataclass(frozen=True)
class Resources:
    workers: int
    ram_mib: int
    cache_mib: int
    gpu_mib: int = 0
    concurrency: int = 1

    def validate(self):
        cpu = psutil.cpu_count() or 1
        ram = psutil.virtual_memory().total // 2**20
        if (not 1 <= self.workers <= cpu or not 128 <= self.ram_mib <= ram
                or not 16 <= self.cache_mib <= self.ram_mib or not 0 <= self.gpu_mib <= 4096
                or self.concurrency != 1):
            raise ValueError("Choose resource budgets within available hardware and one concurrent research job.")

    def ready(self):
        available = psutil.virtual_memory().available // 2**20
        return available >= self.ram_mib

    @property
    def idle_poll_seconds(self):
        return 5 if self.workers == 1 and self.ram_mib <= 256 else 2


def resources(name):
    cpu = psutil.cpu_count(logical=False) or 1
    ram = psutil.virtual_memory().total // 2**20
    profiles = {"Low resource": (1, 256, 32), "Balanced": (min(2, cpu), 512, 128),
                "Performance": (max(1, min(6, cpu - 2)), 1024, 256)}
    workers, memory, cache = profiles[name]
    return Resources(workers, min(memory, max(128, ram // 8)), min(cache, max(32, ram // 16)))


def gpu_status():
    utility = shutil.which("nvidia-smi")
    if utility is None:
        return {"available": False, "backend": "CPU"}
    command = [utility, "--query-gpu=name,driver_version,memory.total,memory.used,utilization.gpu",
               "--format=csv,noheader,nounits"]
    try:
        output = subprocess.run(command, check=True, capture_output=True, encoding="utf-8", errors="replace", timeout=3,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, driver, capacity, used, utilization = [field.strip() for field in output.splitlines()[0].split(",")]
        numeric = lambda value: int(value) if value.isdecimal() else None
        return {"available": True, "name": name, "driver": driver, "capacity_mib": numeric(capacity),
                "used_mib": numeric(used), "utilization_percent": numeric(utilization), "backend": "CPU"}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {"available": False, "backend": "CPU"}


class Health:
    def __init__(self):
        self.process = psutil.Process()
        self.process.cpu_percent()
        self.started = monotonic()
        self.next_gpu = 0.
        self.gpu = None
        self.gpu_sampled_at = None
        self.worker = None

    def sample(self, capture, research, backups, *, timings=None, collector="idle", worker_pid=None, worker_limit=None):
        start = perf_counter()
        with closing(connect(capture, read_only=True)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            last_round = db.execute("""SELECT first_seen FROM rounds
                WHERE multiplier IS NOT NULL ORDER BY first_seen DESC LIMIT 1""").fetchone()
            errors = application_history(db.execute("SELECT observed,detail FROM application_errors ORDER BY id DESC LIMIT 30"))
        db_ms = (perf_counter() - start) * 1000
        now = monotonic()
        if now >= self.next_gpu:
            self.gpu = gpu_status()
            self.gpu_sampled_at = utc()
            self.next_gpu = now + 20
        from .experiments import jobs

        current = jobs(research)
        failures = sorted((*errors, *worker_history(research)), key=lambda row: row["at"], reverse=True)
        states = {state: sum(item["state"] == state for item in current) for state in
                  ("queued", "running", "completed", "verified", "failed")}
        previous = list_backups(backups)
        worker_report = None
        if worker_pid:
            try:
                if self.worker is None or self.worker.pid != worker_pid:
                    self.worker = psutil.Process(worker_pid)
                    self.worker.cpu_percent()
                measured = self.worker.memory_info()
                worker_report = {"cpu_percent": self.worker.cpu_percent(), "rss_bytes": measured.rss,
                                 "private_commit_bytes": getattr(measured, "private", None)}
            except psutil.Error:
                self.worker = None
        application = self.process.memory_info()
        browser = browser_usage(self.process)
        tracked_rss = application.rss + (worker_report or {}).get("rss_bytes", 0) + browser.get("rss_bytes", 0)
        return {"uptime_seconds": now - self.started, "cpu_percent": self.process.cpu_percent(),
                "process_rss_bytes": application.rss, "process_private_commit_bytes": getattr(application, "private", None),
                "browser_children": browser, "tracked_rss_sum_bytes": tracked_rss,
                "worker_limit_status_mib": worker_limit,
                "cpu_logical": psutil.cpu_count(), "ram_available_bytes": psutil.virtual_memory().available,
                "gpu": self.gpu, "gpu_sampled_at": self.gpu_sampled_at, "collector": collector, "database_schema": version,
                "database_bytes": capture.stat().st_size, "database_read_probe_ms": db_ms,
                "disk_free_bytes": shutil.disk_usage(capture.parent).free, "recent_errors": errors[:10],
                "failure_history": failures,
                "latest_completed_receipt": last_round[0] if last_round else None,
                "last_backup": previous[0]["created"] if previous else None, "experiments": states, "worker": worker_report,
                "timings": timings.snapshot() if timings else {}}


def sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify_database(path):
    with closing(connect(path, read_only=True)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if db.execute("PRAGMA integrity_check").fetchall()[0][0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("The database did not pass verification.")
        return version


def _snapshot(source, destination):
    if not source.is_file() or source.resolve() == destination.resolve():
        raise ValueError("Select an existing source and a new destination.")
    with destination.open("xb"):
        pass
    try:
        with closing(connect(source, read_only=True)) as db, closing(sqlite3.connect(destination)) as copy:
            # Pin the read snapshot so incoming WAL commits cannot restart the copy.
            db.execute("BEGIN")
            db.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone()
            db.backup(copy, pages=256, sleep=.05)
            copy.execute("PRAGMA journal_mode=DELETE").fetchall()
        version = verify_database(destination)
        return {"file": destination.name, "bytes": destination.stat().st_size, "schema": version,
                "sha256": sha256(destination), "integrity": "ok"}
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def create_backup(directory, capture, research=None):
    directory.mkdir(parents=True, exist_ok=True)
    created = utc()
    identifier = f"{created[:10]}-{uuid4().hex}"
    folder = directory / identifier
    folder.mkdir()
    try:
        files = {"capture": _snapshot(capture, folder / "capture.sqlite3")}
        if research is not None and research.is_file():
            files["research"] = _snapshot(research, folder / "research.sqlite3")
        receipt = {"id": identifier, "created": created, "databases": files}
        with (folder / "manifest.json").open("x", encoding="utf-8") as stream:
            json.dump(receipt, stream, indent=2)
        return receipt
    except Exception:
        for name in ("capture.sqlite3", "research.sqlite3", "manifest.json"):
            (folder / name).unlink(missing_ok=True)
        folder.rmdir()
        raise


def list_backups(directory):
    results = []
    for file in directory.glob("*/manifest.json"):
        try:
            manifest = json.loads(file.read_text(encoding="utf-8"))
            if (manifest["id"] == file.parent.name and "capture" in manifest["databases"]
                    and isinstance(manifest["created"], str) and not file.parent.is_symlink()):
                istanbul(manifest["created"])
                results.append(manifest)
        except (ValueError, KeyError, TypeError, OSError):
            continue
    return sorted(results, key=lambda item: item["created"], reverse=True)


def restore(directory, identifier, kind, destination):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{32}", identifier) or kind not in ("capture", "research"):
        raise ValueError("Select a managed backup and database.")
    backup = directory / identifier / f"{kind}.sqlite3"
    metadata = next((record for record in list_backups(directory) if record["id"] == identifier), None)
    if metadata is None or kind not in metadata["databases"] or sha256(backup) != metadata["databases"][kind]["sha256"]:
        raise ValueError("Backup fingerprint does not match its manifest.")
    result = _snapshot(backup, destination)
    if result["schema"] != metadata["databases"][kind]["schema"]:
        raise ValueError("Restored database schema did not match its verified backup.")
    return result


def maintain_backups(directory, capture, research, cadence, retain=5):
    if cadence not in ("Off", "Daily", "Weekly") or type(retain) is not int or not 1 <= retain <= 30:
        raise ValueError("Choose a backup schedule and retention count from 1 to 30.")
    if cadence == "Off":
        return None
    previous = list_backups(directory)
    days = (istanbul(utc()).date() - istanbul(previous[0]["created"]).date()).days if previous else None
    if days is not None and days < (1 if cadence == "Daily" else 7):
        return None
    manifest = create_backup(directory, capture, research)
    allowed = {"capture.sqlite3", "research.sqlite3", "manifest.json"}
    for old in previous[retain - 1:]:
        folder = directory / old["id"]
        if folder.resolve().parent == directory.resolve() and not folder.is_symlink():
            contents = tuple(folder.iterdir())
            if all(item.name in allowed and item.is_file() and not item.is_symlink() for item in contents):
                for item in contents:
                    item.unlink()
                folder.rmdir()
    return manifest


def observation_summary(capture, directory, start):
    from datetime import date, timedelta

    first = date.fromisoformat(start)
    return {"latest_capture": database_health(capture),
            "seven_istanbul_days": [day_summary(directory, (first + timedelta(days=offset)).isoformat())
                                    for offset in range(7)]}


def load_resource_profile(path):
    return Resources(**json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else resources("Balanced")


def save_resource_profile(path, profile):
    profile.validate()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(asdict(profile)), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)

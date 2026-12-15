"""Host resource policy for the isolated AI provider process tree."""

from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from .windows_job import MIB


MEMORY_PRESETS = (1024, 1536, 2048, 3072)
DEFAULT_MEMORY_MIB = 1536
HOST_RESERVE_MIB = 512
MAX_CONCURRENT_TASKS = 1
MAX_ATTEMPTS = 6
MAX_ITERATIONS = 3


def host_available_mib():
    import psutil

    return psutil.virtual_memory().available // MIB


def validate_memory(mib):
    if type(mib) is not int or mib not in MEMORY_PRESETS:
        raise ValueError("Choose a supported AI provider memory limit.")


def require_available(mib):
    validate_memory(mib)
    available = host_available_mib()
    if available < mib + HOST_RESERVE_MIB:
        raise ValueError(f"AI provider needs {mib} MiB plus {HOST_RESERVE_MIB} MiB for Windows. "
                         f"{available} MiB is available. Close other apps or select a lower limit.")
    return available


def read_memory(path):
    try:
        settings = json.loads(path.read_bytes())
        chosen = settings["memory_limit_mib"]
        validate_memory(chosen)
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_MEMORY_MIB
    return chosen


def save_memory(path, mib):
    require_available(mib)
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".provider-resources-", dir=path.parent) as scratch:
        temporary = Path(scratch) / path.name
        temporary.write_text(json.dumps({"version": 1, "memory_limit_mib": mib}) + "\n", encoding="utf-8")
        temporary.replace(path)


@dataclass(frozen=True)
class MemorySample:
    limit_mib: int
    available_mib: int
    committed_bytes: int | None = None
    peak_bytes: int | None = None


class ProviderMemoryMonitor:
    def __init__(self):
        self._lock = Lock()
        self._latest = None

    def record(self, sample):
        with self._lock:
            self._latest = sample

    def latest(self):
        with self._lock:
            return self._latest

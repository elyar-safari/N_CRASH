"""Verify cooperative cancellation in the actual packaged worker on a disposable archive."""

import argparse
import ctypes
from ctypes import wintypes
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
from time import monotonic, sleep

from n_crash import experiments
from n_crash.datasets import create_dataset, load_dataset
from n_crash.historical_regimes import METHOD
from n_crash.studio.v4_regime_acceptance import WINDOWS, seed
from n_crash.v4_store import research_path


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def close_window(process):
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    @callback_type
    def close(handle, unused):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == process.pid and user.IsWindowVisible(handle):
            user.PostMessageW(handle, 0x0010, 0, 0)
        return True

    if process.poll() is None:
        user.EnumWindows(close, 0)
    try:
        return process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.terminate()
        process.wait(timeout=10)
        raise RuntimeError("The disposable desktop did not close normally.") from None


def verify(executable, directory):
    directory.mkdir(parents=True, exist_ok=False)
    capture = directory / "databases/capture.sqlite3"
    research = research_path(capture)
    seed(capture)
    manifest = create_dataset(capture, research)
    frozen = load_dataset(research, manifest["id"])
    config = experiments.Configuration(draws=399, size=8, threshold=3., regime_windows=WINDOWS)
    identifier = experiments.create(research, "Packaged cancellation control", METHOD, dataset=manifest["id"], config=config)
    experiments.request(research, identifier, "queued")
    process = subprocess.Popen([str(executable)], env=dict(os.environ, N_CRASH_DATA_DIR=str(directory),
                                                          OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1"))

    def wait_for(predicate):
        deadline = monotonic() + 30
        while monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("The verified desktop exited early.")
            saved = experiments.read(research, identifier)
            if predicate(saved["experiment"]):
                return saved
            sleep(.02)
        raise RuntimeError("The packaged worker missed the expected cancellation boundary.")

    try:
        started = wait_for(lambda row: row["state"] == "running" and row["progress"] >= .45)
        experiments.request(research, identifier, "cancelling")
        cancelled = wait_for(lambda row: row["state"] == "cancelled")
        assert cancelled["result"] is None and load_dataset(research, manifest["id"]) == frozen
        progress = started["experiment"]["progress"]
        states = [event["new_state"] for event in cancelled["events"]]
        assert "running" in states and states[-2:] == ["cancelling", "cancelled"]
    finally:
        exit_code = close_window(process)
    assert exit_code == 0
    return {"executable_sha256": digest(executable), "job_id": identifier, "running_progress_at_cancellation": progress,
            "event_states": states, "archived_result": None, "dataset_sha256": manifest["fingerprint"],
            "frozen_dataset_unchanged": True, "desktop_exit_code": exit_code}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    evidence = verify(args.executable.resolve(strict=True), args.directory.resolve())
    args.output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

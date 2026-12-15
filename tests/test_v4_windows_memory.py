from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from datetime import timedelta
import json
import multiprocessing
import os
import sys
from time import monotonic, sleep
from traceback import format_exc

import pytest

from n_crash import experiments
from n_crash.experiment_worker import run_worker
from n_crash.v4_health import Resources, save_resource_profile, verify_database
from n_crash.v4_math import compute


def _inject_over_limit(path, controls, stop, applied, evidence, *, crash=False):
    import psutil

    from n_crash.windows_job import ExtendedLimit, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, MIB

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, result in (
        ("VirtualAlloc", (ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD), ctypes.c_void_p),
        ("VirtualFree", (ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD), wintypes.BOOL),
        ("QueryInformationJobObject", (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.c_void_p), wintypes.BOOL),
    ):
        function = getattr(kernel, name)
        function.argtypes = args
        function.restype = result

    calculate = experiments.calculate
    experiments.LEASE = timedelta(seconds=5)

    def inject(research, row, *, callback):
        def on_checkpoint(progress, snapshot=None):
            callback(progress, snapshot)
            if not snapshot or snapshot[0] != 8:
                return
            info = ExtendedLimit()
            assert kernel.QueryInformationJobObject(None, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                                    ctypes.byref(info), ctypes.sizeof(info), None)
            assert info.JobMemoryLimit == applied.value * MIB
            smaller = kernel.VirtualAlloc(None, 8 * MIB, 0x3000, 0x04)
            assert smaller
            assert kernel.VirtualFree(smaller, 0, 0x8000)
            assert kernel.QueryInformationJobObject(None, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                                    ctypes.byref(info), ctypes.sizeof(info), None)
            peak_before_denial = info.PeakJobMemoryUsed
            request_bytes = info.JobMemoryLimit + 8 * MIB
            larger = kernel.VirtualAlloc(None, request_bytes, 0x3000, 0x04)
            error = ctypes.get_last_error()
            if larger:
                kernel.VirtualFree(larger, 0, 0x8000)
                raise AssertionError("Windows allowed the fixture to exceed the job limit.")
            assert kernel.QueryInformationJobObject(None, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                                    ctypes.byref(info), ctypes.sizeof(info), None)
            measured = psutil.Process().memory_info()
            evidence.write_text(json.dumps({"limit_bytes": info.JobMemoryLimit, "denied_bytes": request_bytes,
                                            "small_allocation_bytes": 8 * MIB, "native_error": error,
                                            "private_commit_bytes": measured.private, "rss_bytes": measured.rss,
                                            "peak_before_denial_bytes": peak_before_denial,
                                            "kernel_high_water_after_denial_bytes": info.PeakJobMemoryUsed,
                                            "checkpoint_draws": snapshot[0]}), encoding="utf-8")
            if crash:
                os._exit(71)
            raise ctypes.WinError(error)

        try:
            return calculate(research, row, callback=on_checkpoint)
        except AssertionError:
            evidence.write_text(format_exc(), encoding="utf-8")
            raise

    experiments.calculate = inject
    experiments.worker_loop(path, controls, stop, applied)


def _wait(predicate, timeout=25):
    until = monotonic() + timeout
    while monotonic() < until:
        if value := predicate():
            return value
        sleep(.05)
    pytest.fail("The disposable research worker did not reach the expected state.")


@contextmanager
def _spawn(target, path, controls, *args, **kwargs):
    context = multiprocessing.get_context("spawn")
    stop, applied = context.Event(), context.RawValue("i", 0)
    process = context.Process(target=target, args=(path, controls, stop, applied, *args), kwargs=kwargs)
    process.start()
    try:
        yield process, applied
    finally:
        stop.set()
        process.join(5)
        if process.is_alive():
            process.kill()
            process.join(5)
        process.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Requires the Windows kernel Job Object implementation.")
def test_native_worker_rejects_over_limit_job_and_recovers_committed_lease(tmp_path, monkeypatch):
    path = tmp_path / "research.sqlite3"
    controls = tmp_path / "resources.json"
    baseline = experiments.create(path, "Already archived", "simulation", config=experiments.Configuration(draws=24))
    experiments.request(path, baseline, "queued")
    experiments.run_one(path)
    baseline_digest = experiments.read(path, baseline)["result_sha256"]
    assert baseline_digest

    identifier = experiments.create(path, "Disposable over-limit experiment", "simulation",
                                    config=experiments.Configuration(draws=24))
    experiments.request(path, identifier, "queued")
    save_resource_profile(controls, Resources(1, 256, 32))

    def current(state):
        archive = experiments.read(path, identifier)
        return archive if archive["experiment"]["state"] == state else None

    denied_log = tmp_path / "denial.json"
    with _spawn(_inject_over_limit, path, controls, denied_log) as (process, applied):
        failed = _wait(lambda: current("failed"))
        assert process.is_alive() and applied.value == 256
        assert failed["result"] is None and failed["experiment"]["owner"] is None
        assert "memory-exhausted" in failed["events"][-1]["detail"], (
            denied_log.read_text(encoding="utf-8") if denied_log.exists() else failed["events"][-1]["detail"])
        checkpoint = failed["experiment"]["checkpoint"]
        assert json.loads(checkpoint)["state"][0] == 8
        save_resource_profile(controls, Resources(1, 320, 32))
        _wait(lambda: applied.value == 320)

    # Use a fresh job so it starts from zero before the forced abrupt exit.
    identifier = experiments.create(path, "Disposable interrupted experiment", "simulation",
                                    config=experiments.Configuration(draws=24))
    experiments.request(path, identifier, "queued")
    crash_log = tmp_path / "abrupt.json"
    with _spawn(_inject_over_limit, path, controls, crash_log, crash=True) as (process, applied):
        process.join(25)
        assert process.exitcode == 71 and applied.value == 320
        interrupted = current("running")
        assert interrupted["experiment"]["owner"] and interrupted["result"] is None
        assert experiments.claim(path, "concurrent-fixture") is None
        assert json.loads(interrupted["experiment"]["checkpoint"])["state"][0] == 8

    # A raw launch can inherit native pool settings that exceed the worker budget at import time.
    for setting in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS"):
        monkeypatch.setenv(setting, "64")
    with _spawn(run_worker, path, controls) as (process, applied):
        archive = _wait(lambda: current("completed"))
        assert process.is_alive() and applied.value == 320
        assert os.environ["OPENBLAS_NUM_THREADS"] == "64"
    assert archive["result"]["calculation"] == compute("simulation", draws=24)
    assert archive["experiment"]["owner"] is None
    assert [event["new_state"] for event in archive["events"]] == [
        "draft", "queued", "preparing", "running", "queued", "preparing", "running", "completed"]
    assert "lease expired" in archive["events"][4]["detail"]
    assert experiments.read(path, baseline)["result_sha256"] == baseline_digest
    schema = verify_database(path)
    assert schema == 4
    samples = [json.loads(item.read_text(encoding="utf-8")) for item in (denied_log, crash_log)]
    assert all(row["native_error"] in (8, 14, 1455) and row["peak_before_denial_bytes"] <= row["limit_bytes"]
               and row["private_commit_bytes"] < row["limit_bytes"] < row["denied_bytes"] for row in samples)
    (tmp_path / "worker-memory.json").write_text(json.dumps({
        "platform": "Windows", "scope": "Disposable sidecar and real spawned workers",
        "allocation_samples": samples, "live_budget_update_mib": [256, 320],
        "handled_failure": failed["events"][-1]["detail"], "abrupt_exit_code": 71,
        "abrupt_exit_injection": "Fixture exits after native allocation denial",
        "fixture_lease_seconds": 5, "lease_recovery": archive["events"][4]["detail"],
        "completed_matches_uninterrupted": True, "prior_receipt_preserved": True,
        "database_schema": schema, "integrity_and_foreign_keys": "passed",
    }, indent=2), encoding="utf-8")

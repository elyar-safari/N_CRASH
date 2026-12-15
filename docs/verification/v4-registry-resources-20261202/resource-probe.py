from dataclasses import asdict
from pathlib import Path
from threading import Event
from time import monotonic, sleep
import json
import multiprocessing
import os

import psutil
from threadpoolctl import threadpool_info

from n_crash import experiments
from n_crash.model_provenance import software_identity
from n_crash.v4_health import resources, save_resource_profile
from n_crash.v4_store import initialize

BASE = Path("build/v4-final-continuation-20261202/resource-probe").resolve()


def observed_worker(sidecar, path, stop, limit, events):
    import numpy as np

    np.dot(np.ones((4, 4)), np.ones((4, 4)))
    original_run, original_calculate = experiments.run_one, experiments.calculate

    def run(*args, **kwargs):
        started = monotonic()
        try:
            result = original_run(*args, **kwargs)
            events.put(("idle" if result is None else "job", started, monotonic() - started, result))
            return result
        except Exception as error:
            events.put(("error", started, type(error).__name__, None))
            raise

    def calculate(*args, **kwargs):
        pools = [{"library": pool["internal_api"], "user_api": pool["user_api"], "threads": pool["num_threads"]}
                 for pool in threadpool_info()]
        events.put(("native-pools", monotonic(), pools, None))
        return original_calculate(*args, **kwargs)

    experiments.run_one = run
    experiments.calculate = calculate
    experiments.worker_loop(sidecar, path, stop, limit)


def desktop_pools():
    os.environ["N_CRASH_DATA_DIR"] = str(BASE / "gui")
    from PySide6.QtWidgets import QApplication
    from n_crash.gui import Window

    app = QApplication([])
    window = Window(v4=True)
    desktop = window.v4
    pools = [window.background, desktop.workspace_tasks, desktop.health_tasks, desktop.ai_tasks, desktop.verification_tasks]
    measurements = []
    for pool in pools:
        signal = Event()
        second = Event()
        started = Event()
        first_task = pool.executor.submit(lambda: (started.set(), signal.wait(5)))
        assert started.wait(5)
        second_task = pool.executor.submit(second.set)
        second_started_while_first_held = second.wait(.08)
        signal.set()
        first_task.result(timeout=5)
        second_task.result(timeout=5)
        assert not second_started_while_first_held and second.is_set()
        measurements.append({"pool":pool.name,"queue_capacity":pool.capacity,"configured_executor_threads":pool.executor._max_workers,
                             "observed_serial_execution":True})
    desktop.close()
    window.close()
    app.processEvents()
    return measurements


def probe(profile_name, *, queue_jobs):
    from queue import Empty

    folder = BASE / profile_name.lower().replace(" ", "-")
    folder.mkdir()
    sidecar = folder / "research.sqlite3"
    policy = folder / "resources.json"
    profile = resources(profile_name)
    initialize(sidecar)
    save_resource_profile(policy, profile)
    ctx = multiprocessing.get_context("spawn")
    stop, limit, events = ctx.Event(), ctx.RawValue("i", 0), ctx.Queue()
    proc = ctx.Process(target=observed_worker, args=(sidecar, policy, stop, limit, events))
    proc.start()
    alive = psutil.Process(proc.pid)
    elapsed = monotonic()
    deadline = elapsed + 15
    while limit.value == 0 and monotonic() < deadline:
        sleep(.05)
    assert limit.value == profile.ram_mib
    initial_cpu = alive.cpu_times()
    observed = []
    ids = []
    receipt = {}
    try:
        start = monotonic()
        duration = 90 if queue_jobs else 33
        while monotonic() - start < duration:
            if queue_jobs and len(ids) < 18 and monotonic() - start >= len(ids) * 4:
                index = len(ids)
                ident = experiments.create(sidecar, f"Seeded timing job {index}", "simulation",
                                           config=experiments.Configuration(seed=100+index, draws=800, size=128))
                ids.append(ident)
                experiments.request(sidecar, ident, "queued")
            try:
                observed.append(events.get(timeout=.12))
            except Empty:
                pass
        if queue_jobs:
            deadline = monotonic() + 30
            while monotonic() < deadline:
                rows = [experiments.read(sidecar, job) for job in ids]
                if all(row["experiment"]["state"] == "completed" for row in rows):
                    break
                sleep(.25)
            allocations = [row["result"]["resource_allocation"] for row in rows]
            assert len(ids) == 18 and all(item["numerical_thread_ceiling"] == profile.workers for item in allocations)
            receipt["allocation_receipts"] = allocations
            receipt["results"] = [row["result_sha256"] for row in rows]
        while True:
            try:
                observed.append(events.get_nowait())
            except Empty:
                break
        finish = alive.cpu_times()
        idle = [event for event in observed if event[0] == "idle"]
        native = [event[2] for event in observed if event[0] == "native-pools"]
        if queue_jobs:
            assert len(native) == len(ids)
            assert all(pools and all(pool["threads"] == profile.workers for pool in pools) for pools in native)
        else:
            gaps = [after[1] - before[1] for before,after in zip(idle,idle[1:])]
            assert len(gaps) >= 4
            assert all(profile.idle_poll_seconds <= gap + .05 for gap in gaps)
            receipt["idle_gaps_seconds"] = gaps
        receipt.update(profile=asdict(profile), windows_worker_limit_mib=limit.value, sample_seconds=monotonic()-start,
                       worker_cpu_seconds=(finish.user+finish.system)-(initial_cpu.user+initial_cpu.system),
                       process_threads=alive.num_threads(), idle_probe_seconds=[row[2] for row in idle],
                       completed_job_count=len(ids), active_native_pools=native)
        return receipt
    finally:
        stop.set()
        proc.join(15)
        if proc.is_alive():
            proc.terminate()
            proc.join(5)
        events.close()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    BASE.mkdir()
    result = {"source":software_identity(),"scope":"Disposable Windows Qt application pools, actual worker loop and synthetic jobs"}
    result["desktop_application_pools"] = desktop_pools()
    for profile in ("Low resource","Balanced"):
        result[profile] = probe(profile,queue_jobs=False)
    result["Performance"] = probe("Performance",queue_jobs=True)
    (BASE/"receipt.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print({name:{k:r[k] for k in ("completed_job_count","worker_cpu_seconds","sample_seconds")}
           for name,r in result.items() if name in ("Low resource","Balanced","Performance")})

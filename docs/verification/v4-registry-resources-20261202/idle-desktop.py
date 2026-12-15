from pathlib import Path
import json
import multiprocessing
import os
from time import perf_counter, sleep

import psutil

from n_crash import experiments
from n_crash.model_provenance import software_identity
from n_crash.v4_health import resources, save_resource_profile


def run():
    output = Path(__file__).with_name("idle-desktop-output")
    output.mkdir()
    os.environ["N_CRASH_DATA_DIR"] = str((output / "profile").resolve())
    from PySide6.QtWidgets import QApplication
    from n_crash.gui import Window

    app = QApplication([])
    window = Window(v4=True)
    desktop = window.v4
    save_resource_profile(desktop.resource_path, resources("Low resource"))
    original_health = desktop.health.sample
    original_jobs = experiments.jobs
    health_calls, queue_calls = [], []

    def sample(*args, **kwargs):
        started = perf_counter()
        try:
            return original_health(*args, **kwargs)
        finally:
            health_calls.append((started, perf_counter() - started))

    def jobs(*args, **kwargs):
        started = perf_counter()
        try:
            return original_jobs(*args, **kwargs)
        finally:
            queue_calls.append((started, perf_counter() - started))

    desktop.health.sample = sample
    experiments.jobs = jobs
    window.show()
    window.open_page("Dashboard")
    process = psutil.Process()

    def pump(seconds):
        deadline = perf_counter() + seconds
        while perf_counter() < deadline:
            app.processEvents()
            sleep(.01)

    def segment(route, seconds):
        window.open_page(route)
        pump(.25)
        health_offset, queue_offset = len(health_calls), len(queue_calls)
        before = process.cpu_times()
        started = perf_counter()
        pump(seconds)
        after = process.cpu_times()
        return {"workspace": route, "seconds": perf_counter() - started,
                "desktop_cpu_seconds": after.user + after.system - before.user - before.system,
                "health_sample_ms": [elapsed*1000 for _, elapsed in health_calls[health_offset:]],
                "shared_jobs_reads": len(queue_calls) - queue_offset}

    try:
        deadline = perf_counter() + 30
        while perf_counter() < deadline and not (desktop.last_health and desktop.worker_limit.value == 256):
            pump(.1)
        assert desktop.last_health and desktop.worker_limit.value == 256
        assert desktop.process.is_alive()
        dashboard = segment("Dashboard", 33)
        manager = segment("Experiment Manager", 12)
        assert 2 <= len(dashboard["health_sample_ms"]) <= 4
        assert dashboard["shared_jobs_reads"] == len(dashboard["health_sample_ms"]), dashboard
        assert manager["shared_jobs_reads"] - len(manager["health_sample_ms"]) >= 4, manager
        gaps = [later[0] - earlier[0] for earlier, later in zip(health_calls, health_calls[1:])]
        assert all(gap >= 9.7 for gap in gaps), gaps
        result = {"build": software_identity(), "scope": "Windows Qt desktop, disposable empty profile, no observation connection",
                  "worker_commit_limit_mib": desktop.worker_limit.value, "health_sample_gaps_seconds": gaps,
                  "dashboard": dashboard, "experiment_manager": manager}
        (output / "receipt.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
        print(json.dumps(result), flush=True)
    finally:
        experiments.jobs = original_jobs
        window.close()
        app.processEvents()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    run()

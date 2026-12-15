"""Run regime jobs alongside the accepted packaged desktop workload."""

import argparse
import json
from pathlib import Path
from time import monotonic, sleep

import psutil

from n_crash import experiments, v4_verification
from n_crash.datasets import create_dataset, load_dataset
from n_crash.historical_regimes import METHOD
from n_crash.studio.v4_regime_acceptance import WINDOWS, seed
from n_crash.v4_reports import export
from n_crash.v4_store import research_path
from scripts.build_v4_1_release_acceptance_audit import digest


ACCEPTED = "14a6c95ef08125e46ffa393de67a91cea840c429baf1f5bcf0839219782203f6"


def wait(predicate, limit=180):
    deadline = monotonic() + limit
    while monotonic() < deadline:
        if found := predicate():
            return found
        sleep(.035)
    raise RuntimeError("The exact workload did not reach the required state.")


def validate(run, accepted=ACCEPTED):
    target = run / "continuous-workload"
    sidecar = research_path(target / "databases/capture.sqlite3")
    monitor = run / "continuous-monitor.jsonl"

    def visible():
        if sidecar.is_file() and monitor.is_file():
            for line in reversed(monitor.read_text(encoding="utf-8").splitlines()):
                try:
                    sample = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if sample["visible_windows"] and not (target / "benchmark.json").exists():
                    return sample
        return None

    start = wait(visible)
    process = psutil.Process(start["pid"])
    assert digest(Path(process.exe())) == accepted
    fixture = run / "regime-workload-input/capture.sqlite3"
    if not fixture.exists():
        seed(fixture)
    original = digest(fixture)
    manifest = create_dataset(fixture, sidecar)
    frozen = load_dataset(sidecar, manifest["id"])
    config = experiments.Configuration(size=8, draws=399, threshold=3., regime_windows=WINDOWS)

    def queue(title, settings):
        key = experiments.create(sidecar, title, METHOD, dataset=manifest["id"], config=settings)
        experiments.request(sidecar, key, "queued")
        return key

    finished = queue("Sustained historical regime verification", config)
    cancelled = queue("Sustained historical regime cancellation", config)

    def lookup(key, predicate):
        assert process.is_running()
        archived = experiments.read(sidecar, key)
        return archived if predicate(archived["experiment"]) else None

    active = wait(lambda: lookup(cancelled, lambda row: row["state"] == "running" and row["progress"] >= .45))
    experiments.request(sidecar, cancelled, "cancelling")
    stopped = wait(lambda: lookup(cancelled, lambda row: row["state"] == "cancelled"))
    assert stopped["result"] is None
    complete = wait(lambda: lookup(finished, lambda row: row["state"] == "completed"))
    receipt = v4_verification.verify(sidecar, finished)
    assert receipt["passed"] and receipt["checks"]["historical_regime_references"]
    verification = v4_verification.receipt(sidecar, finished)
    export(sidecar, finished, run / ("sustained-regime-export-" + finished[:8] + ".json"))
    archived = experiments.read(sidecar, finished)
    assert archived["result_sha256"] == complete["result_sha256"] and load_dataset(sidecar, manifest["id"]) == frozen
    assert digest(fixture) == original
    end = visible()
    assert start["pid"] == end["pid"] == process.pid and end["elapsed"] >= start["elapsed"]
    return {"executable_sha256": accepted, "desktop_pid": process.pid, "monitor_start": start, "monitor_end": end,
            "dataset_sha256": manifest["fingerprint"], "frozen_fixture_unchanged": True,
            "verified_experiment": finished, "result_sha256": archived["result_sha256"],
            "verification_sha256": verification["verification_sha256"], "cancelled_experiment": cancelled,
            "cancelled_progress": active["experiment"]["progress"],
            "cancellation_events": [event["new_state"] for event in stopped["events"]],
            "cancelled_result": stopped["result"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--sha256", default=ACCEPTED)
    args = parser.parse_args()
    evidence = validate(args.run, args.sha256)
    (args.run / "sustained-regime-receipt.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")

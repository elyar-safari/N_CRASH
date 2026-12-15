"""Reject a suspended host interval as evidence of a continuous run."""

import argparse
import json
from pathlib import Path


def verify(directory):
    summary = json.loads((directory / "continuous-exit.json").read_bytes())
    benchmark = json.loads((directory / "continuous-workload/benchmark.json").read_bytes())
    samples = [json.loads(line) for line in (directory / "continuous-monitor.jsonl").read_text(encoding="utf-8").splitlines()]
    gaps = [after["elapsed"] - before["elapsed"] for before, after in zip(samples, samples[1:])]
    assert len(samples) >= 90 and 0 <= samples[0]["elapsed"] < 10
    assert gaps and 0 < min(gaps) and max(gaps) < 60
    assert samples[-1]["elapsed"] >= 1760 and any(sample["visible_windows"] for sample in samples[-3:])
    assert summary["exit"] == 0 and 1800 <= summary["seconds"] < 1820
    assert summary["executable_sha256"] == benchmark["executable_sha256"]
    return {"observations": len(samples), "max_monitor_gap_seconds": max(gaps),
            "elapsed_seconds": benchmark["seconds"], "executable_sha256": summary["executable_sha256"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    supplied = parser.parse_args().directory
    receipt = verify(supplied)
    (supplied / "workload-continuity.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt))

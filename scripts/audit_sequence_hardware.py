"""Match the existing sequence-model workload on CPU and CUDA using synthetic inputs."""

import argparse
import json
from pathlib import Path
import platform
from statistics import median
from threading import Event, Thread
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import psutil

from n_crash.model_provenance import numeric_input_identity
from n_crash.sequence_models import NEURAL_MODELS, enable_optional_runtime, sequence_predictions
from n_crash.v4_health import gpu_status


ATOL, RTOL = 2e-5, 2e-5


def measure(output, *, device_samples=None):
    enable_optional_runtime()
    import torch

    gpu = gpu_status()
    rng = np.random.default_rng(7001)
    matrix = rng.normal(size=(464, 5))
    target = (matrix[:, 0] + .2 * rng.normal(size=len(matrix)) > 0).astype(np.float64)
    train, holdout = np.arange(352), np.arange(388, 464)
    rounds = [SimpleNamespace(session="synthetic", start=i * 10_000_000, crash=i * 10_000_000 + 2_000_000)
              for i in range(len(matrix))]
    fixed_inputs = numeric_input_identity(matrix), numeric_input_identity(target)

    def run(device, methods=NEURAL_MODELS):
        start = perf_counter()
        predictions, unavailable, evidence = sequence_predictions(rounds, matrix, target, train, holdout, device,
                                                                  42, None, methods=methods)
        if device == "cuda" and "cuda" in evidence["models"].values():
            torch.cuda.synchronize()
        assert not unavailable and all(np.isfinite(value).all() for value in predictions.values()), unavailable
        end = perf_counter()
        return predictions, evidence, (end - start) * 1000, (start, end)

    _, _, cpu_cold, cpu_interval = run("cpu")
    cpu_runs = [run("cpu") for _ in range(3)]
    measured = {"cpu_cold_ms": cpu_cold, "cpu_ms": [row[2] for row in cpu_runs]}
    intervals = {"cpu": [cpu_interval, *(row[3] for row in cpu_runs)]}
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
        _, kernel, cuda_cold, cuda_interval = run("cuda")
        cuda_runs = [run("cuda") for _ in range(3)]
        intervals["cuda"] = [cuda_interval, *(row[3] for row in cuda_runs)]
        cuda = cuda_runs[-1][0]
        cpu = cpu_runs[-1][0]
        measured.update(cuda_cold_ms=cuda_cold, cuda_ms=[row[2] for row in cuda_runs],
                        cpu_to_cuda_median_ratio=median(row[2] for row in cpu_runs) / median(row[2] for row in cuda_runs),
                        actual_devices=kernel["models"], peak_allocator_bytes=torch.cuda.max_memory_allocated(),
                        tcn_cudnn_tf32=kernel["fitted_models"]["Temporal Convolutional Network"]["training"].get("cudnn_tf32"),
                        peak_allocator_reserved_bytes=torch.cuda.max_memory_reserved(), cuda_runtime=torch.version.cuda,
                        accelerator=torch.cuda.get_device_name(),
                        accelerator_capacity_bytes=torch.cuda.get_device_properties(0).total_memory,
                        matches={method: {"max_absolute_delta": float(np.max(abs(cpu[method] - cuda[method]))),
                                          "within_tolerance": bool(np.allclose(cpu[method], cuda[method], atol=ATOL, rtol=RTOL))}
                                 for method in NEURAL_MODELS})
    with patch.object(torch.cuda, "is_available", return_value=False):
        fallback, evidence, _, _ = run("cuda", ("GRU",))
    assert evidence["models"] == {"GRU": "cpu"} and evidence["fallbacks"]["GRU"]["reason"] == "cuda_unavailable"
    assert np.array_equal(fallback["GRU"], cpu_runs[-1][0]["GRU"])
    assert fixed_inputs == (numeric_input_identity(matrix), numeric_input_identity(target))
    report = {"fixture": "seeded offline binary sequence", "train_rows": len(train), "holdout_rows": len(holdout),
              "input_identities": fixed_inputs, "cpu": platform.processor(), "logical_processors": psutil.cpu_count(),
              "host_memory_bytes": psutil.virtual_memory().total, "torch": str(torch.__version__), "nvidia_smi": gpu,
              "timing_scope": "All four fits and holdout scoring. CUDA includes transfers and synchronization.",
              "numeric_atol": ATOL, "numeric_rtol": RTOL, "measurements": measured,
              "cpu_fallback_fixture": evidence["fallbacks"]["GRU"],
              "gpu_budget_enforced": False}
    if device_samples is not None:
        report["device_samples"] = {
            "scope": "Whole NVIDIA device snapshots sampled inside timed matched runs",
            "phases": {device: [{"elapsed_from_phase_start_ms": (stamp - ranges[0][0]) * 1000,
                                  "utilization_percent": usage["utilization_percent"], "used_mib": usage["used_mib"]}
                                 for stamp, usage in list(device_samples) if usage["available"]
                                 and any(first <= stamp <= last for first, last in ranges)]
                       for device, ranges in intervals.items()}
        }
    output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sample-device", action="store_true")
    args = parser.parse_args()
    if args.sample_device:
        stop = Event()
        samples = []

        def sample():
            while not stop.is_set():
                usage = gpu_status()
                samples.append((perf_counter(), usage))
                stop.wait(.075)

        reader = Thread(target=sample, daemon=True)
        reader.start()
        try:
            measure(args.output, device_samples=samples)
        finally:
            stop.set()
            reader.join(timeout=4)
    else:
        measure(args.output)

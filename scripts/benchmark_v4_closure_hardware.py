"""Measure matched numerical CPU and optional CUDA paths on disposable inputs."""

import argparse
from hashlib import sha256
from pathlib import Path
import platform
from statistics import median
import subprocess
from time import perf_counter_ns

import numpy as np
import psutil
from threadpoolctl import threadpool_info, threadpool_limits

from n_crash.sequence_models import enable_optional_runtime
from scripts.v4_audit import write_csv, write_json


def measure(function, repetitions=9):
    function()
    trials = []
    for _ in range(repetitions):
        started = perf_counter_ns()
        output = function()
        trials.append((perf_counter_ns() - started) / 1_000_000)
    return output, median(trials)


def main(folder):
    rng = np.random.default_rng(241)
    features = rng.normal(size=(8192, 64))
    weights = rng.normal(size=(64, 128))
    fingerprint = sha256(features.tobytes() + weights.tobytes()).hexdigest()
    rows = []
    with threadpool_limits(limits=1):
        expected = features @ weights
    for threads in sorted({1, min(2, psutil.cpu_count()), min(4, psutil.cpu_count()), psutil.cpu_count()}):
        with threadpool_limits(limits=threads):
            output, timing = measure(lambda: features @ weights)
            np.testing.assert_allclose(output, expected, rtol=1e-12, atol=1e-12)
            active = {row["internal_api"]: row["num_threads"] for row in threadpool_info()
                      if row["user_api"] == "blas"}
            rows.append({"backend": "NumPy BLAS CPU", "threads": threads, "active_blas_threads": str(active),
                         "median_ms": timing, "maximum_difference": float(np.max(np.abs(output - expected))),
                         "input_sha256": fingerprint, "transfers_included": False})
    hardware = {"cpu": platform.processor(), "logical_cpu": psutil.cpu_count(), "physical_cpu": psutil.cpu_count(False),
                "numpy": np.__version__, "vectors": list(features.shape), "weights": list(weights.shape),
                "float_precision": "float64", "input_sha256": fingerprint}
    if platform.system() == "Windows":
        hardware["cpu"] = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"],
            text=True).strip()
    enable_optional_runtime()
    try:
        import torch
    except (ImportError, OSError):
        hardware["torch"] = "unavailable"
    else:
        hardware.update(torch=str(torch.__version__), cuda_runtime=torch.version.cuda)
        torch.set_num_threads(2)
        host_x, host_w = torch.from_numpy(features), torch.from_numpy(weights)
        devices = ["cpu"]
        if torch.cuda.is_available():
            devices.append("cuda")
            properties = torch.cuda.get_device_properties(0)
            hardware.update(cuda_device=properties.name, cuda_memory_bytes=properties.total_memory,
                            cuda_capability=list(torch.cuda.get_device_capability(0)))
            torch.cuda.reset_peak_memory_stats()
        for device in devices:
            def project():
                with torch.inference_mode():
                    return (host_x.to(device) @ host_w.to(device)).cpu().numpy()

            output, timing = measure(project)
            np.testing.assert_allclose(output, expected, rtol=1e-12, atol=1e-12)
            rows.append({"backend": f"PyTorch {device}", "threads": 2 if device == "cpu" else "",
                         "active_blas_threads": "", "median_ms": timing,
                         "maximum_difference": float(np.max(np.abs(output - expected))),
                         "input_sha256": fingerprint, "transfers_included": device == "cuda"})
        if "cuda" in devices:
            hardware["probe_peak_cuda_allocation_bytes"] = torch.cuda.max_memory_allocated()
    write_csv(folder / "CPU_GPU_BENCHMARKS.csv", list(rows[0]), rows)
    write_json(folder / "hardware-benchmark.json", hardware)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    main(parser.parse_args().receipts)

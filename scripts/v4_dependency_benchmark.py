"""Measure optional numerical dependencies on named V4 kernels without changing the candidate."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from urllib.request import urlopen

import numpy as np
import pandas as pd

from n_crash.v4_math import compute
from scripts.v4_audit import digest, write_json


QUANTILES = (0., .1, .25, .5, .75, .9, .99, 1.)
SIZES = (80, 4096, 50_000)
SEED = 243


def publisher_wheels(wheels):
    result = []
    for name, version in (("numba", "0.68.1"), ("llvmlite", "0.50.0")):
        filename = f"{name}-{version}-cp311-cp311-win_amd64.whl"
        source = f"https://pypi.org/pypi/{name}/{version}/json"
        with urlopen(source, timeout=12) as response:
            candidates = json.load(response)["urls"]
        package, = [item for item in candidates if item["filename"] == filename]
        expected = package["digests"]["sha256"]
        if digest(wheels / filename) != expected:
            raise ValueError(f"The isolated wheel does not match the publisher checksum: {name}")
        result.append({"name": name, "version": version, "wheel": filename, "sha256": expected, "metadata_url": source})
    return result


def timed_pairs(left, right, repeats):
    timings = [[], []]
    operations = [left, right]
    for pair in range(repeats):
        for slot in (pair % 2, 1 - pair % 2):
            start = perf_counter_ns()
            operations[slot]()
            timings[slot].append((perf_counter_ns() - start) / 1_000.)
    return [median(values) for values in timings]


def numpy_summary(values):
    return np.r_[values.mean(), values.std(ddof=1), np.quantile(values, QUANTILES, method="linear")]


def pandas_summary(values):
    series = pd.Series(values, copy=False)
    return np.r_[series.mean(), series.std(ddof=1), series.quantile(QUANTILES, interpolation="linear").to_numpy()]


def pandas_benchmark(datasets):
    measured = []
    for values in datasets:
        reference = numpy_summary(values)
        alternative = pandas_summary(values)
        np.testing.assert_allclose(alternative, reference, rtol=2e-13, atol=2e-13)
        if len(values) == SIZES[0]:
            original = compute("distribution", values, seed=SEED, draws=20)["findings"]
            np.testing.assert_allclose(reference, [original["mean"], original["std"], *original["quantiles"]],
                                       rtol=2e-13, atol=2e-13)
        baseline, proposed = timed_pairs(lambda: numpy_summary(values), lambda: pandas_summary(values), 71)
        measured.append({"rows": len(values), "input_sha256": sha256(values.tobytes()).hexdigest(), "pairs": 71,
                         "numpy_median_us": baseline, "pandas_median_us": proposed,
                         "absolute_max_difference": float(np.max(np.abs(reference - alternative)))})
    return {"kernel": "V4 distribution mean, sample standard deviation and eight linear quantiles",
            "pandas_version": pd.__version__, "tests": measured, "asset_scope": "synthetic float64 vectors"}


def numba_benchmark(datasets):
    import llvmlite
    import numba

    @numba.njit(cache=False)
    def compiled_hits(values, threshold):
        hits = 0
        for item in values:
            hits += item > threshold
        return hits

    threshold = 2.
    start = perf_counter_ns()
    cold_hits = compiled_hits(datasets[0], threshold)
    cold_us = (perf_counter_ns() - start) / 1_000.
    if cold_hits != sum(item > threshold for item in datasets[0]) or len(compiled_hits.nopython_signatures) != 1:
        raise ValueError("Cold JIT did not produce the exact strict threshold count.")
    measured = []
    for values in datasets:
        def standard():
            return int(np.count_nonzero(values > threshold))

        def warm():
            return compiled_hits(values, threshold)

        expected = sum(float(item) > threshold for item in values)
        if standard() != expected or warm() != expected:
            raise ValueError("Optional JIT changes the strict threshold count.")
        baseline, proposed = timed_pairs(standard, warm, 401)
        break_even = cold_us / (baseline - proposed) if baseline > proposed else None
        measured.append({"rows": len(values), "pairs": 401, "numpy_median_us": baseline, "numba_warm_median_us": proposed,
                         "cold_compile_and_first_call_us": cold_us, "estimated_calls_to_offset_cold_cost": break_even,
                         "exact_hits": expected, "input_sha256": sha256(values.tobytes()).hexdigest()})
    return {"kernel": "V4 Bayesian strict threshold hit count", "numba_version": numba.__version__,
            "llvmlite_version": llvmlite.__version__, "tests": measured,
            "production_calls_per_experiment": 1, "asset_scope": "synthetic float64 vectors with threshold-equality controls"}


def datasets():
    rng = np.random.default_rng(SEED)
    fixtures = [1. + rng.exponential(2., size=size) for size in SIZES]
    for values in fixtures:
        values[:3] = [np.nextafter(2., 1.), 2., np.nextafter(2., 3.)]
    return fixtures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("--verify-wheels", action="store_true")
    args = parser.parse_args()
    if args.verify_wheels:
        write_json(args.receipts / "optional-wheel-provenance.json", publisher_wheels(args.receipts / "optional-wheels"))
    else:
        fixtures = datasets()
        write_json(args.receipts / "dependency-benchmark.json", {"numpy_version": np.__version__, "seed": SEED,
                   "pandas": pandas_benchmark(fixtures), "numba": numba_benchmark(fixtures)})

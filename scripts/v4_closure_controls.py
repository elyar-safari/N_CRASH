"""Independently exercise numerical precision and experiment admission controls."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, localcontext
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Barrier

import numpy as np

from n_crash import experiments
from n_crash.formula_library import affine_fit
from n_crash.v4_health import resources
from scripts.v4_audit import write_json


def precision():
    rng = np.random.default_rng(91)
    results = []
    for exponent in (0, 16, 32, 44, 48):
        samples = []
        for _ in range(24):
            perturbation = rng.permutation(np.arange(-15, 16)) / 16.
            x = float(2**exponent) + perturbation
            y = 2.5 + .4 * perturbation + rng.integers(-4, 5, len(x)) / 128.
            bias, slope = affine_fit(x, y)
            with localcontext() as context:
                context.prec = 70
                xd, yd = [Decimal.from_float(value) for value in x], [Decimal.from_float(value) for value in y]
                order = sorted(yd)
                position = (len(order) - 1) * Decimal(".95")
                index = int(position)
                upper = order[index] + (position - index) * (order[index + 1] - order[index])
                bounded = [min(upper, value) for value in yd]
                mx, my = sum(xd) / len(xd), sum(bounded) / len(xd)
                covariance = sum((a - mx) * (b - my) for a, b in zip(xd, bounded, strict=True))
                denominator = sum((a - mx) ** 2 for a in xd) * Decimal("1.02")
                reference_slope = covariance / denominator
                reference_bias = median([b - reference_slope * a for a, b in zip(xd, yd, strict=True)])
                expected = np.asarray([float(reference_bias + reference_slope * value) for value in xd])
            actual = bias + slope * x
            if not np.isfinite(actual).all():
                raise ValueError("The supported affine fixture returned a nonfinite output.")
            samples.append(float(np.max(np.abs(actual - expected))))
        results.append({"input_offset": 2 ** exponent, "absolute_error_max": max(samples),
                        "median_trial_maximum_error": median(samples), "trials": len(samples)})
    if results[0]["absolute_error_max"] > 1e-12 or results[-1]["absolute_error_max"] <= results[0]["absolute_error_max"]:
        raise ValueError("The reference controls did not distinguish conditioning and cancellation.")
    return {"seed": 91, "source": "Formula Laboratory affine_fit", "reference_digits": 70, "cases": results,
            "scope": "Disposable high-offset float64 synthetic inputs"}


def concurrency(folder):
    database = folder / "controlled-research.sqlite3"
    experiments.create(database, "Unqueued initialization", "simulation")
    barrier = Barrier(8)

    def queue(index):
        identifier = experiments.create(database, f"Disposable job {index}", "simulation",
                                        config=experiments.Configuration(draws=20, seed=index))
        experiments.request(database, identifier, "queued")
        barrier.wait(timeout=20)
        return identifier, experiments.claim(database, f"disposable-worker-{index}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        submissions = list(pool.map(queue, range(8)))
    winners = [claimed for _, claimed in submissions if claimed]
    all_ids = {identifier for identifier, _ in submissions}
    statuses = {row["id"]: row["state"] for row in experiments.jobs(database) if row["id"] in all_ids}
    if len(winners) != 1 or statuses[winners[0]] != "preparing" or list(statuses.values()).count("queued") != 7:
        raise ValueError("The disposable database permitted multiple concurrent leases.")
    profiles = {name: resources(name).concurrency for name in ("Low resource", "Balanced", "Performance")}
    if set(profiles.values()) != {1}:
        raise ValueError("The canned resource profiles disagree with the single admitted worker.")
    return {"submitted": len(all_ids), "racing_claims": len(submissions), "admitted": len(winners), "queued": 7,
            "concurrency_by_profile": profiles, "scope": "Eight concurrent local SQLite connections"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(dir=args.receipts, prefix=".controls-") as scratch:
        write_json(args.receipts / "independent-closure-controls.json",
                   {"numerical_precision": precision(), "concurrent_admission": concurrency(Path(scratch))})

"""Compare conditional EVT block-bootstrap summaries on immutable synthetic development data."""

import argparse
from hashlib import file_digest
from itertools import groupby
import json
from math import ceil, erfc, isclose, sqrt
from pathlib import Path
from random import Random

import numpy as np

from n_crash.datasets import load_dataset
from n_crash.extreme_references import fit_references, scalar_quantile
from n_crash.extreme_values import fit_extreme, return_levels
from n_crash.model_provenance import state_digest
from n_crash.statistical_references import interpolated_quantile
from tests.test_registry_calendar import calendar_fixture


VERSION = "synthetic-session-tail-bootstrap-1"
BLOCK_LENGTHS = (8, 16, 32, 64)
THRESHOLDS = (2., 2.5, 3., 4.)
MAXIMA_WIDTHS = (8, 16, 32)
DRAWS = 199
SHAPE = .3
SEED = 20261207


def observations(rho):
    rng = Random(SEED)
    for _ in range(28):
        z = rng.gauss(0, 1)
        for step in range(80):
            if step:
                z = rho * z + sqrt(1 - rho*rho) * rng.gauss(0, 1)
            yield (.5 * erfc(z / sqrt(2))) ** -SHAPE


def samples(values, length):
    rng = Random(SEED)
    for _ in range(DRAWS):
        selection = []
        for run in values:
            size = len(run)
            if size <= length:
                selection.append(tuple(range(size)))
                continue
            starts = [rng.randrange(size - length + 1) for _ in range(ceil(size / length))]
            selection.append(tuple(start + offset for start in starts for offset in range(length))[:size])
        yield tuple(selection), tuple(tuple(run[index] for index in indices)
                                      for run, indices in zip(values, selection, strict=True))


def fit_rows(runs):
    joined = np.concatenate(runs)
    for threshold in THRESHOLDS:
        excess = joined[joined > threshold] - threshold
        fitted = fit_extreme(excess, "generalized_pareto", None)
        rate = len(excess) / len(joined)
        yield f"gpd-{threshold:g}", "generalized_pareto", excess, threshold, rate, len(joined), fitted
    for width in MAXIMA_WIDTHS:
        maxima = np.asarray([max(run[i:i+width]) for run in runs for i in range(0, len(run)-width+1, width)])
        fitted = fit_extreme(maxima, "gev", None)
        yield f"gev-{width}", "gev", maxima, None, 1., len(maxima), fitted


def reference_levels(family, threshold, rate, exposure, fitted, saved):
    for row in saved:
        period = row["period"]
        assert row["beyond_sample_length"] is (period > exposure)
        if fitted["status"] != "fitted":
            assert row["status"] == "fit_unavailable" and row["level"] is None
            continue
        if 1 / period > rate:
            assert row["status"] == "below_threshold" and row["level"] is None
            continue
        params = fitted["parameters"]
        expected = (threshold or 0) + scalar_quantile(family, 1 - 1 / period / rate,
                                                      params["shape"], params["location"], params["scale"])
        assert row["status"] == "estimated" and isclose(row["level"], expected, rel_tol=1e-9, abs_tol=1e-9)
        upper = fitted["support"][1]
        assert upper is None or row["level"] <= (threshold or 0) + upper


def evaluate(runs):
    data = {}
    checks = 0
    for label, family, sample, threshold, rate, exposure, fitted in fit_rows(runs):
        reference = fit_references(family, sample, fitted)
        assert all(row["passed"] for row in reference), (label, [r for r in reference if not r["passed"]])
        checks += len(reference)
        levels = return_levels(fitted, exposure, threshold=threshold, rate=rate)
        reference_levels(family, threshold, rate, exposure, fitted, levels)
        data[label] = {"fit_status": fitted["status"], "parameters": fitted.get("parameters"),
                       "n": len(sample), "support": fitted.get("support"), "levels": levels}
    return data, checks


def summarize(draws):
    def bounds(values):
        if len(values) < DRAWS * .9:
            return {"available_draws": len(values), "limits": None}
        limits = np.quantile(values, (.025, .975)).tolist()
        independent = [interpolated_quantile(sorted(values), q) for q in (.025, .975)]
        assert all(isclose(actual, expected, rel_tol=2e-12, abs_tol=2e-12)
                   for actual, expected in zip(limits, independent, strict=True))
        return {"available_draws": len(values), "limits": limits}

    output = {}
    for label in draws[0]:
        rows = [draw[label] for draw in draws]
        params = [row["parameters"] for row in rows if row["parameters"] is not None]
        output[label] = {"n_fitted": len(params),
                         "shape": bounds([item["shape"] for item in params]),
                         "scale": bounds([item["scale"] for item in params]),
                         "levels": {str(period): bounds([level["level"] for row in rows for level in row["levels"]
                                                         if level["period"] == period and level["status"] == "estimated"])
                                    for period in (10, 100, 1000)}}
    return output


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def evaluate_fixture(folder, rho):
    folder.mkdir()
    data = observations(rho)
    capture, research, manifest = calendar_fixture(folder, days=28, multiplier_at=lambda _: next(data))
    original_hash = file_hash(capture)
    frozen = load_dataset(research, manifest["id"])
    runs = tuple(tuple(row.multiplier for row in group) for _, group in groupby(frozen[1], key=lambda row: row.session))
    assert next(data, None) is None and len(runs) == 28
    point, checks = evaluate(runs)
    results = {}
    for length in BLOCK_LENGTHS:
        receipts = []
        indices = []
        for selected, resampled in samples(runs, length):
            assert all(len(run) == len(res) for run, res in zip(runs, resampled, strict=True))
            result, count = evaluate(resampled)
            receipts.append(result)
            indices.append(selected)
            checks += count
        results[str(length)] = {"indices_sha256": state_digest(indices), "fits_sha256": state_digest(receipts),
                                "summaries": summarize(receipts)}
    assert file_hash(capture) == original_hash and load_dataset(research, manifest["id"]) == frozen
    return {"rho": rho, "dataset_sha256": manifest["fingerprint"], "capture_sha256": original_hash,
            "rounds": sum(map(len, runs)), "independent_fit_checks": checks,
            "marginal_pareto_shape": SHAPE, "point": point, "bootstrap": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new directory for synthetic development fixtures")
    output = parser.parse_args().output
    output.mkdir(parents=True)
    report = {"version": VERSION, "seed": SEED, "draws": DRAWS, "lengths": BLOCK_LENGTHS, "fixtures": {}}
    for label, rho in (("independent", 0.), ("dependent", .65)):
        report["fixtures"][label] = evaluate_fixture(output / label, rho)
        print(label, report["fixtures"][label]["independent_fit_checks"], flush=True)
    (output / "tail-bootstrap.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

"""Reproduce numerical boundary and conditional-coverage acceptance on local fixtures."""

import argparse
from hashlib import sha256
import json
from math import exp, log, nextafter, inf
from pathlib import Path
from random import Random
from statistics import median
from threading import Event

import mpmath as mp
import numpy as np
from scipy.special import log_ndtr

from n_crash import experiments, historical_coverage, v4_verification
from n_crash.datasets import load_dataset
from n_crash.formula_builder import Formula, safe_equivalence
from n_crash.observation_likelihood import MODELS, component_mass, fit_joint, log_difference
from n_crash.phase2_statistics import conformal_bounds, conformal_radius
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import split_indices
from tests.test_registry_calendar import calendar_fixture


SEED = 431022
WIDTHS = (.25, 1.20)


def coverage(directory):
    rng = Random(SEED)
    capture, store, manifest = calendar_fixture(directory, days=28, multiplier_at=lambda i:
                                                exp(2 + WIDTHS[i%2]*(2*rng.random()-1)))
    before = sha256(capture.read_bytes()).hexdigest()
    original = load_dataset(store, manifest["id"])
    config = experiments.Configuration(size=32, coverage_grid_version=historical_coverage.GRID_VERSION)
    identifier = experiments.create(store, "Fixed conditional coverage control", historical_coverage.METHOD,
                                    dataset=manifest["id"], config=config)
    experiments.request(store, identifier, "queued")
    assert experiments.run_one(store) == identifier
    archived = experiments.read(store, identifier)
    independent = v4_verification.verify(store, identifier)
    assert independent["passed"] and independent["checks"]["exclusive_observation_cutoff"]
    assert load_dataset(store, manifest["id"]) == original
    assert sha256(capture.read_bytes()).hexdigest() == before
    rows = original[1]
    partition, _ = split_indices(rows)
    values = [log(row.multiplier) for row in rows]
    groups = [(int(row.identifier.split("-")[-1])-1)%2 for row in rows]
    center = median(values[i] for i in partition["train"])
    analytic = {}

    for nominal, bounds in archived["result"]["calculation"]["findings"]["coverage"].items():
        target = int(nominal)/100
        pooled = bounds["interval_log"]
        scopes = {}
        for group, width in enumerate(WIDTHS):
            scores = sorted(abs(values[i]-center) for i in partition["calibration"] if groups[i] == group)
            selected = [values[i] for i in partition["holdout"] if groups[i] == group]
            radius = conformal_radius(scores, 1-target)
            interval = conformal_bounds(center, radius)

            def evaluate(period):
                low, high = period
                known = max(0., min(high, 2+width)-max(low, 2-width))/(2*width)
                observed = sum(low <= value <= high for value in selected)/len(selected)
                assert abs(known-observed) < .095
                return {"interval_log": [float(item) for item in period], "known_conditional_probability": known,
                        "observed": observed, "holdout_count": len(selected)}

            scopes[str(group)] = {"support_half_width": width, "pooled": evaluate(pooled),
                                  "predeclared_stratum_calibration": evaluate(interval)}
        assert scopes["0"]["pooled"]["known_conditional_probability"]-scopes["1"]["pooled"]["known_conditional_probability"] > .13
        analytic[nominal] = scopes
    return {"seed": SEED, "strata": "Preknown parity of sequence position", "dataset_sha256": manifest["fingerprint"],
            "capture_sha256": before, "result_sha256": archived["result_sha256"], "iterations": analytic,
            "reference_count": len(independent["references"]), "input_unchanged": True,
            "interpretation": "Conditional probabilities are known from the synthetic bounded uniforms."}


def precision():
    cases = []
    with mp.workdps(80):
        for left, right in ((-1., nextafter(-1., -inf)), (-900., -900.01), (0., -1e-15)):
            actual = log_difference(left, right)
            expected = mp.log(mp.exp(mp.mpf(left))-mp.exp(mp.mpf(right)))
            error = abs(actual-float(expected))
            assert error < 2e-13
            cases.append({"operation": "log difference of exponential masses", "log_coordinates": [left, right],
                          "actual": actual, "reference": float(expected), "absolute_error": error, "tolerance": 2e-13})
        for direction in (-1, 1):
            lo, hi = (exp(-10.0001), exp(-10.)) if direction < 0 else (exp(10.), exp(10.0001))
            actual = component_mass(lo, hi, 0., .1, log_ndtr, lambda z: log_ndtr(-z))
            a, b = mp.log(mp.mpf(lo))/.1, mp.log(mp.mpf(hi))/.1
            normal_tail = lambda value: mp.erfc(value/mp.sqrt(2))/2
            expected = mp.log(normal_tail(a)-normal_tail(b) if direction > 0 else normal_tail(-b)-normal_tail(-a))
            error = abs(actual-float(expected))
            assert error < 2e-9 and exp(actual) == 0.
            cases.append({"operation": "Normal bin below binary64 mass range", "orientation": direction,
                          "actual_log_mass": actual, "reference_log_mass": float(expected),
                          "absolute_error": error, "tolerance": 2e-9})
    assert not safe_equivalence(Formula("A","1.000000000000000001*x"), Formula("B","1.000000000000000002*x"))["established"]
    assert safe_equivalence(Formula("A","(1e12+1e-8)-1e12"), Formula("B","1e-8"))["established"]
    stop = Event()
    stop.set()
    try:
        fit_joint(MODELS[0], tuple(np.arange(30, 80)), cancel=stop)
    except ResearchCancelled:
        pass
    else:
        raise AssertionError("Cancellation was not honored.")
    return {"mpmath_decimal_precision": 80, "checks": cases, "exact_decimal_coefficients": True,
            "exact_cancellation": True, "fit_cancellation_observed": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output
    out.mkdir(parents=True, exist_ok=False)
    result = {"precision": precision(), "conditional_coverage": coverage(out)}
    (out / "boundary-verification.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    print("Numerical boundary and conditional coverage receipts verified.")


if __name__ == "__main__":
    main()

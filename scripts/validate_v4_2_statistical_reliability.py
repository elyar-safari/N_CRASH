"""Evaluate the preregistered offline matched-block sensitivity study."""

import argparse
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
import subprocess
from types import SimpleNamespace

import numpy as np

from n_crash.historical_regimes import permutation
from n_crash.model_provenance import state_digest
from n_crash.regime_references import paired_reference
from n_crash.research_data import Round, fingerprint
from n_crash.temporal_diagnostics import bayesian_changes, cusum, structural_breaks
from scripts.validate_v4_2_detectors import collection_fixture, sample_fingerprint


PREREGISTRATION = "e5dd166fcaf15d5d7639dee82cafd7d834a787e4"
PROTOCOL = Path("docs/V4_2_STATISTICAL_RELIABILITY_PROTOCOL.md")
SEED = 2026120813
FAMILIES = ("gaussian", "skewed", "heavy_tailed", "stationary_ar", "outliers")
SIZES = (8, 16)
TRIALS = 96
DRAWS = 199
BOUNDARY = 128


def fixture(stage, family, trial):
    rng = np.random.default_rng(np.random.SeedSequence([SEED, stage, family, trial]))

    def draw():
        if family == 1:
            return rng.exponential(.45, 256)
        if family == 2:
            return .30 * np.abs(rng.standard_t(3, 256))
        values = rng.normal(.50, .30, 256)
        if family == 3:
            for i in range(1, len(values)):
                values[i] = .50 + .8 * (values[i - 1] - .50) + .6 * (values[i] - .50)
        if family == 4:
            values += (rng.random(256) < .025) * rng.choice((-3., 3.), 256)
        return values

    a, b = draw(), draw()
    if stage == 1 and trial >= TRIALS:
        b[BOUNDARY:] += .45
    a.flags.writeable = b.flags.writeable = False
    return a, b


def numerical_reference(a, b, size, seed, tests):
    def rounds(values, offset):
        return [Round(f"feed-{offset+i+1}", offset+i*4, offset+i*4+1, offset+i*4+2, float(value), 1)
                for i, value in enumerate(values)]

    left, right = rounds(a, 0), rounds(b, 10_000)
    blocks = [[fingerprint(left[index:index+size]), fingerprint(right[index:index+size])]
              for index in range(0, len(left), size)]
    saved = {"tests": tests, "matched_block_pairs": len(blocks), "paired_blocks_sha256": state_digest(blocks)}
    config = SimpleNamespace(threshold=3., size=size, draws=DRAWS, seed=seed)
    assert paired_reference({1: [left]}, {1: [right]}, config, saved, None)
    return saved["paired_blocks_sha256"]


def ratio(hits, count):
    z = 1.96
    corrected = (hits + z*z/2.) / (count + z*z)
    radius = z * sqrt(hits * (count - hits) / count + z*z/4.) / (count + z*z)
    return {"hits": hits, "count": count, "estimate": hits/count, "wilson_95": [max(0., corrected-radius), min(1., corrected+radius)]}


def analyze(stage, family, trial, has_pelt):
    a, b = fixture(stage, family, trial)
    x, y = np.exp(a), np.exp(b)
    row = {"trial": trial, "fixture_sha256": sample_fingerprint((a, b)), "blocks": {}}
    for size in SIZES:
        seed = int(np.random.SeedSequence([SEED, stage, family, trial, size]).generate_state(1)[0])
        result = permutation(x.reshape(-1, size), y.reshape(-1, size), 3., DRAWS, seed, lambda: None)
        record = {"seed": seed, "endpoints": result, "minimum_holm_p": min(item["holm_p"] for item in result.values())}
        if stage == 1 and trial in (0, TRIALS):
            record["independent_membership_sha256"] = numerical_reference(x, y, size, seed, result)
        row["blocks"][str(size)] = record
    if stage == 1:
        center, variance = float(a.mean()), float(a.var())
        alarms, maximum = bayesian_changes(b, center, variance, lambda: None)
        row["alarms"] = {"bayesian": alarms, "cusum": cusum(b, center, sqrt(variance)),
                         "pelt": structural_breaks(b, variance) if has_pelt else None}
        row["bayesian_maximum"] = maximum
    return row


def summarize(trials, calibration, *, planted):
    groups = {}
    for size in map(str, SIZES):
        reference = calibration[size]
        records = [row["blocks"][size] for row in trials]
        for record in records:
            p = record["minimum_holm_p"]
            record["sensitivity_p"] = max((1 + sum(item <= p for item in block)) / (len(block) + 1) for block in reference)
        groups[size] = {"production_family_rejection": ratio(sum(row["minimum_holm_p"] < .05 for row in records), len(trials)),
                        "sensitivity_rejection": ratio(sum(row["sensitivity_p"] <= .05 for row in records), len(trials))}
        if not planted:
            for name in ("median_log", "tail_rate"):
                intervals = [row["endpoints"][name]["bootstrap_percentile_95"] for row in records]
                groups[size][name + "_null_marginal_coverage"] = ratio(sum(low <= 0. <= high for low, high in intervals), len(trials))
    detectors = {}
    for method in ("bayesian", "cusum", "pelt"):
        markers = [row["alarms"][method] for row in trials]
        if markers[0] is None:
            detectors[method] = {"available": False}
            continue
        detectors[method] = {"any_alarm": ratio(sum(bool(row) for row in markers), len(trials))}
        if planted:
            lower = BOUNDARY - 32 if method == "pelt" else BOUNDARY
            detectors[method]["within_32_rounds"] = ratio(
                sum(any(lower <= index <= BOUNDARY+32 for index in row) for row in markers), len(trials))
    return {"blocks": groups, "detectors": detectors}


def evaluate(output):
    registered = subprocess.check_output(["git", "show", f"{PREREGISTRATION}:{PROTOCOL.as_posix()}"]).replace(b"\r\n", b"\n")
    assert registered == PROTOCOL.read_bytes().replace(b"\r\n", b"\n")
    output.mkdir(exist_ok=False)
    try:
        import ruptures  # noqa: F401

        has_pelt = True
    except ImportError:
        has_pelt = False
    trials = {key: {"calibration": [analyze(0, i, index, has_pelt) for index in range(127)]}
              for i, key in enumerate(FAMILIES)}
    calibration = {size: [[row["blocks"][size]["minimum_holm_p"] for row in data["calibration"]]
                          for data in trials.values()] for size in map(str, SIZES)}
    for family, data in enumerate(trials.values()):
        for entry, (start, stop) in zip(("null", "planted"), ((0, TRIALS), (TRIALS, TRIALS*2)), strict=True):
            data[entry] = [analyze(1, family, attempt, has_pelt) for attempt in range(start, stop)]
            data[entry+"_summary"] = summarize(data[entry], calibration, planted=entry == "planted")
    artifacts = {name: collection_fixture(output / name, name, generator_seed=SEED)
                 for name in ("missing", "interruption", "session", "timestamp", "duplicate")}
    overview = {name: {key: results[key] for key in ("null_summary", "planted_summary")} for name, results in trials.items()}
    overview["protocol"] = {"preregistration": PREREGISTRATION, "sha256": sha256(registered).hexdigest(),
                            "calibration": 635, "held_out": 960, "independent_reconstructions": 20}
    for name, data in (("all-trials", trials), ("synthetic-reliability", overview), ("collection-artifacts", artifacts)):
        (output / f"{name}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return overview["protocol"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    print(json.dumps(evaluate(parser.parse_args().output)))

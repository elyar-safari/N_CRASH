"""Evaluate the exact accepted detectors on the preregistered offline controls."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
from statistics import median
import subprocess

import numpy as np

from n_crash import experiments, historical_regimes
from n_crash.datasets import create_dataset, load_dataset
from n_crash.feed_rounds import LIVE
from n_crash.research_data import microseconds, utc_text
from n_crash.storage import connect, initialize, save_message
from n_crash.temporal_diagnostics import bayesian_changes, cusum, structural_breaks, wilson
from scripts.build_v4_1_release_acceptance_audit import digest


PROTOCOL = Path("docs/V4_2_DETECTOR_VALIDATION_PROTOCOL.md")
PREREGISTRATION = "5754fad9b6065f324f4663fbb0acdc44314600a1"
SEED = 2026120807
N = 256
BOUNDARY = 128
FAMILIES = ("gaussian", "skewed", "heavy_tailed", "stationary_ar")
SETTINGS = {"hazard_120": (120, 1., 0.), "hazard_480": (480, 1., 0.),
            "prior_weight_025": (240, .25, 0.), "prior_weight_4": (240, 4., 0.),
            "prior_center_lower": (240, 1., -.5), "prior_center_upper": (240, 1., .5)}


def generator(stage, family, trial):
    rng = np.random.default_rng(np.random.SeedSequence([SEED, stage, family, trial]))
    law = family % len(FAMILIES)

    def draw():
        if law == 0:
            return rng.normal(.5, .35, N)
        if law == 1:
            return rng.exponential(.45, N)
        if law == 2:
            return np.abs(rng.standard_t(3, N)) * .35
        rho = .65
        values = rng.normal(size=N)
        for i in range(1, N):
            values[i] = rho * values[i - 1] + sqrt(1. - rho**2) * values[i]
        return .5 + .35 * values

    reference, comparison = draw(), draw()
    if family >= len(FAMILIES):
        comparison[BOUNDARY:] += .8
    reference.flags.writeable = comparison.flags.writeable = False
    return reference, comparison


def calibrated_recurrence(values, center, noise, period=240, prior_weight=1., offset=0.):
    """Reconstruct run weights from suffix sums and a Gaussian prior."""
    center += offset * sqrt(noise)
    mass = np.ones(1)
    previous_sums = np.zeros(1)
    alarms, maximum = [], 0.
    for index, value in enumerate(values):
        count = np.arange(len(mass)) + prior_weight
        variance = noise * (1. + 1. / count)
        mean = (center * prior_weight + previous_sums) / count
        weights = mass * np.exp(-.5 * (value - mean)**2 / variance) / np.sqrt(variance)
        mass = np.r_[weights.sum() / period, weights[:240] * (1. - 1. / period)]
        previous_sums = np.r_[0., previous_sums[:240] + value]
        total = mass.sum()
        if total > 0.:
            mass /= total
        else:
            mass[:] = 0.
            mass[0] = 1.
        if index > 60:
            score = float(mass[:12].sum())
            maximum = max(maximum, score)
            if score >= .55 and (not alarms or index - alarms[-1] > 60):
                alarms.append(index)
    return alarms, maximum


def sample_fingerprint(values):
    return sha256(b"".join(array.astype("<f8").tobytes() for array in values)).hexdigest()


def p_value(score, calibration):
    return max((1 + len(distribution) - np.searchsorted(distribution, score, side="left"))
               / (len(distribution) + 1) for distribution in calibration)


def proportion(count, total):
    return {"count": count, "n": total, "estimate": count / total, "wilson_95": wilson(count, total)}


def summarize(trials, shifted):
    detectors = ("bayesian", "cusum", "pelt")
    counts = {}
    for method in detectors:
        positions = [trial["alarms"][method] for trial in trials]
        if positions[0] is None:
            counts[method] = {"status": "unavailable"}
            continue
        n = len(positions)
        counts[method] = {"any_window_alarm": proportion(sum(bool(markers) for markers in positions), n)}
        if shifted:
            early_end = BOUNDARY - 32 if method == "pelt" else BOUNDARY
            counts[method]["early_alarms"] = proportion(sum(any(index < early_end for index in markers)
                                                            for markers in positions), n)
            localized, lags = 0, []
            for markers in positions:
                if method == "pelt":
                    relevant = [index - BOUNDARY for index in markers if abs(index - BOUNDARY) <= 32]
                    localized += bool(relevant)
                    if relevant:
                        lags.append(min(relevant, key=abs))
                else:
                    eligible = [index - BOUNDARY for index in markers if index >= BOUNDARY]
                    localized += bool(eligible) and eligible[0] <= 32
                    if eligible:
                        lags.append(eligible[0])
            counts[method].update(localized_within_32_rounds=proportion(localized, n),
                                  detected_in_eligible_span=proportion(len(lags), n),
                                  median_delay_among_detections=median(lags) if lags else None)
    counts["bayesian_sensitivity"] = {
        setting: proportion(sum(bool(trial["bayesian_sensitivity"][setting]["alarms"]) for trial in trials), len(trials))
        for setting in SETTINGS
    }
    individual = [trial["conservative_p"] for trial in trials]
    counts["calibrated_rejections"] = proportion(sum(p <= .05 for p in individual), len(individual))
    if not shifted:
        groups = [individual[i:i + 8] for i in range(0, len(individual), 8)]
        counts["repeated_eight_windows"] = {
            "unadjusted_empirical_p_any": proportion(sum(min(group) <= .05 for group in groups), len(groups)),
            "holm_empirical_p_any": proportion(sum(min(group) <= .05 / len(group) for group in groups), len(groups)),
            "legacy_bayesian_any": proportion(sum(any(trial["alarms"]["bayesian"] for trial in trials[i:i+8])
                                                  for i in range(0, len(trials), 8)), len(groups)),
        }
    return counts


def calibration_experiment():
    try:
        import ruptures  # noqa: F401

        has_pelt = True
    except ImportError:
        has_pelt = False
    calibration, all_trials = [], {}
    for family in range(len(FAMILIES)):
        records = []
        for trial in range(255):
            a, b = generator(0, family, trial)
            _, maximum = bayesian_changes(b, float(a.mean()), float(a.var()), lambda: None)
            records.append({"trial": trial, "sha256": sample_fingerprint((a, b)), "maximum": maximum})
        calibration.append(np.sort([item["maximum"] for item in records]))
        all_trials[FAMILIES[family]] = {"calibration": records}
    for family in range(2 * len(FAMILIES)):
        label = FAMILIES[family % len(FAMILIES)] + ("_planted" if family >= len(FAMILIES) else "")
        trials = []
        for trial in range(192):
            a, b = generator(1, family, trial)
            center, variance = float(a.mean()), float(a.var())
            bayesian, maximum = bayesian_changes(b, center, variance, lambda: None)
            if trial < 8:
                reference, maximum_reference = calibrated_recurrence(b, center, variance)
                assert reference == bayesian and abs(maximum_reference - maximum) < 1e-11
            variants = {name: dict(zip(("alarms", "maximum"), calibrated_recurrence(b, center, variance, *params)))
                        for name, params in SETTINGS.items()}
            trials.append({"trial": trial, "sha256": sample_fingerprint((a, b)), "maximum": maximum,
                           "alarms": {"bayesian": bayesian, "cusum": cusum(b, center, sqrt(variance)),
                                      "pelt": structural_breaks(b, variance) if has_pelt else None},
                           "bayesian_sensitivity": variants, "conservative_p": float(p_value(maximum, calibration)),
                           "independent_reconstruction": trial < 8})
        all_trials.setdefault(label, {}).update(validation=trials, summary=summarize(trials, family >= len(FAMILIES)))
    return all_trials


def collection_fixture(folder, artifact, *, generator_seed=SEED):
    capture, research = folder / "capture.sqlite3", folder / "research.sqlite3"
    initialize(capture)
    origin = microseconds("2026-11-25T10:00:00+00:00")
    rng = np.random.default_rng(np.random.SeedSequence([generator_seed, 2, 0, 0]))
    values = np.exp(rng.exponential(.45, 512))
    with closing(connect(capture)) as db, db:
        for session in (1, 2):
            db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,NULL,'disposable validation')",
                       (session, utc_text(origin)))
            db.execute("INSERT INTO connections VALUES (?,'validation',NULL,'local',?,NULL)", (session, utc_text(origin)))

        def row(index, value, session, stamp, observation):
            feed = index + 1000
            started, completed = utc_text(stamp), utc_text(stamp + 1_000_000)
            identifier = f"feed-{feed}"
            db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)"
                       " VALUES (?,?,?,?,?,?,?)", (session, identifier, started, started, completed, value, LIVE))
            payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": feed, "f": value}]})
            receipt = save_message(db, session, "validation", index + 1, utc_text(observation), "incoming", payload)
            db.execute("INSERT INTO round_events VALUES (?,?,?)", (session, identifier, receipt))

        for index, value in enumerate(values):
            if artifact == "missing" and index == 300:
                continue
            session = 2 if artifact == "session" and index >= 256 else 1
            offset = 180_000_000 if artifact == "interruption" and index >= 300 else 0
            stamp = origin + index * 4_000_000 + offset
            observation = stamp + (500_000 if artifact == "timestamp" and index == 300 else 2_000_000)
            value = round(float(value), 8)
            row(index, value, session, stamp, observation)
            if artifact == "duplicate" and index == 300:
                row(index, value, 2, stamp, observation + 500_000)
    manifest = create_dataset(capture, research)
    frozen, observations = load_dataset(research, manifest["id"])
    assert frozen == manifest
    mid = origin + 256 * 4_000_000
    end = origin + 512 * 4_000_000 + (180_000_000 if artifact == "interruption" else 0)
    config = experiments.Configuration(seed=42, threshold=3., size=8, draws=99,
                                       regime_windows=((utc_text(origin), utc_text(mid)), (utc_text(mid), utc_text(end))))
    result = historical_regimes.evaluate(manifest, observations, config)["findings"]
    expected = {"missing": (511, "descriptive_only"), "interruption": (512, "descriptive_only"),
                "session": (512, "descriptive_only"), "timestamp": (511, "descriptive_only")}
    if artifact in expected:
        assert (len(observations), result["inference"]["status"]) == expected[artifact]
    else:
        assert len(observations) == 512 and manifest["excluded"].get("duplicate_observation") == 1
    return {"manifest": manifest, "collections": [window["collection"] for window in result["windows"]],
            "inference": result["inference"], "detectors": result["change_points"],
            "capture_sha256": digest(capture), "frozen_dataset_reopened": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    registered = subprocess.check_output(["git", "show", f"{PREREGISTRATION}:{PROTOCOL.as_posix()}"])
    assert sha256(registered.replace(b"\r\n", b"\n")).hexdigest() == sha256(
        PROTOCOL.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    args.output.mkdir()
    trials = calibration_experiment()
    artifacts = {name: collection_fixture(args.output / name, name)
                 for name in ("missing", "interruption", "session", "timestamp", "duplicate")}
    for name, output in (("detector-trials.json", trials), ("collection-artifacts.json", artifacts)):
        (args.output / name).write_text(json.dumps(output, indent=2), encoding="utf-8")
    summary = {name: result["summary"] for name, result in trials.items()}
    (args.output / "detector-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({"families": len(summary), "calibration_windows": 4 * 255, "validation_windows": 8 * 192,
                      "scalar_reconstructions": 8 * 8, "collection_artifacts": len(artifacts),
                      "preregistration": PREREGISTRATION, "protocol_sha256": digest(PROTOCOL)}))


if __name__ == "__main__":
    main()

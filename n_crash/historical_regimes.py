"""Versioned, retrospective comparisons of immutable completed-round windows."""

from collections import defaultdict
from math import sqrt
import re

import numpy as np
from scipy.spatial.distance import jensenshannon

from .istanbul import istanbul
from .model_provenance import state_digest
from .research_control import check_cancelled
from .research_data import fingerprint, microseconds, utc_text
from .research_statistics import adjusted_pvalues, autocorrelations, entropy
from .temporal_diagnostics import bayesian_changes, cusum, structural_breaks, wilson


METHOD = "historical-regime-comparison"
VERSION = "historical-regime-comparison-1"
MINIMUM = 64
BANDS = (1.25, 1.5, 2., 3., 5., 10., 25.)
QUANTILES = (.1, .25, .5, .75, .9, .95, .99)
LAGS = 5
BLOCKS = (8, 16, 32)
MAX_PAIRS = 64
MIN_PAIRS = 8
MIN_COVERAGE = .5
GAP_US = 120_000_000
ALPHA = .05
CONTROL_TRIALS = 24
FEED = re.compile(r"feed-([1-9][0-9]{0,15})\Z")
ENDPOINTS = ("ks", "median_log", "tail_rate")
ASSUMPTIONS = (
    "Retrospective comparison of two disjoint completed-round windows. Conditional block permutations require "
    "exchangeable matched blocks within each capture session. Dependence across blocks or selective collection "
    "can invalidate this reference. Holm adjustment applies to the three prespecified comparisons in this study. "
    "CUSUM and Bayesian alarms are exploratory. Observed shifts do not identify a server algorithm."
)


def boundaries(windows, cutoff):
    if (not isinstance(windows, (tuple, list)) or len(windows) != 2
            or any(not isinstance(window, (tuple, list)) or len(window) != 2 for window in windows)):
        raise ValueError("Enter a reference window and a later comparison window.")
    try:
        parsed = tuple(tuple(microseconds(endpoint) for endpoint in window) for window in windows)
        stop = microseconds(cutoff)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Enter all four window boundaries as ISO-8601 times with a UTC offset.") from exc
    (a, b), (c, d) = parsed
    if not a < b <= c < d <= stop:
        raise ValueError("Use ordered, nonoverlapping windows ending at or before the exclusive development cutoff.")
    return parsed


def window_rows(rows, start, end):
    candidates = [row for row in rows if start <= row.start < end]
    kept = [row for row in candidates if row.start <= row.crash <= row.available < end]
    return kept, len(candidates) - len(kept)


def collection(rows):
    """Keep distinct streams separate and break adjacency where observation continuity is uncertain."""
    streams = defaultdict(list)
    for row in rows:
        streams[row.session].append(row)
    segments = {}
    gaps = sequence_jumps = 0
    for session, stream in streams.items():
        runs = [[stream[0]]]
        for left, right in zip(stream, stream[1:]):
            first, second = FEED.fullmatch(left.identifier), FEED.fullmatch(right.identifier)
            missing = first and second and int(second[1]) != int(first[1]) + 1
            gap = not 0 <= right.start - left.crash <= GAP_US
            gaps += int(gap)
            sequence_jumps += int(bool(missing))
            if gap or missing:
                runs.append([])
            runs[-1].append(right)
        segments[session] = runs
    diagnostics = {
        "sessions": len(streams), "runs": sum(map(len, segments.values())),
        "session_counts": {str(session): len(stream) for session, stream in sorted(streams.items())},
        "long_or_overlapping_intervals": gaps, "provider_identifier_discontinuities": sequence_jumps,
        "observed_rows_only": True,
    }
    return segments, diagnostics


def summarize(rows, limits, excluded, threshold):
    segments, quality = collection(rows)
    quality["unfinished_at_window_end"] = excluded
    values = np.asarray([row.multiplier for row in rows], dtype=float)
    ordered = np.sort(values)
    example = max((run for runs in segments.values() for run in runs), key=len, default=[])
    continuous = np.log([row.multiplier for row in example])
    acf = (autocorrelations(continuous, min(LAGS, len(continuous) - 1))
           if len(continuous) > 1 and np.ptp(continuous) > 0 else [])
    stamps = [utc_text(instant) for instant in limits]
    info = {"start": stamps[0], "end_exclusive": stamps[1],
            "istanbul_start": istanbul(stamps[0]).isoformat(), "istanbul_end_exclusive": istanbul(stamps[1]).isoformat(),
            "count": len(rows), "fingerprint": fingerprint(rows), "collection": quality,
            "log_acf": [float(item) for item in acf], "acf_retained_rows": len(example)}
    if not rows:
        return info, values, segments
    counts = np.bincount(np.searchsorted(BANDS, values, side="right"), minlength=len(BANDS) + 1)
    ranks = np.unique(np.linspace(0, len(rows) - 1, min(len(rows), 128), dtype=int))
    info.update(mean=float(values.mean()), median=float(np.median(values)),
                variance=float(values.var(ddof=1)) if len(rows) > 1 else None,
                quantiles=dict(zip(map(str, QUANTILES), map(float, np.quantile(values, QUANTILES)))),
                band_counts=counts.tolist(), entropy_bits=entropy(counts), tail_rate=float(np.mean(values > threshold)),
                ecdf=[[float(ordered[i]), int(np.searchsorted(ordered, ordered[i], side="right")) / len(rows)]
                      for i in ranks])
    info["by_session"] = {}
    for session, runs in sorted(segments.items()):
        sample = [row.multiplier for run in runs for row in run]
        info["by_session"][str(session)] = {"n": len(sample), "median": float(np.median(sample)),
                                            "tail_rate": sum(value > threshold for value in sample) / len(sample)}
    return info, values, segments


def ks_distance(left, right):
    first, second = np.sort(left), np.sort(right)
    support = np.r_[first, second]
    return float(np.max(np.abs(np.searchsorted(first, support, side="right") / len(first)
                               - np.searchsorted(second, support, side="right") / len(second))))


def endpoints(left, right, threshold):
    return {"ks": ks_distance(left, right),
            "median_log": float(np.median(np.log(right)) - np.median(np.log(left))),
            "tail_rate": float(np.mean(right > threshold) - np.mean(left > threshold))}


def matched_blocks(left, right, length):
    def blocks(runs):
        return [run[index:index + length] for run in runs
                for index in range(0, len(run) - length + 1, length)]

    pairs = []
    for session in sorted(left.keys() & right.keys()):
        first, second = blocks(left[session]), blocks(right[session])
        pairs.extend(zip(first, second))
    if len(pairs) > MAX_PAIRS:
        indices = np.linspace(0, len(pairs) - 1, MAX_PAIRS, dtype=int)
        pairs = [pairs[index] for index in indices]
    return pairs


def permutation(left, right, threshold, draws, seed, check):
    observed = endpoints(left.ravel(), right.ravel(), threshold)
    count = dict.fromkeys(ENDPOINTS, 0)
    intervals = defaultdict(list)
    rng = np.random.default_rng(seed)
    resample = np.random.default_rng(np.random.SeedSequence([seed, 1]))
    for _ in range(draws):
        check()
        swap = rng.integers(0, 2, (len(left), 1)).astype(bool)
        trial = endpoints(np.where(swap, right, left).ravel(), np.where(swap, left, right).ravel(), threshold)
        selected = resample.integers(0, len(left), len(left))
        for name, value in endpoints(left[selected].ravel(), right[selected].ravel(), threshold).items():
            intervals[name].append(value)
            count[name] += abs(trial[name]) >= abs(observed[name]) - 1e-12
    raw = {name: (1 + hits) / (1 + draws) for name, hits in count.items()}
    holm = adjusted_pvalues(raw)
    return {name: {"estimate": observed[name], "p": raw[name], "holm_p": holm[name],
                   "bootstrap_percentile_95": np.quantile(intervals[name], (.025, .975)).tolist()}
            for name in ENDPOINTS}


def controls(length, threshold, draws, seed, check, checkpoint):
    """Estimate the family-wide false-positive rate under independently generated IID input."""
    rng = np.random.default_rng(np.random.SeedSequence([seed, 2]))
    shape = (max(MIN_PAIRS, 256 // length), length)
    count = 0
    false_alarms = defaultdict(int)
    planted_first = defaultdict(list)
    for trial in range(CONTROL_TRIALS):
        checkpoint(.45 + .35 * trial / CONTROL_TRIALS)
        left, right = (np.exp(rng.exponential(.45, shape)) for _ in range(2))
        outcomes = permutation(left, right, threshold, draws, (seed + trial) % 2**32, check)
        count += any(value["holm_p"] < ALPHA for value in outcomes.values())
        train, target = np.log(left.ravel()), np.log(right.ravel())
        planted_shift = target.copy()
        onset = len(target) // 2
        planted_shift[onset:] += .8
        planted_alarms = alarms(train, planted_shift, check)[0]
        for name, indices in alarms(train, target, check)[0].items():
            false_alarms[name] += bool(indices)
            detections = [index - onset for index in planted_alarms[name] if index >= onset]
            if detections:
                planted_first[name].append(detections[0])
    planted = permutation(np.exp(rng.exponential(.45, shape)), np.exp(.8 + rng.exponential(.45, shape)),
                          threshold, draws, seed, check)
    rate = wilson(count, CONTROL_TRIALS)
    return {"trials": CONTROL_TRIALS, "family_false_positives": count, "family_false_positive_rate": count / CONTROL_TRIALS,
            "wilson_95": rate, "planted_shift_detected": any(x["holm_p"] < ALPHA for x in planted.values()),
            "detectors": {name: {"null_window_alarms": hits, "null_window_wilson_95": wilson(hits, CONTROL_TRIALS),
                                 "planted_detections": len(planted_first[name]),
                                 "median_delay_rounds": float(np.median(planted_first[name])) if planted_first[name] else None}
                          for name, hits in false_alarms.items()},
            "generator": "Independent exponential log multipliers. Planted right location shift of 0.8 log units."}


def alarms(train, test, check):
    center, variance = float(train.mean()), max(float(train.var()), 1e-8)
    flags, mass = bayesian_changes(test, center, variance, check)
    output = {"cusum": cusum(test, center, sqrt(variance)), "bayesian": flags}
    if len(test) >= 192:
        try:
            output["pelt"] = structural_breaks(test, variance)
        except ImportError:
            pass
    return output, center, variance, mass


def change_evidence(left, right, check):
    common = left.keys() & right.keys()
    if not common:
        return {"status": "unavailable", "reason": "The two windows share no capture session."}
    def longest(segments, session):
        return max(segments[session], key=len)

    session = max(sorted(common), key=lambda key: min(len(longest(left, key)), len(longest(right, key))))
    start, target = longest(left, session)[-4096:], longest(right, session)[:4096]
    if min(len(start), len(target)) < 64:
        return {"status": "unavailable", "reason": "Both windows need at least 64 uninterrupted observations in a shared session."}
    train, test = (np.log([row.multiplier for row in items]) for items in (start, target))
    if np.ptp(train) == 0:
        return {"status": "unavailable", "reason": "The reference run has no log-multiplier variation."}
    detectors, center, variance, mass = alarms(train, test, check)
    result = {name: {"count": len(indices), "first_indices": indices[:32],
                     "first_observed_utc": [utc_text(target[index].start) for index in indices[:32]]}
              for name, indices in detectors.items()}
    pelt = ("available" if "pelt" in detectors else
            "requires at least 192 comparison observations" if len(test) < 192 else "optional ruptures dependency unavailable")
    return {"status": "exploratory", "capture_session": session, "reference_count": len(start),
            "comparison_count": len(target), "reference_log_mean": center, "reference_log_variance": variance,
            "reference_digest": fingerprint(start), "comparison_digest": fingerprint(target),
            "maximum_short_run_mass": mass, "detectors": result, "pelt": pelt}


def evaluate(manifest, rows, config, *, callback=None, cancel=None):
    def check():
        check_cancelled(cancel)

    def progress(fraction):
        check()
        if callback is not None:
            callback(fraction)

    progress(.1)
    groups = []
    for bounds in boundaries(config.regime_windows, manifest["research_cutoff"]):
        kept, excluded = window_rows(rows, *bounds)
        groups.append(summarize(kept, bounds, excluded, config.threshold))
    (reference, first, left), (comparison, second, right) = groups
    active = min(len(first), len(second)) >= MINIMUM
    table = {"status": "insufficient_observations"}
    inference = {"status": "descriptive_only", "reason": "Each window needs at least 64 completed observations."}
    if active:
        table = {"status": "available", **endpoints(first, second, config.threshold),
                 "mean_change": comparison["mean"] - reference["mean"], "median_change": comparison["median"] - reference["median"],
                 "variance_change": comparison["variance"] - reference["variance"],
                 "entropy_change_bits": comparison["entropy_bits"] - reference["entropy_bits"],
                 "jensen_shannon_divergence_bits": float(jensenshannon(reference["band_counts"], comparison["band_counts"], base=2.) ** 2),
                 "quantile_changes": {key: comparison["quantiles"][key] - value for key, value in reference["quantiles"].items()}}
        pairs = matched_blocks(left, right, config.size)
        matched_count = len(pairs) * config.size
        diagnostics = [reference["collection"], comparison["collection"]]
        blocked = any(item["long_or_overlapping_intervals"] or item["provider_identifier_discontinuities"]
                      or item["unfinished_at_window_end"]
                      for item in diagnostics)
        shares = [matched_count / len(first), matched_count / len(second)]
        inference = {"status": "descriptive_only", "reason": "Too few matched uninterrupted blocks in shared capture sessions.",
                     "matched_block_pairs": len(pairs), "matched_fraction": shares}
        if blocked:
            inference["reason"] = "Capture discontinuities prevent a distribution inference on the selected windows."
        elif len(pairs) >= MIN_PAIRS and min(shares) >= MIN_COVERAGE:
            a, b = (np.asarray([[item.multiplier for item in pair[column]] for pair in pairs]) for column in range(2))
            progress(.25)
            tests = permutation(a, b, config.threshold, config.draws, config.seed, check)
            progress(.45)
            synthetic = controls(config.size, config.threshold, config.draws, config.seed, check, progress)
            calibrated = synthetic["planted_shift_detected"] and synthetic["family_false_positives"] <= 3
            status = ("supported_under_assumptions" if calibrated and any(row["holm_p"] < ALPHA for row in tests.values())
                      else "insufficient_evidence" if calibrated else "synthetic_control_warning")
            inference = {**inference, "status": status, "reason": "Matched-block permutation under declared assumptions.",
                         "tests": tests, "synthetic_controls": synthetic, "paired_blocks_sha256": state_digest(
                             [[fingerprint(first), fingerprint(second)] for first, second in pairs])}
    progress(.85)
    changes = change_evidence(left, right, check)
    progress(1.)
    return {"method": METHOD, "version": VERSION, "assumptions": ASSUMPTIONS,
            "sample_size": len(first) + len(second),
            "findings": {"windows": [reference, comparison], "comparison": table, "inference": inference,
                         "change_points": changes, "shared_capture_sessions": len(left.keys() & right.keys()),
                         "threshold": config.threshold, "band_boundaries": list(BANDS), "draws": config.draws,
                         "block_size": config.size, "alternative_explanations": [
                             "Changes in capture coverage or session mix.",
                             "Serial dependence, heavy tails or ordinary sampling variation.",
                             "Time selection, missing observations or changes in the observed population."]}}

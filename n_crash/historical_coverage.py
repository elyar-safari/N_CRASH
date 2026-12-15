"""Retrospective split-conformal coverage and session-bounded moving blocks."""

from hashlib import sha256
from itertools import groupby
from math import log
from random import Random

import numpy as np

from .model_provenance import state_digest
from .phase2_statistics import CONFORMAL_LOG_TOLERANCE, conformal_bounds, conformal_radius
from .research_control import check_cancelled
from .research_data import fingerprint, split_indices


METHOD = "historical-interval-coverage"
VERSION = "historical-interval-coverage-1"
GRID_VERSION = "historical-coverage-block-grid-1"
GRID_PROTOCOL_SHA256 = "bce732b79bdf59ca096ba26281e11714eb61acf51be207bc17762381b75c064c"
GRID_LENGTHS = (8, 16, 32, 64)
GRID_SEED = 42
GRID_DRAWS = 199
GRID_DEFAULT_SIZE = 32
MINIMUM = 80
TARGETS = ((80, .2), (90, .1))
MIN_VARIABLE_BLOCKS = 4
ASSUMPTIONS = ("Retrospective split-conformal interval coverage on a chronological development holdout. "
               "Coverage guarantees require exchangeability. Moving-block percentile bounds describe "
               "resampling variability conditional on the fitted intervals and the selected block length. "
               "Interpret them with the within-session dependence, gaps and possible shifts in mind.")


def moving_block_coverage(scores, sessions, length, seed, draws, *, cancel=None, checkpoint=None):
    """Sample full moving blocks and truncate the final draw within each run."""
    runs = [(session, sum(1 for _ in rows)) for session, rows in groupby(sessions)]
    variable_blocks = sum(size // length for _, size in runs if size > length)
    fixed_rows = sum(size for _, size in runs if size <= length)
    design = {"method": "non-circular within-session moving blocks", "seed": seed, "draws": draws,
              "block_length": length, "run_lengths": [size for _, size in runs],
              "fixed_rows": fixed_rows, "complete_variable_blocks": variable_blocks}
    if any(session <= 0 for session, _ in runs):
        return dict(design, status="missing_capture_sessions"), {}
    if variable_blocks < MIN_VARIABLE_BLOCKS:
        return dict(design, status="insufficient_variable_blocks"), {}

    offsets, widths, choices, fixed = [], [], [], []
    offset = 0
    for _, size in runs:
        if size <= length:
            fixed.append((offset, offset + size))
        else:
            for position in range(0, size, length):
                offsets.append(offset)
                widths.append(min(length, size - position))
                choices.append(size - length + 1)
        offset += size

    counts = np.zeros((draws, scores.shape[0]), dtype=np.int64)
    prefix = np.pad(scores.cumsum(axis=1, dtype=np.int64), ((0, 0), (1, 0)))
    fixed_hits = sum((prefix[:, stop] - prefix[:, start] for start, stop in fixed), np.zeros(scores.shape[0], dtype=np.int64))
    rng = Random(seed)
    selections = sha256()
    for index in range(draws):
        if index % 64 == 0:
            check_cancelled(cancel)
            if checkpoint:
                checkpoint(.2 + .75 * index / draws)
        starts = np.fromiter((first + rng.randrange(count) for first, count in zip(offsets, choices, strict=True)),
                             dtype="<i4", count=len(offsets))
        selections.update(starts.tobytes())
        counts[index] = fixed_hits + (prefix[:, starts + widths] - prefix[:, starts]).sum(axis=1)
    check_cancelled(cancel)
    return dict(design, status="available", sampled_start_sha256=selections.hexdigest()), counts.T


def resampled_coverage(flags, sessions, length, config, *, checkpoint, cancel):
    check_cancelled(cancel)
    design, draws = moving_block_coverage(np.asarray(list(flags.values())), sessions, length, config.seed,
                                         config.draws, cancel=cancel, checkpoint=checkpoint)
    summaries = {key: {"coverage_block_95": None, "resampled_covered_sha256": None,
                       "coverage_resampling_status": design["status"]} for key in flags}
    if design["status"] == "available":
        for key, counts in zip(flags, draws, strict=True):
            summaries[key].update(
                coverage_block_95=np.quantile(counts / len(sessions), [.025, .975]).tolist(),
                resampled_covered_sha256=state_digest(counts.tolist()),
                coverage_resampling_status="constant_resamples" if counts.min() == counts.max() else "available")
    return design, summaries


def evaluate(observations, config, *, callback=None, cancel=None):
    check_cancelled(cancel)
    values = np.asarray([row.multiplier for row in observations], dtype=float)
    if not MINIMUM <= len(values) <= 50_000 or not np.isfinite(values).all() or np.any((values < 1) | (values > 10_000_000)):
        raise ValueError("Choose 80–50,000 development observations from 1× through 10,000,000×.")
    if callback:
        callback(0.)
    partitions, purged = split_indices(observations)
    partitions_evidence = {
        name: {"count": len(indices), "purged": purged[name],
               "sha256": fingerprint(observations[index] for index in indices),
               "first_start_us": observations[indices[0]].start if indices else None,
               "latest_receipt_us": max((observations[index].available for index in indices), default=None)}
        for name, indices in partitions.items()
    }
    findings = {"status": "complete", "partitions": partitions_evidence, "fit": None,
                "coverage": {}, "resampling": None}
    grid = None
    if config.coverage_grid_version is not None:
        grid = {"version": GRID_VERSION, "protocol_sha256": GRID_PROTOCOL_SHA256, "lengths": list(GRID_LENGTHS),
                "seed": GRID_SEED, "draws": GRID_DRAWS, "length_selection": "report_all",
                "entries": {str(length): {"status": "no_calibrated_intervals", "resampling": None, "coverage": {}}
                            for length in GRID_LENGTHS}}
        findings["block_length_sensitivity"] = grid
    result = {"method": METHOD, "version": GRID_VERSION if grid else VERSION, "assumptions": ASSUMPTIONS,
              "sample_size": len(values),
              "findings": findings}
    training, calibration, holdout = (partitions[name] for name in ("train", "calibration", "holdout"))
    if not training or not calibration:
        findings["status"] = "insufficient_partitions"
        return result
    logged = np.fromiter(map(log, values), dtype=float, count=len(values))
    center = float(np.median(logged[training]))
    scores = np.abs(logged[calibration] - center)
    findings["fit"] = {"formula": "log-median-split-conformal", "version": "1", "center_log": center}
    flags = {}
    for level, alpha in TARGETS:
        key = str(level)
        target = level / 100
        radius = conformal_radius(scores, alpha)
        if radius is None:
            findings["coverage"][key] = {"target": target, "status": "insufficient_calibration", "rounds": len(holdout)}
            continue
        low, high = conformal_bounds(center, radius)
        below = logged[holdout] < low - CONFORMAL_LOG_TOLERANCE
        above = logged[holdout] > high + CONFORMAL_LOG_TOLERANCE
        flags[key] = ~(below | above)
        covered = int(flags[key].sum())
        findings["coverage"][key] = {
            "target": target, "status": "available", "rounds": len(holdout), "radius_log": radius,
            "interval_log": [float(low), float(high)], "interval_multiplier": np.exp([low, high]).tolist(),
            "below": int(below.sum()), "above": int(above.sum()), "covered": covered,
            "coverage": covered / len(holdout), "coverage_error": covered / len(holdout) - target,
        }
    if flags:
        sessions = [observations[i].session for i in holdout]
        if grid is None:
            design, summaries = resampled_coverage(flags, sessions, config.size, config, checkpoint=callback, cancel=cancel)
            findings["resampling"] = design
            for key, summary in summaries.items():
                findings["coverage"][key].update(summary)
        else:
            for index, length in enumerate(GRID_LENGTHS):
                checkpoint = (lambda progress, index=index: callback((index + progress) / len(GRID_LENGTHS))) if callback else None
                design, summaries = resampled_coverage(flags, sessions, length, config, checkpoint=checkpoint, cancel=cancel)
                grid["entries"][str(length)] = {"status": design["status"], "resampling": design, "coverage": summaries}
    return result

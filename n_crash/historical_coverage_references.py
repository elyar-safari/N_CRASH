"""Scalar reference for chronological interval scores and archived block draws."""

from hashlib import sha256
from math import exp, isclose, log
from random import Random
from statistics import median

from .historical_coverage import GRID_DRAWS, GRID_LENGTHS, GRID_PROTOCOL_SHA256, GRID_SEED, GRID_VERSION, METHOD, VERSION
from .model_provenance import state_digest
from .numerical_references import check
from .research_data import fingerprint


def order_statistic_interval(counts, total):
    ordered = sorted(counts)
    endpoints = []
    for quantile in (1, 39):
        index, numerator = divmod((len(ordered) - 1) * quantile, 40)
        value = ordered[index] * (40 - numerator) + ordered[min(index + 1, len(ordered) - 1)] * numerator
        endpoints.append(value / (40 * total))
    return endpoints


def scalar_resampling(scored, sessions, length, config, cancel):
    boundaries = [0]
    for index in range(1, len(sessions)):
        if sessions[index - 1] != sessions[index]:
            boundaries.append(index)
    boundaries.append(len(sessions))
    runs = list(zip(boundaries[:-1], boundaries[1:], strict=True))
    sizes = [end - start for start, end in runs]
    variable = [(start, end) for start, end in runs if end - start > length]
    variable_blocks = sum((end - start) // length for start, end in variable)
    fixed = [(start, end) for start, end in runs if end - start <= length]
    result = {"method": "non-circular within-session moving blocks", "seed": config.seed, "draws": config.draws,
              "block_length": length, "run_lengths": sizes, "fixed_rows": sum(end - start for start, end in fixed),
              "complete_variable_blocks": variable_blocks}
    if min(sessions) <= 0:
        return dict(result, status="missing_capture_sessions"), {}
    if variable_blocks < 4:
        return dict(result, status="insufficient_variable_blocks"), {}
    fixed_hits = {level: sum(sum(flags[first:last]) for first, last in fixed) for level, flags in scored.items()}
    sequences = {level: [] for level in scored}
    sampled = sha256()
    rng = Random(config.seed)
    for _ in range(config.draws):
        cancel()
        totals = fixed_hits.copy()
        for run_start, run_end in variable:
            rows_left = run_end - run_start
            while rows_left:
                start = rng.randrange(run_start, run_end - length + 1)
                sampled.update(start.to_bytes(4, "little"))
                used = min(length, rows_left)
                for level, flags in scored.items():
                    totals[level] += sum(flags[start:start + used])
                rows_left -= used
        for level, hits in totals.items():
            sequences[level].append(hits)
    return dict(result, status="available", sampled_start_sha256=sampled.hexdigest()), sequences


def reference_resamples(scored, sessions, length, config, cancel):
    design, draws = scalar_resampling(scored, sessions, length, config, cancel)
    summaries = {}
    for level in scored:
        result = {"coverage_block_95": None, "resampled_covered_sha256": None,
                  "coverage_resampling_status": design["status"]}
        if level in draws:
            counts = draws[level]
            result.update(coverage_block_95=order_statistic_interval(counts, len(sessions)),
                          resampled_covered_sha256=state_digest(counts),
                          coverage_resampling_status="constant_resamples" if min(counts) == max(counts) else "available")
        summaries[level] = result
    return design, summaries


def reference(calculation, observations, config, cancel):
    """Rebuild the frozen partitions and historical outcomes without calling the fitter or resampler."""
    rows = []

    def compare(label, valid):
        rows.append(check(METHOD, label, int(bool(valid)), 1))

    def equal(label, actual, expected):
        if isinstance(expected, dict):
            compare(label + " fields", isinstance(actual, dict) and actual.keys() == expected.keys())
            if isinstance(actual, dict):
                for name, expected_field in expected.items():
                    equal(f"{label} · {name}", actual.get(name), expected_field)
        elif isinstance(expected, list) and expected and type(expected[0]) is float:
            compare(label, isinstance(actual, list) and len(actual) == len(expected)
                    and all(type(x) in (float, int) and isclose(x, y, rel_tol=2e-13, abs_tol=2e-13)
                            for x, y in zip(actual, expected, strict=True)))
        elif type(expected) is float:
            compare(label, type(actual) in (int, float) and isclose(actual, expected, rel_tol=2e-13, abs_tol=2e-13))
        else:
            compare(label, type(actual) is type(expected) and actual == expected)

    has_grid = config.coverage_grid_version == GRID_VERSION
    compare("Coverage method, version and frozen sample size", calculation.get("method") == METHOD
            and calculation.get("version") == (GRID_VERSION if has_grid else VERSION)
            and calculation.get("sample_size") == len(observations))
    size = len(observations)
    edges = (0, int(.55 * size), int(.70 * size), int(.82 * size), size)
    partitions, evidence = {}, {}
    for name, start, stop in zip(("train", "validation", "calibration", "holdout"), edges[:-1], edges[1:], strict=True):
        cancel()
        cohort = [row for row in observations[start:stop] if stop == size or row.available < observations[stop].start]
        partitions[name] = cohort
        evidence[name] = {"count": len(cohort), "purged": stop - start - len(cohort), "sha256": fingerprint(cohort),
                          "first_start_us": cohort[0].start if cohort else None,
                          "latest_receipt_us": max((row.available for row in cohort), default=None)}
    training, calibration, holdout = (partitions[name] for name in ("train", "calibration", "holdout"))
    expected = {"status": "complete", "partitions": evidence, "fit": None, "coverage": {}, "resampling": None}
    entries = {}
    if has_grid:
        compare("Grid uses the registered seed and draws per block length", (config.seed, config.draws) == (GRID_SEED, GRID_DRAWS))
        entries = {str(length): {"status": "no_calibrated_intervals", "resampling": None, "coverage": {}}
                   for length in GRID_LENGTHS}
        expected["block_length_sensitivity"] = {
            "version": GRID_VERSION, "protocol_sha256": GRID_PROTOCOL_SHA256, "lengths": list(GRID_LENGTHS),
            "seed": GRID_SEED, "draws": GRID_DRAWS, "length_selection": "report_all", "entries": entries,
        }
    if not training or not calibration:
        expected["status"] = "insufficient_partitions"
        equal("Historical interval coverage", calculation["findings"], expected)
        return rows
    compare("Training receipts precede calibration and calibration receipts precede holdout",
            max(row.available for row in training) < calibration[0].start
            and max(row.available for row in calibration) < holdout[0].start)
    center = median(log(row.multiplier) for row in training)
    residuals = sorted(abs(log(row.multiplier) - center) for row in calibration)
    actuals = [log(row.multiplier) for row in holdout]
    expected["fit"] = {"formula": "log-median-split-conformal", "version": "1", "center_log": center}
    scored = {}
    for numerator in (80, 90):
        level = str(numerator)
        target = numerator / 100
        rank = ((len(residuals) + 1) * numerator + 99) // 100
        row = {"target": target, "status": "insufficient_calibration", "rounds": len(holdout)}
        expected["coverage"][level] = row
        if rank > len(residuals):
            continue
        radius = residuals[rank - 1]
        low, high = max(0., center - radius), center + radius
        scored[level] = [low - 1e-12 <= value <= high + 1e-12 for value in actuals]
        hits = sum(scored[level])
        row.update(status="available", radius_log=radius, interval_log=[low, high],
                   interval_multiplier=[exp(low), exp(high)], below=sum(value < low - 1e-12 for value in actuals),
                   above=sum(value > high + 1e-12 for value in actuals), covered=hits,
                   coverage=hits / len(actuals), coverage_error=hits / len(actuals) - target)
    if scored:
        sessions = [row.session for row in holdout]
        if has_grid:
            for length in GRID_LENGTHS:
                cancel()
                design, summaries = reference_resamples(scored, sessions, length, config, cancel)
                entries[str(length)] = {"status": design["status"], "resampling": design, "coverage": summaries}
        else:
            design, summaries = reference_resamples(scored, sessions, config.size, config, cancel)
            expected["resampling"] = design
            for level, summary in summaries.items():
                expected["coverage"][level].update(summary)
    equal("Historical interval coverage", calculation["findings"], expected)
    return rows

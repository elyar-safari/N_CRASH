"""Independent numerical references for an archived retrospective regime comparison."""

from bisect import bisect_right
from collections import Counter, defaultdict
from math import exp, fsum, isclose, log, log2, sqrt
from statistics import median, variance

import numpy as np

from .historical_regimes import BANDS, GAP_US, MAX_PAIRS, QUANTILES
from .model_provenance import state_digest
from .research_control import check_cancelled
from .research_data import fingerprint, microseconds, utc_text
from .statistical_references import interpolated_quantile


def near(left, right):
    return isclose(left, right, abs_tol=1e-11, rel_tol=1e-11)


def scores(first, second, threshold):
    a, b = Counter(first), Counter(second)
    signed = distance = 0
    for value in sorted(a.keys() | b.keys()):
        signed += a[value] * len(second) - b[value] * len(first)
        distance = max(distance, abs(signed))
    return {"ks": distance / (len(first) * len(second)),
            "median_log": median(map(log, second)) - median(map(log, first)),
            "tail_rate": sum(x > threshold for x in second) / len(second) - sum(x > threshold for x in first) / len(first)}


def intervals(probabilities):
    return -fsum(p * log2(p) for p in probabilities if p)


def rank_runs(rows):
    streams = defaultdict(list)
    gaps = jumps = 0
    for row in rows:
        runs = streams[row.session]
        if not runs:
            runs.append([])
        else:
            previous = runs[-1][-1]
            gap = row.start < previous.crash or row.start > previous.crash + GAP_US
            previous_id, current_id = previous.identifier.split("-"), row.identifier.split("-")
            jump = (len(previous_id) == len(current_id) == 2 and previous_id[0] == current_id[0] == "feed"
                    and all(part.isascii() and part.isdigit() and 0 < len(part) <= 16 and part[0] != "0"
                            for part in (previous_id[1], current_id[1]))
                    and int(current_id[1]) - int(previous_id[1]) != 1)
            gaps += gap
            jumps += jump
            if gap or jump:
                runs.append([])
        runs[-1].append(row)
    return streams, gaps, jumps


def window_checks(saved, rows, streams, excluded, gaps, jumps, threshold):
    values = sorted(row.multiplier for row in rows)
    contiguous = max((run for runs in streams.values() for run in runs), key=len, default=[])
    logged = [log(row.multiplier) for row in contiguous]
    if len(set(logged)) > 1:
        center = fsum(logged) / len(logged)
        centered = [value - center for value in logged]
    else:
        centered = []
    total = fsum(value**2 for value in centered)
    acf = [fsum(a * b for a, b in zip(centered, centered[lag:])) / total
           for lag in range(1, min(6, len(logged)))] if total else []
    counts = Counter(bisect_right(BANDS, value) for value in values)
    quality = saved["collection"]
    proven = (saved["count"] == len(rows) and saved["fingerprint"] == fingerprint(rows)
              and quality["unfinished_at_window_end"] == excluded
              and quality["long_or_overlapping_intervals"] == gaps
              and quality["provider_identifier_discontinuities"] == jumps
              and quality["runs"] == sum(map(len, streams.values())) and quality["sessions"] == len(streams)
              and saved["acf_retained_rows"] == len(contiguous) and len(saved["log_acf"]) == len(acf)
              and all(near(a, b) for a, b in zip(acf, saved["log_acf"])))
    expected_sources = {str(key): [row.multiplier for run in runs for row in run] for key, runs in streams.items()}
    if not values:
        return proven and "mean" not in saved
    return (proven and quality["session_counts"] == {key: len(data) for key, data in expected_sources.items()}
            and saved["by_session"].keys() == expected_sources.keys()
            and all(saved["by_session"][key]["n"] == len(data)
                    and near(saved["by_session"][key]["median"], median(data))
                    and near(saved["by_session"][key]["tail_rate"], sum(x > threshold for x in data) / len(data))
                    for key, data in expected_sources.items())
            and saved["band_counts"] == [counts[i] for i in range(len(BANDS) + 1)]
            and near(saved["mean"], fsum(values) / len(values)) and near(saved["median"], median(values))
            and (near(saved["variance"], variance(values)) if len(values) > 1 else saved["variance"] is None)
            and near(saved["entropy_bits"], intervals([n / len(values) for n in counts.values()]))
            and near(saved["tail_rate"], sum(x > threshold for x in values) / len(values))
            and saved["quantiles"].keys() == {str(q) for q in QUANTILES}
            and all(near(saved["quantiles"][str(q)], interpolated_quantile(values, q)) for q in QUANTILES)
            and all(near(probability, bisect_right(values, x) / len(values)) for x, probability in saved["ecdf"]))


def paired_reference(left, right, config, saved, cancel):
    def chunks(all_runs):
        length = config.size
        return [tuple(run[i - length:i]) for run in all_runs for i in range(length, len(run) + 1, length)]

    pairs = [pair for key in sorted(left.keys() & right.keys()) for pair in zip(chunks(left[key]), chunks(right[key]))]
    if len(pairs) > MAX_PAIRS:
        pairs = [pairs[int(i * ((len(pairs) - 1) / (MAX_PAIRS - 1)))] for i in range(MAX_PAIRS)]
    pairs_sha = state_digest([[fingerprint(a), fingerprint(b)] for a, b in pairs])
    sequences = [([item.multiplier for item in a], [item.multiplier for item in b]) for a, b in pairs]

    def statistic(plans):
        first, second = [], []
        for a, b in plans:
            first.extend(a)
            second.extend(b)
        return scores(first, second, config.threshold)

    actual = statistic(sequences)
    null_counts = dict.fromkeys(actual, 0)
    bootstrap = defaultdict(list)
    permutation = np.random.default_rng(config.seed)
    resampling = np.random.default_rng(np.random.SeedSequence([config.seed, 1]))
    for _ in range(config.draws):
        check_cancelled(cancel)
        alternative = statistic((b, a) if swap else (a, b) for (a, b), swap in zip(
            sequences, permutation.integers(0, 2, len(pairs))))
        estimate = statistic(sequences[index] for index in resampling.integers(0, len(pairs), len(pairs)))
        for name, value in actual.items():
            null_counts[name] += abs(alternative[name]) >= abs(value) - 1e-12
            bootstrap[name].append(estimate[name])
    raw = {name: (count + 1) / (config.draws + 1) for name, count in null_counts.items()}
    holm = 0.
    valid = saved["paired_blocks_sha256"] == pairs_sha and saved["matched_block_pairs"] == len(pairs)
    for index, name in enumerate(sorted(raw, key=raw.get)):
        holm = min(1., max(holm, (len(raw) - index) * raw[name]))
        tested = saved["tests"][name]
        estimates = sorted(bootstrap[name])
        valid &= (near(tested["estimate"], actual[name]) and near(tested["p"], raw[name])
                  and near(tested["holm_p"], holm) and len(tested["bootstrap_percentile_95"]) == 2
                  and all(near(value, interpolated_quantile(estimates, q))
                          for value, q in zip(tested["bootstrap_percentile_95"], (.025, .975))))
    return valid


def detector_reference(left, right, saved, cancel):
    if saved["status"] != "exploratory":
        return True
    session = saved["capture_session"]
    training = max(left[session], key=len)[-4096:]
    comparison = max(right[session], key=len)[:4096]
    train, target = ([log(row.multiplier) for row in group] for group in (training, comparison))
    center = fsum(train) / len(train)
    noise = max(fsum((x - center)**2 for x in train) / len(train), 1e-8)
    onward = [0., 0.]
    floors = [0., 0.]
    flags = []
    for index, value in enumerate(target[1:], 1):
        score = (value - center) / sqrt(noise)
        for side, direction in enumerate((1, -1)):
            onward[side] += direction * score - .4
            floors[side] = min(onward[side], floors[side])
        if max(a - b for a, b in zip(onward, floors)) > 12:
            flags.append(index)
            floors = onward.copy()
    checks = {"cusum": flags, "bayesian": []}
    mass = [1.]
    maximum = 0.
    for index, value in enumerate(target):
        if not index % 64:
            check_cancelled(cancel)
        weights = []
        preceding = 0.
        for count, probability in enumerate(mass):
            if count:
                preceding += target[index - count]
            predictive_var = noise * (count + 2) / (count + 1)
            mean = (center + preceding) / (count + 1)
            weights.append(probability * exp(-.5 * (value - mean)**2 / predictive_var) / sqrt(predictive_var))
        mass = [fsum(weights) / 240, *(weight * 239 / 240 for weight in weights[:240])]
        norm = fsum(mass)
        mass = [weight / norm for weight in mass] if norm > 0 else [1.]
        short = fsum(mass[:12])
        if index > 60:
            maximum = max(maximum, short)
            if short >= .55 and (not checks["bayesian"] or index - checks["bayesian"][-1] > 60):
                checks["bayesian"].append(index)
    valid = (saved["reference_digest"] == fingerprint(training)
            and saved["comparison_digest"] == fingerprint(comparison)
            and saved["reference_count"] == len(training) and saved["comparison_count"] == len(comparison)
            and near(saved["reference_log_mean"], center) and near(saved["reference_log_variance"], noise)
            and near(saved["maximum_short_run_mass"], maximum)
            and all(saved["detectors"][name] == {"count": len(positions), "first_indices": positions[:32],
                                                "first_observed_utc": [utc_text(comparison[index].start) for index in positions[:32]]}
                    for name, positions in checks.items()))
    if saved["pelt"] == "available":
        pelt = saved["detectors"]["pelt"]
        if pelt["count"] > len(pelt["first_indices"]):
            # The archive caps exported markers. Deterministic replay checks the complete count.
            return valid
        points = pelt["first_indices"]
        return (valid and pelt["count"] == len(points)
                and pelt["first_observed_utc"] == [utc_text(comparison[index].start) for index in points]
                and structural_reference(target, noise, points, cancel))
    return valid


def structural_reference(values, variance, points, cancel):
    """Check the recorded segmentation's objective against an unpruned grid search."""
    count = len(values)
    minimum, step = 96, 8
    if count < 2 * minimum or len(points) != len(set(points)):
        return False
    if any(type(point) is not int or point % step or not minimum <= point <= count - minimum for point in points):
        return False
    edges = [0, *points, count]
    if any(b - a < minimum for a, b in zip(edges, edges[1:])):
        return False
    penalty = max(10 * variance * log(count), 1e-8)
    sums = np.r_[0., np.cumsum(values)]
    squares = np.r_[0., np.cumsum(np.square(values))]

    def cost(left, right):
        return squares[right] - squares[left] - (sums[right] - sums[left])**2 / (right - left) + penalty

    optimal = {0: 0.}
    for end in [*range(minimum, count, step), count]:
        check_cancelled(cancel)
        optimal[end] = min(value + cost(start, end) for start, value in optimal.items() if end - start >= minimum)
    return near(fsum(cost(a, b) for a, b in zip(edges, edges[1:])), optimal[count])


def verify(calculation, observations, config, cutoff, cancel=None):
    findings = calculation["findings"]
    windows, groups, outcomes = findings["windows"], [], []
    for saved, bounds in zip(windows, config.regime_windows, strict=True):
        check_cancelled(cancel)
        start, stop = map(microseconds, bounds)
        possible = [row for row in observations if start <= row.start < stop]
        rows = [row for row in possible if row.start <= row.crash <= row.available < stop]
        streams, gaps, jumps = rank_runs(rows)
        groups.append((rows, streams))
        outcomes.append({"name": f"Frozen window {len(groups)} and scalar statistics",
                         "passed": start < stop <= microseconds(cutoff) and
                         [saved["start"], saved["end_exclusive"]] == list(bounds) and
                         window_checks(saved, rows, streams, len(possible) - len(rows), gaps, jumps, config.threshold)})
    (first, left), (second, right) = groups
    table = findings["comparison"]
    if table["status"] == "available":
        expected = scores([row.multiplier for row in first], [row.multiplier for row in second], config.threshold)
        a, b = ([count / item["count"] for count in item["band_counts"]] for item in windows)
        blend = [(x + y) / 2 for x, y in zip(a, b)]
        expected["jensen_shannon_divergence_bits"] = intervals(blend) - (intervals(a) + intervals(b)) / 2
        for key, name in (("mean", "mean_change"), ("median", "median_change"),
                          ("variance", "variance_change"), ("entropy_bits", "entropy_change_bits")):
            expected[name] = windows[1][key] - windows[0][key]
        quantiles = {key: value - windows[0]["quantiles"][key] for key, value in windows[1]["quantiles"].items()}
        outcomes.append({"name": "Pooled ranks, tail difference and Jensen–Shannon divergence",
                         "passed": all(near(table[key], expected[key]) for key in expected)
                         and all(near(table["quantile_changes"][key], value) for key, value in quantiles.items())})
    if "tests" in findings["inference"]:
        outcomes.append({"name": "Matched blocks, permutation, Holm and percentile interval",
                         "passed": paired_reference(left, right, config, findings["inference"], cancel)})
    outcomes.append({"name": "Scalar CUSUM and Bayesian rolling alarm reconstruction",
                     "passed": detector_reference(left, right, findings["change_points"], cancel)})
    return outcomes

"""Chronological temporal studies over a frozen development dataset."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time
from math import ceil, isfinite, log, sqrt
from statistics import fmean, median
from zoneinfo import ZoneInfo

import numpy as np

from .datasets import DEVELOPMENT_END
from .historical_regimes import MIN_COVERAGE, MIN_PAIRS, change_evidence, collection, ks_distance, matched_blocks, permutation
from .model_provenance import state_digest
from .research_control import check_cancelled
from .research_data import fingerprint, microseconds, utc_text
from .research_statistics import adjusted_pvalues, autocorrelations
from .sequence_references import levinson_durbin
from .time_research import INTERVALS, clock, clock_contains, minute_of, local_time, statistics, validate_thresholds


METHOD = "temporal-research"
VERSION = "temporal-research-1"
STAGES = ("discovery", "validation", "holdout")
MAX_CANDIDATES = 16
BLOCK = 8
DRAWS = 199
SEED = 42157
ASSUMPTIONS = ("Retrospective evidence within a frozen development dataset. Local chronological splits purge late receipts. "
               "The scanner uses an equally long neighboring clock window as reference. Matched-block inference requires "
               "exchangeability within capture sessions and adequate continuity. Holm controls the locked validation "
               "and holdout family within one batch. Overlapping runs and repeated choices remain exploratory.")
NO_SEQUENCES = "Insufficient verified consecutive rounds. Capture gaps and undocumented identifier jumps break adjacency."


@dataclass(frozen=True)
class Study:
    first: str
    validation: str
    holdout: str
    end: str
    zone: str = "Europe/Istanbul"
    widths: tuple = INTERVALS
    thresholds: tuple = (2.,)
    minimum: int = 30
    alpha: float = .05
    endpoint: str = "tail_rate"
    weekly: bool = True
    periods: tuple = ()
    hours: tuple = ()
    minute_marks: tuple = ()
    weekdays: tuple = ()
    clock_start: int = 0
    clock_end: int = 1439
    tracked_pattern: dict | None = None
    tracking_experiment: str = ""
    tracking_result_sha256: str = ""

    def boundaries(self, cutoff=DEVELOPMENT_END):
        try:
            zone = ZoneInfo(self.zone)
            days = [date.fromisoformat(item) for item in (self.first, self.validation, self.holdout, self.end)]
            marks = [microseconds(datetime.combine(day, time.min, zone).isoformat()) for day in days]
        except (TypeError, ValueError, KeyError) as error:
            raise ValueError("Enter four local dates and a valid IANA time zone.") from error
        if not marks[0] < marks[1] < marks[2] < marks[3] <= min(microseconds(cutoff), microseconds(DEVELOPMENT_END)):
            raise ValueError("Use increasing discovery, validation, holdout and end dates within the exclusive development cutoff.")
        return marks

    def validate(self):
        self.boundaries()
        if any(not isinstance(value, (tuple, list)) for value in
               (self.widths, self.thresholds, self.periods, self.hours, self.minute_marks, self.weekdays)):
            raise ValueError("Use lists for interval, threshold and clock selections.")
        if any(type(value) is not int for value in self.widths) or not self.widths or len(set(self.widths)) != len(self.widths) or set(self.widths) - set(INTERVALS):
            raise ValueError("Choose distinct interval widths from 1, 5, 10, 15, 30 or 60 minutes.")
        validate_thresholds(self.thresholds)
        if any(type(value) is not int or not 0 <= value < 1440 for value in (self.clock_start, self.clock_end)):
            raise ValueError("Use valid candidate clock boundaries.")
        if type(self.minimum) is not int or not 4 <= self.minimum <= 50_000:
            raise ValueError("Use a minimum sample size of 4 to 50,000 observations.")
        if (not isinstance(self.alpha, (int, float)) or not isfinite(self.alpha) or not .005 <= self.alpha <= .1
                or self.endpoint not in ("tail_rate", "median_log") or type(self.weekly) is not bool):
            raise ValueError("Choose a comparison endpoint and alpha between 0.005 and 0.1.")
        if len(self.periods) > 24 or len({item[0] for item in self.periods}) != len(self.periods):
            raise ValueError("Use at most 24 uniquely named custom periods.")
        for name, start, end in self.periods:
            if not isinstance(name, str) or not name or not all(type(mark) is int and 0 <= mark < 1440 for mark in (start, end)):
                raise ValueError("Enter named periods with valid local start and end minutes.")
            width = (end - start) % 1440 + 1
            if width > 720:
                raise ValueError("Use custom periods of up to 12 hours so each has a disjoint clock reference.")
        if self.tracked_pattern is not None:
            pattern = self.tracked_pattern
            keys = {"start_minute", "width", "weekday", "label", "threshold", "endpoint", "zone"}
            if (not isinstance(pattern, dict) or set(pattern) != keys or pattern["zone"] != self.zone
                    or pattern["endpoint"] != self.endpoint or pattern["threshold"] not in self.thresholds
                    or any(type(pattern[key]) is not int for key in ("start_minute", "width", "weekday"))
                    or not 0 <= pattern["start_minute"] < 1440 or not 1 <= pattern["width"] <= 720
                    or not -1 <= pattern["weekday"] <= 6 or not isinstance(pattern["label"], str)):
                raise ValueError("The archived pattern definition is incompatible with the tracking settings.")
            if not self.tracking_experiment or not self.tracking_result_sha256:
                raise ValueError("Tracking requires an intact earlier temporal archive.")
        elif self.tracking_experiment or self.tracking_result_sha256:
            raise ValueError("Choose one archived pattern to track.")
        for values, end in ((self.hours, 24), (self.minute_marks, 60), (self.weekdays, 7)):
            if any(type(item) is not int or not 0 <= item < end for item in values):
                raise ValueError("Hour, minute and weekday selections are outside their clock ranges.")


def split_rows(rows, marks, cancel):
    output, purge = [], []
    for start, stop in zip(marks[:-1], marks[1:], strict=True):
        candidates = []
        removed = 0
        for index, row in enumerate(rows):
            if index % 512 == 0:
                check_cancelled(cancel)
            if start <= row.start < stop:
                if row.start <= row.crash <= row.available < stop:
                    candidates.append(row)
                else:
                    removed += 1
        output.append(tuple(candidates))
        purge.append(removed)
    return output, purge


def daily_index(rows, config, cancel):
    zone = ZoneInfo(config.zone)
    dates = defaultdict(lambda: defaultdict(list))
    for index, row in enumerate(rows):
        if index % 256 == 0:
            check_cancelled(cancel)
        local = local_time(row.start, zone)
        # Calendar filters select candidate time slots. Keep the reference window available within the same dates.
        if not config.weekdays or local.weekday() in config.weekdays:
            dates[local.date()][minute_of(local)].append(row)
    return dates


def definitions(index, config):
    windows = set()
    for day, buckets in index.items():
        for minute in buckets:
            for width in config.widths:
                start = minute // width * width
                if (not clock_contains(start, config.clock_start, config.clock_end)
                        or (config.hours and start // 60 not in config.hours)
                        or (config.minute_marks and start % 60 not in config.minute_marks)):
                    continue
                windows.add((start, width, -1, ""))
                if config.weekly:
                    windows.add((start, width, day.weekday(), ""))
    windows.update((start, (end - start) % 1440 + 1, -1, name) for name, start, end in config.periods
                   if clock_contains(start, config.clock_start, config.clock_end)
                   and (not config.hours or start // 60 in config.hours)
                   and (not config.minute_marks or start % 60 in config.minute_marks))
    thresholds = config.thresholds if config.endpoint == "tail_rate" else config.thresholds[:1]
    return ((*window, threshold) for window in sorted(windows) for threshold in thresholds)


def window_days(index, spec):
    first, width, weekday, _, _ = spec
    out = {}
    for day, clock_bins in index.items():
        if weekday not in (-1, day.weekday()):
            continue
        groups = [tuple(row for minute in range(start, start + width) for row in clock_bins.get(minute % 1440, ()))
                  for start in (first, first + width)]
        out[day] = tuple(tuple(sorted(group, key=lambda row: row.start)) for group in groups)
    return out


def effect(left, right, endpoint, threshold):
    if not left or not right:
        return None
    if endpoint == "tail_rate":
        return sum(row.multiplier > threshold for row in left) / len(left) - sum(row.multiplier > threshold for row in right) / len(right)
    return median(log(row.multiplier) for row in left) - median(log(row.multiplier) for row in right)


def direction(value):
    return (value > 0) - (value < 0) if value is not None else 0


def describe(days, spec, config, cancel, *, draws=None, pulse=None):
    left, right = (tuple(row for pair in days.values() for row in pair[i]) for i in (0, 1))
    threshold = spec[-1]
    estimate = effect(left, right, config.endpoint, threshold)
    paired_dates = [day for day, (a, b) in days.items() if a and b]
    daily = {day.isoformat(): effect(*days[day], config.endpoint, threshold) for day in paired_dates}
    sign = direction(estimate)
    outcome = {"n": len(left), "baseline_n": len(right), "dates": sum(bool(a) for a, _ in days.values()),
               "matched_dates": len(paired_dates), "effect": estimate, "date_effects": daily,
               "first_observed_date": next((day.isoformat() for day, (a, _) in sorted(days.items()) if a), None),
               "directional_agreement": (sum(direction(value) == sign for value in daily.values()) / len(daily)) if daily else None,
               "target": statistics([row.multiplier for row in left], config.minimum, thresholds=config.thresholds),
               "baseline": statistics([row.multiplier for row in right], config.minimum, thresholds=config.thresholds)}
    if draws is None:
        return outcome
    outcome["inference"] = {"status": "unavailable", "reason": "Insufficient compatible within-date capture blocks."}
    if min(len(left), len(right)) < config.minimum or len(paired_dates) < 2:
        outcome["inference"]["reason"] = "The sample or matched date count is below the validation minimum."
        return outcome
    pairs = []
    for day in paired_dates:
        check_cancelled(cancel)
        a, b = days[day]
        pairs.extend(matched_blocks(collection(a)[0], collection(b)[0], BLOCK))
    if len(pairs) > 64:
        points = np.linspace(0, len(pairs) - 1, 64, dtype=int)
        pairs = [pairs[i] for i in points]
    coverage = [len(pairs) * BLOCK / len(rows) for rows in (left, right)]
    outcome["inference"].update(block_pairs=len(pairs), matched_fraction=coverage)
    if len(pairs) >= MIN_PAIRS and min(coverage) >= MIN_COVERAGE:
        # The shared routine reports right minus left. Put the candidate on the right.
        baseline, target = (np.asarray([[row.multiplier for row in pair[i]] for pair in pairs]) for i in (1, 0))
        trials = 0

        def step():
            nonlocal trials
            trials += 1
            check_cancelled(cancel)
            if pulse and trials % 256 == 0:
                pulse()

        test = permutation(baseline, target, threshold, draws, SEED, step)[config.endpoint]
        outcome["inference"].update(status="conditional", reason="Within-date matched-block reference.",
                                    draws=draws, p_resolution=1 / (draws + 1),
                                    effect=test["estimate"], p=test["p"], block_ci95=test["bootstrap_percentile_95"])
    return outcome


def discover(index, config, check):
    ranked = []
    considered = 0
    for spec in definitions(index, config):
        check()
        considered += 1
        days = window_days(index, spec)
        count, base = (sum(len(pair[i]) for pair in days.values()) for i in (0, 1))
        if min(count, base) < config.minimum:
            continue
        daily = [effect(a, b, config.endpoint, spec[-1]) for a, b in days.values() if a and b]
        if len(daily) < 2:
            continue
        estimate = median(daily)
        agreement = sum(direction(value) == direction(estimate) for value in daily) / len(daily)
        score = abs(estimate) * sqrt(len(daily)) * agreement
        ranked.append((score, min(count, base), spec))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [spec for _, _, spec in ranked[:MAX_CANDIDATES]], considered, len(ranked)


def maturity(row, alpha):
    discovery, validation, holdout = (row[name] for name in STAGES)
    train_sign = direction(discovery["effect"])
    def supported(stage):
        ref = stage["inference"]
        return (ref["status"] == "conditional" and ref["holm_p"] < alpha
                and train_sign != 0 and direction(ref["effect"]) == train_sign
                and direction(stage["effect"]) == train_sign)

    if supported(validation) and supported(holdout):
        return "Temporarily supported"
    if any(stage["inference"]["status"] != "conditional" for stage in (validation, holdout)):
        return "Insufficient data"
    if supported(validation):
        return "Weakened" if direction(holdout["effect"]) == train_sign else "No longer supported"
    return "Under validation"



def observed_sequences(rows, cancel):
    streams, quality = collection(rows)
    segments = []
    for runs in streams.values():
        for run in runs:
            check_cancelled(cancel)
            current = [run[0]]
            for row in run[1:]:
                if current[-1].available >= row.start:
                    segments.append(current)
                    current = []
                current.append(row)
            segments.append(current)
    return segments, quality


def adjacent(segments, *, disjoint=False):
    step = 2 if disjoint else 1
    return [(left, right) for run in segments for left, right in zip(run[::step], run[1::step])]


def sequence_cells(pairs, threshold):
    counts = [[0, 0], [0, 0]]
    values = [[], []]
    for previous, current in pairs:
        before, after = int(previous.multiplier > threshold), int(current.multiplier > threshold)
        counts[before][after] += 1
        values[before].append(current.multiplier)
    return counts, values


def sequence_research(partitions, config, cancel):
    segmented = [observed_sequences(rows, cancel) for rows in partitions]
    segments = [run for stage, _ in segmented for run in stage]
    training, validation, holdout = [adjacent(stage, disjoint=True) for stage, _ in segmented]
    pairs = adjacent(segments)
    longest = max(segments, key=len, default=[])
    findings = {
        "pairs": len(pairs), "longest_verified_run": len(longest),
        "partitions": {name: quality for name, (_, quality) in zip(STAGES, segmented, strict=True)},
        "definitions": {"low": "at or below the threshold", "high": "strictly above the threshold"},
        "scope": ("Descriptive transition rows overlap. Validation and holdout use disjoint pairs. "
                  "Reported losses score archived historical frequencies frozen on discovery pairs."),
        "transitions": [],
    }
    if not pairs:
        findings["unavailable"] = NO_SEQUENCES
        return findings
    findings["gap_seconds"] = statistics([(b.start - a.crash) / 1_000_000 for a, b in pairs], 1, uncertainty=False)["quantiles"]
    features = np.asarray([[np.log(a.multiplier), np.log(b.multiplier), (b.start - a.crash) / 1_000_000] for a, b in pairs])
    def correlation(first, second):
        return float(np.corrcoef(first, second)[0, 1]) if len(first) >= 4 and np.ptp(first) and np.ptp(second) else None
    findings["previous_vs_current_log_correlation"] = correlation(features[:, 0], features[:, 1])
    findings["gap_vs_current_log_correlation"] = correlation(features[:, 2], features[:, 1])
    recent = [(median(log(prior.multiplier) for prior in run[max(0, i - 8):i]), log(current.multiplier))
              for run in segments for i, current in enumerate(run) if i >= 3]
    if recent:
        x, y = np.asarray(recent).T
        findings["recent_log_median_correlation"] = {"n": len(recent), "correlation": correlation(x, y),
                                                    "history_range": [3, 8]}
    triplets = [(a, b, c) for run in segments for a, b, c in zip(run, run[1:], run[2:])]
    if len(longest) >= 24 and len({row.multiplier for row in longest}) > 1:
        series = np.asarray([np.log(row.multiplier) for row in longest])
        findings["acf"] = autocorrelations(series, 12)
        findings["pacf"] = levinson_durbin(findings["acf"])
    trace = longest[:240]
    findings["trace"] = [[utc_text(row.start), row.multiplier] for row in trace]
    for threshold in config.thresholds:
        check_cancelled(cancel)
        cells, conditioned = sequence_cells(pairs, threshold)
        training_counts, _ = sequence_cells(training, threshold)
        total_high = sum(row[1] for row in training_counts)
        baseline = (total_high + 1) / (len(training) + 2)
        probabilities = [(row[1] + 1) / (sum(row) + 2) for row in training_counts]
        scores = {}
        for stage, sample in (("validation", validation), ("holdout", holdout)):
            scores[stage] = {"n": len(sample), "brier": None, "baseline_brier": None}
            if len(sample) >= config.minimum and min(map(sum, training_counts)) >= config.minimum:
                y = [b.multiplier > threshold for _, b in sample]
                estimates = [probabilities[a.multiplier > threshold] for a, _ in sample]
                scores[stage].update(brier=fmean((p - hit) ** 2 for p, hit in zip(estimates, y, strict=True)),
                                     baseline_brier=fmean((baseline - hit) ** 2 for hit in y))
        run_lengths = [Counter(), Counter()]
        for run in segments:
            state, count = run[0].multiplier > threshold, 0
            for row in run:
                high = row.multiplier > threshold
                if high != state:
                    run_lengths[state][count] += 1
                    state, count = high, 0
                count += 1
            run_lengths[state][count] += 1
        histories = defaultdict(list)
        for earlier, previous, current in triplets:
            key = ("H" if earlier.multiplier > threshold else "L") + ("H" if previous.multiplier > threshold else "L")
            histories[key].append(current.multiplier)
        findings["transitions"].append({"threshold": threshold, "counts": cells,
                                        "conditional_on_two": [
                                            {"prior": key, "n": len(sample), "above": sum(value > threshold for value in sample),
                                             "median": median(sample)}
                                            for key, sample in sorted(histories.items())],
                                        "conditional_outcomes": [statistics(group, config.minimum, uncertainty=False,
                                                                            thresholds=config.thresholds) for group in conditioned],
                                        "run_lengths": [{str(k): v for k, v in sorted(group.items())} for group in run_lengths],
                                        "training_pairs": len(training), "scores": scores})
    return findings


def regime_research(partitions, config, cancel):
    reference, _, later = partitions
    left, before = collection(reference)
    right, after = collection(later)
    a, b = (np.asarray([row.multiplier for row in group]) for group in (reference, later))
    return {"reference": statistics(a.tolist(), config.minimum, thresholds=config.thresholds),
            "comparison": statistics(b.tolist(), config.minimum, thresholds=config.thresholds),
            "ks_distance": ks_distance(a, b) if len(a) and len(b) else None,
            "reference_quality": before, "comparison_quality": after,
            "exploratory_detectors": change_evidence(left, right, lambda: check_cancelled(cancel)),
            "scope": "Collection gaps and session differences may account for observed changes. Detector alarms are exploratory."}


def evaluate(manifest, rows, configuration, *, callback=None, cancel=None):
    config = Study(**configuration)
    config.validate()
    marks = config.boundaries(manifest["research_cutoff"])

    def checkpoint(fraction):
        check_cancelled(cancel)
        if callback is not None:
            callback(fraction)

    checkpoint(.02)
    partitions, purged = split_rows(rows, marks, cancel)
    ids = {name: {"start": utc_text(start), "end_exclusive": utc_text(stop), "n": len(sample),
                  "purged": n, "sha256": fingerprint(sample)}
           for name, start, stop, sample, n in zip(STAGES, marks[:-1], marks[1:], partitions, purged, strict=True)}
    indexes = [daily_index(sample, config, cancel) for sample in partitions]
    count = 0
    def search_check():
        nonlocal count
        count += 1
        if count % 128 == 0:
            checkpoint(.05 + .35 * min(count / 55_000, 1))
        else:
            check_cancelled(cancel)

    if config.tracked_pattern is None:
        selected, scanned, eligible = discover(indexes[0], config, search_check)
    else:
        selected = [tuple(config.tracked_pattern[key] for key in ("start_minute", "width", "weekday", "label", "threshold"))]
        scanned, eligible = 1, int(bool(indexes[0]))
    checkpoint(.42)
    patterns = []
    draws = max(DRAWS, ceil(2.5 * len(selected) / config.alpha))
    for index, spec in enumerate(selected):
        start, width, weekday, label, threshold = spec
        definition = {"start_minute": start, "width": width, "weekday": weekday, "label": label,
                      "threshold": threshold, "endpoint": config.endpoint, "zone": config.zone}
        row = {"id": state_digest(definition)[:20], "definition": definition, "discovery_status": "Newly discovered",
               "window": label or f"{clock(start)} + {width} min"}
        for i, name in enumerate(STAGES):
            row[name] = describe(window_days(indexes[i], spec), spec, config, cancel,
                                 draws=draws if i else None, pulse=lambda: checkpoint(.44 + .32 * index / max(len(selected), 1)))
        patterns.append(row)
        checkpoint(.44 + .32 * (index + 1) / max(len(selected), 1))
    # Include ineligible cells with p=1 so unavailable tests cannot make the advertised family smaller.
    raw = {(i, stage): row[stage]["inference"].get("p", 1.) for i, row in enumerate(patterns) for stage in STAGES[1:]}
    for (i, stage), value in adjusted_pvalues(raw).items():
        if "p" in patterns[i][stage]["inference"]:
            patterns[i][stage]["inference"]["holm_p"] = value
    for row in patterns:
        row["status"] = maturity(row, config.alpha)
    order = sorted(patterns, key=lambda row: (
        row["status"] != "Temporarily supported",
        max(row[stage]["inference"].get("holm_p", 1.) for stage in STAGES[1:]),
        -(row["holdout"]["directional_agreement"] or 0),
        -min(row["validation"]["n"], row["holdout"]["n"]),
        -row["discovery"]["n"], row["id"]))
    checkpoint(.79)
    sequences = sequence_research(partitions, config, cancel)
    checkpoint(.90)
    regimes = regime_research(partitions, config, cancel)
    checkpoint(1.)
    return {"method": METHOD, "version": VERSION, "assumptions": ASSUMPTIONS,
            "sample_size": sum(len(part) for part in partitions),
            "findings": {"partitions": ids, "grid_count": scanned, "eligible_discovery_count": eligible,
                         "locked_candidates_sha256": state_digest([row["definition"] for row in patterns]),
                         "patterns": patterns, "evidence_order": [row["id"] for row in order],
                         "sequences": sequences, "regimes": regimes,
                         "locked_family_size": len(raw), "conditional_resampling_draws": draws,
                         "tracking_source": ({"experiment": config.tracking_experiment,
                                              "result_sha256": config.tracking_result_sha256}
                                             if config.tracked_pattern is not None else None),
                         "calendar": calendar_summaries(indexes, config.thresholds[0], cancel),
                         "holdout_scope": "Internal chronological development holdout. Both prospective cohorts remain sealed.",
                         "conclusion": ("Conditional historical candidates warrant independent replication."
                                        if any(p["status"] == "Temporarily supported" for p in patterns)
                                        else "No supported temporal relationship was found under this design.")}}



def calendar_summaries(indexes, threshold, cancel):
    daily = []
    for stage, dates in zip(STAGES, indexes, strict=True):
        for day, minutes in sorted(dates.items()):
            check_cancelled(cancel)
            hours = defaultdict(lambda: [0, 0, 0])
            for minute, rows in minutes.items():
                cell = hours[minute // 60]
                cell[0] += len(rows)
                cell[1] += sum(row.multiplier > threshold for row in rows)
                cell[2] += 1
            daily.append({"date": day.isoformat(), "stage": stage, "n": sum(cell[0] for cell in hours.values()),
                          "hits": sum(cell[1] for cell in hours.values()),
                          "hours": [{"hour": hour, "n": n, "hits": hits, "occupied_minutes": occupied}
                                    for hour, (n, hits, occupied) in sorted(hours.items())]})
    return {"threshold": threshold, "days": daily}


def review_summary(findings):
    """Bounded allowlist for completed plan review and private verified-study metadata."""
    patterns = findings["patterns"]
    return {"partition_counts": {name: findings["partitions"][name]["n"] for name in STAGES},
            "permitted_holdout": "Chronological development holdout",
            "grid_count": findings["grid_count"], "pattern_status_counts": dict(Counter(row["status"] for row in patterns)),
            "archived_pattern_examples": [
                {"window_start_minute": row["definition"]["start_minute"], "width_minutes": row["definition"]["width"],
                 "weekday": row["definition"]["weekday"], "threshold": row["definition"]["threshold"],
                 "endpoint": row["definition"]["endpoint"],
                 "evidence": {stage: {"n": row[stage]["n"], "observed_effect": row[stage]["effect"],
                                      "holm_p": row[stage].get("inference", {}).get("holm_p")} for stage in STAGES},
                 "status": row["status"]} for row in patterns[:4]],
            "verified_adjacent_pair_count": findings["sequences"]["pairs"],
            "regime_descriptive_ks": findings["regimes"]["ks_distance"],
            "detector_availability": findings["regimes"]["exploratory_detectors"]["status"],
            "conclusion": findings["conclusion"]}


"""Scalar references for a saved temporal batch."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from math import log
from statistics import median
from zoneinfo import ZoneInfo

from .model_provenance import state_digest
from .numerical_references import check
from .research_control import check_cancelled
from .research_data import fingerprint, microseconds
from .temporal_research import METHOD, STAGES


def references(result, observations, configuration, cancel):
    evidence = result["findings"]
    checks = []

    def match(label, actual, expected):
        checks.append(check(METHOD, label, actual, expected, absolute=2e-12))

    def score_stats(label, saved, sample):
        match(label + " count", saved["valid"], len(sample))
        if sample:
            match(label + " median", saved["median"], median(sample))
            rates = {key: value["count"] for key, value in saved["rates"].items()}
            expected = {f">{limit:.12g}×": sum(value > limit for value in sample)
                        for limit in configuration["thresholds"]}
            expected["<1.2×"] = sum(value < 1.2 for value in sample)
            match(label + " thresholds", int(rates == expected), 1)
        else:
            match(label + " empty rates", len(saved["rates"]), 0)

    zone = ZoneInfo(configuration["zone"])
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    reported = evidence["partitions"]
    partition = {}
    bounds = [microseconds(datetime.combine(date.fromisoformat(configuration[key]), time.min, zone).isoformat())
              for key in ("first", "validation", "holdout", "end")]
    for index, name in enumerate(STAGES):
        meta = reported[name]
        lower, upper = bounds[index:index+2]
        stored = [microseconds(meta[key]) for key in ("start", "end_exclusive")]
        match(name + " calendar bounds", int(stored == [lower, upper]), 1)
        partition[name] = [row for row in observations if lower <= row.start <= row.crash <= row.available < upper]
        match(name + " count", meta["n"], len(partition[name]))
        match(name + " ordered fingerprint", int(meta["sha256"] == fingerprint(partition[name])), 1)
    chronological = all(reported[left]["end_exclusive"] == reported[right]["start"] for left, right in zip(STAGES, STAGES[1:]))
    match("chronological partitions", int(chronological), 1)
    match("sample size", result["sample_size"], sum(len(rows) for rows in partition.values()))

    coordinates = {}
    clock = evidence["calendar"]
    expected_clock = {}
    for name, rows in partition.items():
        coordinates[name] = []
        for index, row in enumerate(rows):
            if index % 256 == 0:
                check_cancelled(cancel)
            local = (epoch + timedelta(microseconds=row.start)).astimezone(zone)
            if not configuration["weekdays"] or local.weekday() in configuration["weekdays"]:
                coordinates[name].append((local.weekday(), local.hour * 60 + local.minute, row.multiplier))
                indexed_hour = name, local.date().isoformat(), local.hour
                count, hits, occupied = expected_clock.get(indexed_hour, (0, 0, set()))
                occupied.add(local.minute)
                expected_clock[indexed_hour] = count + 1, hits + (row.multiplier > configuration["thresholds"][0]), occupied
    actual_clock = {(day["stage"], day["date"], hour["hour"]):
                    (hour["n"], hour["hits"], hour["occupied_minutes"])
                    for day in clock["days"] for hour in day["hours"]}
    match("calendar threshold", clock["threshold"], configuration["thresholds"][0])
    match("calendar hourly counts and coverage", int(actual_clock == {
        key: (n, hits, len(minutes)) for key, (n, hits, minutes) in expected_clock.items()}), 1)
    match("calendar date totals", int(all((day["n"], day["hits"]) == (sum(h["n"] for h in day["hours"]),
                                                                      sum(h["hits"] for h in day["hours"]))
                                         for day in clock["days"])), 1)

    family = []
    patterns = evidence["patterns"]
    match("candidate lock identity", int(evidence["locked_candidates_sha256"] ==
                                        state_digest([row["definition"] for row in patterns])), 1)
    for index, pattern in enumerate(patterns):
        check_cancelled(cancel)
        spec = pattern["definition"]
        start, width, weekday = (spec[key] for key in ("start_minute", "width", "weekday"))
        for name in STAGES:
            left, right = [], []
            for day, minute, value in coordinates[name]:
                if weekday in (-1, day):
                    position = (minute - start) % 1440
                    if position < width:
                        left.append(value)
                    elif position < 2 * width:
                        right.append(value)
            saved = pattern[name]
            label = f"{index + 1} {name}"
            score_stats(label + " window", saved["target"], left)
            score_stats(label + " reference", saved["baseline"], right)
            if left and right:
                delta = (sum(v > spec["threshold"] for v in left) / len(left)
                         - sum(v > spec["threshold"] for v in right) / len(right)) if spec["endpoint"] == "tail_rate" else (
                         median(map(log, left)) - median(map(log, right)))
                match(label + " observed contrast", saved["effect"], delta)
            if name != "discovery":
                test = saved["inference"]
                family.append((test.get("p", 1.), index, name, test))
    maximum = 0.
    for rank, (p, index, name, test) in enumerate(sorted(family, key=lambda item: item[:3])):
        maximum = max(maximum, min(1., p * (len(family) - rank)))
        if "p" in test:
            match(f"{index + 1} {name} Holm correction", test["holm_p"], maximum)

    pairs, triples = [], []
    for rows in partition.values():
        prev, prior_pair = {}, {}
        for current in rows:
            previous = prev.get(current.session)
            if (previous and previous.available < current.start
                    and 0 <= current.start - previous.crash <= 120_000_000
                    and int(current.identifier.removeprefix("feed-")) == int(previous.identifier.removeprefix("feed-")) + 1):
                pairs.append((previous.multiplier, current.multiplier))
                if current.session in prior_pair:
                    triples.append((prior_pair[current.session], previous.multiplier, current.multiplier))
                prior_pair[current.session] = previous.multiplier
            else:
                prior_pair.pop(current.session, None)
            prev[current.session] = current
    sequence = evidence["sequences"]
    match("verified consecutive pairs", sequence["pairs"], len(pairs))
    match("sequence threshold count", len(sequence["transitions"]), len(configuration["thresholds"]) if pairs else 0)
    for item in sequence["transitions"]:
        threshold = item["threshold"]
        for i in range(2):
            for j in range(2):
                expected = sum((a > threshold) == bool(i) and (b > threshold) == bool(j) for a, b in pairs)
                match(f"{threshold:g}× transition {i} to {j}", item["counts"][i][j], expected)
        expected = defaultdict(list)
        for earlier, previous, current in triples:
            expected["".join("H" if score > threshold else "L" for score in (earlier, previous))].append(current)
        observed = {row["prior"]: (row["n"], row["above"], row["median"]) for row in item["conditional_on_two"]}
        match(f"{threshold:g}× causal two-round histories", int(observed == {
            key: (len(values), sum(value > threshold for value in values), median(values))
            for key, values in expected.items()}), 1)
    regime = evidence["regimes"]
    a, b = ([row.multiplier for row in partition[name]] for name in ("discovery", "holdout"))
    score_stats("regime reference", regime["reference"], a)
    score_stats("regime comparison", regime["comparison"], b)
    if a and b:
        counts = defaultdict(lambda: [0, 0])
        for i, values in enumerate((a, b)):
            for value in values:
                counts[value][i] += 1
        observed, distance = [0, 0], 0.
        for value in sorted(counts):
            observed = [observed[i] + counts[value][i] for i in range(2)]
            distance = max(distance, abs(observed[0] / len(a) - observed[1] / len(b)))
        match("regime empirical KS distance", regime["ks_distance"], distance)
    return checks


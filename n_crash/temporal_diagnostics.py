"""Descriptive time comparisons and retrospective regime diagnostics."""

from collections import defaultdict
from datetime import datetime, timedelta
from math import log, sqrt

import numpy as np

from .istanbul import ISTANBUL
from .research_data import utc_text


def period_metrics(rounds, indices, points, actual, baseline):
    samples = defaultdict(list)
    for index, estimate, outcome in zip(indices, points, actual):
        day = datetime.fromtimestamp(rounds[index].start // 1_000_000, ISTANBUL).date().isoformat()
        samples[day].append((abs(outcome - estimate), abs(outcome - baseline)))
    output = []
    for day, errors in samples.items():
        estimate, reference = np.mean(errors, axis=0)
        output.append({"date": day, "n": len(errors), "mae": float(estimate), "baseline_mae": float(reference),
                       "mae_gain": float(reference - estimate)})
    return output


def wilson(hits, n):
    if not n:
        return None
    p = hits / n
    z = 1.96
    a = 1 + z**2 / n
    center = (p + z**2 / (2 * n)) / a
    margin = z * sqrt((p * (1 - p) + z**2 / (4 * n)) / n) / a
    return [max(0., center - margin), min(1., center + margin)]


def describe(scores):
    n = len(scores)
    if not n:
        return dict(n=0, median=None, iqr=None, at_five=None, five_interval=None, at_ten=None)
    values = np.asarray(scores)
    high = int(np.count_nonzero(values >= 5))
    return dict(n=n, median=float(np.median(values)), iqr=np.quantile(values, [.25, .75]).tolist(),
                at_five=high / n, five_interval=wilson(high, n), at_ten=float(np.mean(values >= 10)))


def weekly_report(rounds):
    """Observed distributions and Wilson intervals using Istanbul civil weeks."""
    daily, weeks, weekdays, cells = (defaultdict(list) for _ in range(4))
    for row in rounds:
        date = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL).date()
        weekday = date.weekday()
        monday = date - timedelta(days=weekday)
        daily[date].append(row.multiplier)
        weeks[monday].append(row.multiplier)
        weekdays[weekday].append(row.multiplier)
        cells[monday, weekday].append(row.multiplier)
    dates = sorted(daily)
    first = dates[0] if dates else None
    last = dates[-1] if dates else None
    if first:
        days = (first + timedelta(days=offset) for offset in range((last-first).days+1))
        rows = [dict(date=day.isoformat(), **describe(daily[day])) for day in days]
    else:
        rows = []
    output = []
    prior = None
    for monday, scores in sorted(weeks.items()):
        year, week, _ = monday.isocalendar()
        values = describe(scores)
        consecutive = prior and monday - prior[0] == timedelta(days=7)
        output.append(dict(week=f"{year}-W{week:02}", from_istanbul=monday.isoformat(),
                           median_change=values["median"] - prior[1] if consecutive else None,
                           observed_days=sum(bool(cells[monday, i]) for i in range(7)),
                           weekdays=[describe(cells[monday, i]) for i in range(7)], **values))
        prior = monday, values["median"]
    return {"weeks": output, "days": rows, "weekdays": [describe(weekdays[i]) for i in range(7)],
            "days_without_observations": sum(row["n"] == 0 for row in rows),
            "interpretation": "Descriptive estimates and unadjusted intervals. No recurrence inference."}


def calendar_report(rounds, width, *, anchor_seconds=6 * 3600):
    by_date, by_hour = defaultdict(list), defaultdict(list)
    days = set()
    duplicates = set()
    seen = set()
    for row in rounds:
        local = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)
        day = local.date()
        days.add(day)
        second = local.hour * 3600 + local.minute * 60 + local.second
        offset = abs(second - anchor_seconds)
        if min(offset, 86400 - offset) <= width * 30:
            by_date[day].append(row.multiplier)
        by_hour[local.hour].append(row.multiplier)
        if row.identifier in seen:
            duplicates.add(row.identifier)
        seen.add(row.identifier)
    dates = [min(days) + timedelta(days=index) for index in range((max(days)-min(days)).days+1)] if days else []

    return {"anchor": f"{anchor_seconds//3600:02}:{anchor_seconds//60%60:02}:{anchor_seconds%60:02}",
            "window_minutes": width, "days": [dict(date=day.isoformat(), **describe(by_date[day])) for day in dates],
            "hours": [dict(hour=f"{hour:02}:00", **describe(by_hour[hour])) for hour in range(24)],
            "dates_without_capture": sum(day not in days for day in dates),
            "dates_without_window": sum(not by_date[day] for day in dates),
            "gaps_over_two_minutes": sum(right.start-left.crash > 120_000_000
                                         for left, right in zip(rounds, rounds[1:])),
            "duplicate_ids": len(duplicates),
            "invalid_timestamps": sum(not row.start <= row.crash <= row.available for row in rounds)}


def cusum(values, reference, deviation):
    plus = minus = 0.
    flags = []
    for index in range(1, len(values)):
        distance = (values[index] - reference) / deviation
        plus = max(0., plus + distance - .4)
        minus = max(0., minus - distance - .4)
        if max(plus, minus) > 12.:
            flags.append(index)
            plus = minus = 0.
    return flags


def bayesian_changes(values, prior, noise, check):
    # Gaussian observations, known training variance, normal prior on the level.
    # A run-length cap bounds memory. Short-run mass is an alarm, not a proof.
    budget = 240
    probabilities, means, counts = np.ones(1), np.array([prior]), np.zeros(1)
    hazard = 1 / 240
    alarms, maximum = [], 0.
    for index, value in enumerate(values):
        if index % 256 == 0:
            check()
        variance = noise * (1. + 1. / (counts + 1.))
        likelihood = np.exp(-.5 * (value - means)**2 / variance) / np.sqrt(variance)
        weighted = likelihood * probabilities
        probabilities = np.r_[weighted.sum() * hazard, weighted * (1 - hazard)]
        means = np.r_[prior, (means * (counts + 1) + value) / (counts + 2)]
        counts = np.r_[0., counts + 1.]
        probabilities = probabilities[:budget + 1]
        means, counts = means[:budget + 1], counts[:budget + 1]
        total = probabilities.sum()
        if total <= 0.:
            probabilities[:] = 0.
            probabilities[0] = 1.
        else:
            probabilities /= total
        short = float(probabilities[:12].sum())
        maximum = max(maximum, short) if index > 60 else maximum
        if index > 60 and short >= .55 and (not alarms or index - alarms[-1] > 60):
            alarms.append(index)
    return alarms, maximum


def structural_breaks(values, variance):
    from ruptures import Pelt

    return Pelt(model="l2", min_size=96, jump=8).fit(values).predict(
        pen=max(10 * variance * log(len(values)), 1e-8))[:-1]


def regime_report(rounds, calibration_end, check):
    values = np.log(np.array([row.multiplier for row in rounds]))
    training = values[:max(36, min(calibration_end, len(values) // 3))]
    prior = float(training.mean())
    noise = max(float(training.var()), 1e-8)
    origin = len(training)
    recent, maximum = bayesian_changes(values[origin:], prior, noise, check)
    results = {"CUSUM": {"indices": [origin + at for at in cusum(values[origin:], prior, sqrt(noise))]},
               "Bayesian online": {"indices": [origin + at for at in recent], "maximum_short_run_mass": maximum}}
    try:
        offset = max(0, len(values)-6000)
        points = structural_breaks(values[offset:], noise)
        results["PELT"] = {"indices": [offset + point for point in points],
                           "analyzed_from_index": offset, "descriptive_segmentation": True}
    except ImportError:
        results["PELT"] = {"unavailable": "Install ruptures for the optional PELT diagnostic."}
    try:
        from river.drift import ADWIN

        detector = ADWIN(delta=.002, clock=16)
        markers = []
        for index, value in enumerate(values):
            if index % 256 == 0:
                check()
            detector.update(min(1., value / 8))
            if detector.drift_detected:
                markers.append(index)
        results["ADWIN"] = {"indices": markers, "input": "log multiplier / 8, capped at 1"}
    except ImportError:
        results["ADWIN"] = {"unavailable": "Install river for the optional ADWIN diagnostic."}
    for result in results.values():
        indices = result.get("indices", [])
        result["alerts"] = [utc_text(rounds[i].start) for i in indices]
        if "indices" in result:
            edges = [result.get("analyzed_from_index", 0), *indices, len(rounds)]
            result["segments"] = [{"rounds": right-left,
                                   "elapsed_hours": (rounds[right-1].crash-rounds[left].start) / 3.6e9}
                                  for left, right in zip(edges, edges[1:]) if right > left]
    rolling = []
    for stop in range(128, len(rounds) + 1, max(64, len(rounds) // 200)):
        previous = np.exp(values[stop-128:stop])
        rolling.append({"through": utc_text(rounds[stop-1].start), "n": len(previous),
                        "median": float(np.median(previous)), "at_five": float(np.mean(previous >= 5)),
                        "variance_log": float(np.var(values[stop-128:stop]))})
    return {"training_prefix": len(training), "detectors": results, "rolling": rolling}

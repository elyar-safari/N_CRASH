"""Independent receipt-order reconstruction for formula and adaptive model inputs."""

from collections import defaultdict, deque
from datetime import datetime
from math import cos, exp, fsum, log, pi, sin, sqrt
from statistics import median

import numpy as np

from .adaptive_time import TIME_COLUMNS, TIME_DEFINITIONS
from .diagnostics import InvalidProvenance
from .feature_reference import reference_fingerprint, standard_row
from .formula_library import COLUMNS, WINDOW
from .istanbul import ISTANBUL
from .research_data import FEATURES


def library_row(target, past, released, threshold):
    sine, cosine = (target[COLUMNS.index(key)] for key in ("hour_sin", "hour_cos"))
    target[-2:] = (2 * sine * cosine, cosine * cosine - sine * sine)
    if not released:
        return
    values = [item.multiplier for item in released]
    logs = [log(value) for value in values]
    past[-len(logs):] = logs
    recent = values[-8:]
    count = len(recent)
    average = fsum(recent) / count
    variance = fsum((value - average)**2 for value in recent) / count
    weighted = fsum(i * value for i, value in enumerate(recent, 1)) / (count * (count + 1) / 2)
    weights = [.7**i for i in reversed(range(count))]
    decay = fsum(weight * value for weight, value in zip(weights, recent)) / fsum(weights)
    target[len(FEATURES):-2] = (
        average, exp(fsum(logs[-8:]) / count), count / fsum(1 / value for value in recent),
        weighted, decay, median(recent), variance, sqrt(variance),
        (fsum(logs[-4:]) - fsum(logs[-8:-4])) / 8 if len(logs) >= 8 else np.nan,
        (fsum(logs[-2:]) - fsum(logs[-4:-2])) / (2 * sqrt(2)) if len(logs) >= 4 else np.nan,
        fsum(logs) / len(logs), median(logs), sum(value >= threshold for value in values) / len(values),
    )


def verify_inputs(rounds, matrix, history, times, threshold, check, *, calendar=None):
    columns = TIME_COLUMNS if calendar else COLUMNS
    if matrix.shape != (len(rounds), len(columns)) or history.shape != (len(rounds), WINDOW) or len(times) != len(rounds):
        raise InvalidProvenance("The replay inputs do not match their registered shape.")
    if (len({row.identifier for row in rounds}) != len(rounds)
            or any(not row.start <= row.crash <= row.available for row in rounds)
            or any(left.crash >= right.start for left, right in zip(rounds, rounds[1:]))):
        raise InvalidProvenance("Replay rounds overlap, are duplicated or have invalid receipt order.")
    by_receipt = iter(sorted(rounds, key=lambda row: row.available))
    upcoming = next(by_receipt, None)
    recent = deque(maxlen=32)
    sessions = defaultdict(lambda: deque(maxlen=WINDOW))
    last_release = None
    buckets = defaultdict(list)
    if calendar:
        width, days = calendar

        def position(row):
            local = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)
            second = local.hour * 3600 + local.minute * 60 + local.second
            return local, second, ((second + width * 30) % 86400) // (width * 60)

    for index, row in enumerate(rounds):
        if index % 256 == 0:
            check()
        while upcoming is not None and upcoming.available < row.start:
            recent.append(upcoming)
            sessions[upcoming.session].append(upcoming)
            last_release = upcoming.available
            if calendar:
                local, _, bucket = position(upcoming)
                buckets[local.date().toordinal(), bucket].append(log(upcoming.multiplier))
            upcoming = next(by_receipt, None)

        expected = np.full(len(columns), np.nan)
        active = [item for item in recent if item.session == row.session and row.start - item.available <= 60_000_000]
        expected[:len(FEATURES)] = standard_row(row.start, active, threshold)
        past = np.full(WINDOW, np.nan)
        released = sessions[row.session]
        library_row(expected[:len(COLUMNS)], past, released, threshold)
        observed = released[-1].available if released else None
        if calendar:
            local, second, bucket = position(row)
            day = local.date().toordinal()
            week_angle = 2 * pi * (local.weekday() + second / 86400) / 7
            previous = rounds[index-1] if index else None
            elapsed = ((row.start - previous.start) / 1e6 if previous and previous.available < row.start else np.nan)
            groups = [[value for back in range(start, start+days)
                       for value in buckets.get((day-back, bucket), ())] for start in (1, days+1)]
            counts = [len(values) for values in groups]
            means = [sum(values) / len(values) if values else np.nan for values in groups]
            logs = past[np.isfinite(past)]
            delta = logs[-8:].mean() - logs.mean() if len(logs) >= 8 else np.nan
            expected[-len(TIME_DEFINITIONS):] = (
                local.year, local.month, local.day, local.weekday(), local.hour, local.minute, local.second,
                second, local.isocalendar().week, row.start / 1e6, elapsed, sin(week_angle), cos(week_angle),
                *means, *counts, means[0]-means[1], delta,
            )
            observed = last_release
        if times[index] != observed or not np.allclose(past, history[index], rtol=1e-12, atol=1e-12, equal_nan=True):
            raise InvalidProvenance(f"Historical receipt or model history differs at replay row {index + 1}.")
        if not np.allclose(matrix[index], expected, rtol=1e-12, atol=1e-12, equal_nan=True):
            raise InvalidProvenance(f"Historical feature values differ at replay row {index + 1}.")
    return {"version": "formula-receipt-reconstruction-2", "rounds": len(rounds),
            "dataset_sha256": reference_fingerprint(rounds), "columns": list(columns), "verified": True}


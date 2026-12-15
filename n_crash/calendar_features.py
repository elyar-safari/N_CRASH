"""Causal Istanbul and prior-round features for new development studies."""

from collections import defaultdict, deque
from datetime import datetime
from heapq import heappop, heappush
from math import cos, log, sin, tau
from statistics import fmean, median

from .istanbul import ISTANBUL


VERSION = "istanbul-calendar-features-1"
MAX_HISTORY = 64
CLOCK_BUCKETS = ("hour", "minute", "weekday")
GROUPS = {
    "calendar": ("hour", "minute", "second", "weekday", "day_of_month", "day_of_year", "iso_week", "month", "quarter",
                 "weekend", "hour_sin", "hour_cos", "minute_sin", "minute_cos", "weekday_sin", "weekday_cos",
                 "month_sin", "month_cos"),
    "multipliers": ("prior_log_multiplier", "prior_log_mean_8",
                    *(f"prior_same_{bucket}_{stat}" for bucket in CLOCK_BUCKETS for stat in ("count", "median"))),
    "round": ("numeric_round_id", "previous_completed_duration_seconds", "previous_completed_start_offset_seconds"),
}


def local_start(row):
    return datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)


def calendar_values(local):
    clock_hour = (local.hour * 3600 + local.minute * 60 + local.second) / 86_400
    clock_minute = (local.minute * 60 + local.second) / 3_600
    weekday, month = local.weekday(), local.month
    encoding = [value for fraction in (clock_hour, clock_minute, weekday / 7, (month - 1) / 12)
                for value in (sin(tau * fraction), cos(tau * fraction))]
    return (local.hour, local.minute, local.second, weekday, local.day, local.timetuple().tm_yday,
            local.isocalendar().week, month, (month - 1) // 3 + 1, int(weekday >= 5), *encoding)


def buckets(local):
    return local.hour, (local.hour, local.minute), local.weekday()


def historical_matrix(rounds, check):
    """Release completed values strictly before the current start, with explicit missing values."""
    import numpy as np

    local = [local_start(row) for row in rounds]
    bucket_history = [defaultdict(lambda: deque(maxlen=MAX_HISTORY)) for _ in CLOCK_BUCKETS]
    recent = deque(maxlen=8)
    pending = []
    positions = {group: [] for group in GROUPS}
    latest_receipt = None
    times = []
    for index, (row, at) in enumerate(zip(rounds, local, strict=True)):
        if index % 256 == 0:
            check()
        if index:
            previous = rounds[index - 1]
            if previous.start >= row.start:
                raise ValueError("Calendar development rounds require strictly increasing starts.")
            heappush(pending, (previous.available, index - 1))
        while pending and pending[0][0] < row.start:
            latest_receipt, prior = heappop(pending)
            history_row = rounds[prior]
            recent.append(history_row)
            for store, key in zip(bucket_history, buckets(local[prior]), strict=True):
                store[key].append(history_row.multiplier)
        summaries = []
        for store, key in zip(bucket_history, buckets(at), strict=True):
            values = store.get(key, ())
            summaries.extend((len(values), median(values) if values else np.nan))
        last = recent[-1] if recent else None
        feed = row.identifier.removeprefix("feed-")
        positions["calendar"].append(calendar_values(at))
        positions["multipliers"].append((log(last.multiplier) if last else np.nan,
                                         fmean(log(item.multiplier) for item in recent) if last else np.nan, *summaries))
        positions["round"].append((int(feed) if row.identifier.startswith("feed-") and feed.isascii() and feed.isdigit() else np.nan,
                                   (last.crash - last.start) / 1e6 if last else np.nan,
                                   (row.start - last.start) / 1e6 if last else np.nan))
        times.append(latest_receipt)
    return {name: np.asarray(values, dtype=np.float64).reshape(-1, len(GROUPS[name])) for name, values in positions.items()}, times

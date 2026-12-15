"""Independently replay every registered feature at its prediction cutoff."""

from bisect import bisect_left
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np

ISTANBUL = ZoneInfo("Europe/Istanbul")


def mismatches(rounds, matrix, receipts, threshold):
    if matrix.shape != (len(rounds), 15) or len(receipts) != len(rounds):
        raise ValueError("Unexpected feature or receipt shape.")
    if any(item.available < item.start for item in rounds) or any(
        left.start >= right.start for left, right in zip(rounds, rounds[1:])
    ):
        raise ValueError("The reference replay requires valid, strictly ordered starts.")
    by_receipt = sorted((row.available, index) for index, row in enumerate(rounds))
    ordered_times = [available for available, _ in by_receipt]
    for index, row in enumerate(rounds):
        stop = bisect_left(ordered_times, row.start)
        recent = [
            rounds[prior] for available, prior in by_receipt[max(0, stop - 32):stop]
            if rounds[prior].session == row.session and row.start - available <= 60_000_000
        ]
        local = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)
        seconds = 3600 * local.hour + 60 * local.minute + local.second
        angles = 2 * np.pi * np.array([seconds / 86400, local.weekday() / 7])
        expected = np.full(15, np.nan)
        expected[10:] = len(recent), np.sin(angles[0]), np.cos(angles[0]), np.sin(angles[1]), np.cos(angles[1])
        receipt = None
        if recent:
            multiplier = np.array([prior.multiplier for prior in recent])
            history = np.log(multiplier[-8:])
            lags = history[-3:][::-1]
            expected[:len(lags)] = lags
            classes = np.bincount((multiplier[-8:] >= threshold).astype(int), minlength=2)
            probabilities = classes[classes > 0] / len(history)
            receipt = recent[-1].available
            expected[3:10] = (history.mean(), np.median(history), history.std(), np.quantile(history, .75),
                              np.mean(multiplier > 5), -np.dot(probabilities, np.log2(probabilities)),
                              (row.start - receipt) / 1_000_000)
        unequal_columns = np.flatnonzero(~np.isclose(matrix[index], expected, equal_nan=True, rtol=2e-6, atol=2e-7))
        if len(unequal_columns) or receipt != receipts[index]:
            yield index, unequal_columns.tolist(), receipt != receipts[index]

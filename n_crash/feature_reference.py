"""Numerical reference for receipt-qualified benchmark inputs.

This module accepts rows already admitted by a cutoff verifier. It is separate
from the feature builders used during training and materialization.
"""

from datetime import datetime
from hashlib import sha256
from json import dumps
from math import cos, pi, sin

from .istanbul import ISTANBUL


def reference_fingerprint(rounds):
    digest = sha256()
    for row in rounds:
        fields = [row.identifier, row.start, row.crash, row.available, row.multiplier, row.session]
        digest.update((dumps(fields, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8"))
    return digest.hexdigest()


def standard_row(start, eligible, threshold):
    import numpy as np

    local = datetime.fromtimestamp(start // 1_000_000, ISTANBUL)
    seconds = (local.hour * 60 + local.minute) * 60 + local.second
    daily = 2 * pi * seconds / 86400
    weekly = 2 * pi * local.weekday() / 7
    result = np.full(15, np.nan, dtype=np.float32)
    result[10:] = (len(eligible), sin(daily), cos(daily), sin(weekly), cos(weekly))
    if not eligible:
        return result

    observed = np.array([row.multiplier for row in eligible], dtype=np.float64)
    recent = observed[-8:]
    logs = np.log(recent)
    lags = logs[::-1][:3]
    result[:len(lags)] = lags
    fraction = np.count_nonzero(recent >= threshold) / len(recent)
    likelihoods = (fraction, 1 - fraction)
    entropy = sum(-p * np.log2(p) for p in likelihoods if p > 0)
    result[3:10] = (np.mean(logs), np.median(logs), np.std(logs), np.quantile(logs, .75),
                    np.count_nonzero(observed > 5) / len(observed), entropy,
                    (start - eligible[-1].available) / 1e6)
    return result

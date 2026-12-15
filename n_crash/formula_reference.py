"""Independent numerical checks for historical desktop and spline calculations."""

from collections import defaultdict
from datetime import datetime, timedelta
from math import exp, log
from statistics import median

import numpy as np

from .istanbul import ISTANBUL


def preview_reference_rows(rounds, indices, check):
    from .formula_forecast import CLOCK_DAYS, CLOCK_MIN_DATES, CLOCK_WINDOWS, HISTORY, MINIMUM, RECENT
    from .formula_catalog import QUICK_KEYS

    by_date = defaultdict(list)
    for row in rounds:
        local = datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL)
        by_date[local.date()].append((local.hour * 3600 + local.minute * 60 + local.second, row))

    for index in indices:
        check()
        cutoff = rounds[index].start
        local = datetime.fromtimestamp((cutoff-1) // 1_000_000, ISTANBUL)
        second = local.hour * 3600 + local.minute * 60 + local.second
        history = [row for row in rounds[max(0, index-HISTORY):index] if row.available < cutoff]
        values = [row.multiplier for row in history]
        recent = values[-RECENT:]
        n = len(recent)
        hour = [row.multiplier for row in history
                if datetime.fromtimestamp(row.start // 1_000_000, ISTANBUL).hour == local.hour]
        eligible = []
        for offset in range(1, CLOCK_DAYS+1):
            for when, row in by_date.get(local.date()-timedelta(days=offset), ()):
                distance = abs(when-second)
                if row.available < cutoff:
                    eligible.append((min(distance, 86400-distance), offset, row.multiplier))
        clock = np.nan
        for radius in CLOCK_WINDOWS:
            matches = [(date, value) for distance, date, value in eligible if distance <= radius]
            if len(matches) >= MINIMUM and len({date for date, _ in matches}) >= CLOCK_MIN_DATES:
                clock = median(value for _, value in matches)
                break
        reference = {
            "historical": median(values) if len(values) >= MINIMUM else np.nan,
            "rolling": median(recent) if n >= MINIMUM else np.nan,
            "geometric": exp(sum(log(value) for value in recent)/n) if n >= MINIMUM else np.nan,
            "weighted": sum((i+1)*value for i, value in enumerate(recent))/sum(range(1, n+1)) if n >= MINIMUM else np.nan,
            "istanbul": median(hour) if len(hour) >= MINIMUM else np.nan,
            "clock": clock,
        }
        yield np.array([reference[key] for key in QUICK_KEYS])


def verify_preview(rounds, output, check, *, limit=64, allow_missing=False):
    from .formula_catalog import QUICK_KEYS

    if output.shape != (len(rounds), len(QUICK_KEYS)):
        raise ValueError("Unexpected historical preview matrix shape.")
    if len({row.identifier for row in rounds}) != len(rounds) or any(
        not row.start <= row.crash <= row.available for row in rounds
    ) or any(a.crash >= b.start for a, b in zip(rounds, rounds[1:])):
        raise ValueError("Invalid preview chronology or duplicate round.")
    indices = np.linspace(0, len(rounds)-1, min(len(rounds), limit), dtype=int)
    missing = 0
    for index, expected in zip(indices, preview_reference_rows(rounds, indices, check), strict=True):
        observed = output[index]
        if allow_missing:
            missing += int(np.count_nonzero(np.isnan(observed) & np.isfinite(expected)))
            expected[np.isnan(observed)] = np.nan
        if not np.allclose(observed, expected,
                           atol=1e-12, rtol=1e-12, equal_nan=True):
            raise ValueError("Historical desktop preview differs from the independent cutoff reference.")
    return {"rows_checked": len(indices), "rows_total": len(rounds), "version": "preview-reference-1",
            "reference_supported_outputs_withheld": missing}


def spline_reference(values, parameters):
    """Evaluate stored quadratic spline parameters without the fitted sklearn transformer."""
    from scipy.interpolate import BSpline

    degree = 2
    matrix = []
    for values_for_feature, knots in zip(np.asarray(values).T, parameters["knots"], strict=True):
        safe = np.clip(values_for_feature, knots[degree], knots[-degree-1])
        basis = BSpline.design_matrix(safe, knots, degree).toarray()
        matrix.append(basis[:, :-1])
    coefficients = np.array(parameters["coefficients"])
    intercept = float(parameters["intercept"])
    if not np.isfinite(coefficients).all() or not np.isfinite(intercept):
        raise ValueError("Invalid fitted spline parameters.")
    with np.errstate(over="raise", invalid="raise"):
        return np.exp(intercept + np.column_stack(matrix) @ coefficients)

"""Independent references for archived ordered-series diagnostics."""

from itertools import accumulate, islice
from math import cos, fsum, isfinite, sqrt, tau, ulp
from operator import itemgetter

import numpy as np

from .numerical_references import check, density


LAGS = 10
CUSUM_TEST = "CUSUM change point permutation"


def levinson_durbin(autocorrelations):
    coefficients, diagonal = [], []
    innovation = 1.
    for lag, correlation in enumerate(autocorrelations):
        preceding = autocorrelations[:lag]
        partial = (correlation - fsum(a * b for a, b in zip(coefficients, reversed(preceding)))) / innovation
        coefficients = [a - partial * b for a, b in zip(coefficients, reversed(coefficients))] + [partial]
        diagonal.append(partial)
        innovation *= (1 - partial) * (1 + partial)
    return diagonal


def numeric_row(label, actual, expected, *, absolute=0., relative=0.):
    if isinstance(actual, np.generic):
        actual = actual.item()
    if type(actual) not in (int, float) or not isfinite(actual):
        return check("randomness", f"{label} is finite", 0, 1)
    return check("randomness", label, actual, expected, absolute=absolute, relative=relative)


def pacf_references(logged, archived):
    n = len(logged)
    constant = not np.ptp(logged)
    if constant:
        # Some old constant arrays leave a uniform nonzero residual after the binary64 mean.
        # That artifact has known correlations, but the underlying PACF is not identifiable.
        roundoff = logged[0] != logged.mean()
        acf = [(n - lag) / n for lag in range(1, LAGS + 1)] if roundoff else []
    else:
        shifted = [float(value) - float(logged[0]) for value in logged]
        mean = fsum(shifted) / n
        centered = [value - mean for value in shifted]
        energy = fsum(value * value for value in centered)
        acf = [fsum(x * y for x, y in zip(centered[lag:], centered)) / energy for lag in range(1, LAGS + 1)]
    expected = levinson_durbin(acf) if acf else [None] * LAGS
    evidence = {"status": "constant_cohort" if constant else "available", "lags": LAGS,
                "legacy_centering_residual": bool(constant and acf), "reference": expected}
    sized = isinstance(archived, list) and len(archived) == LAGS
    rows = [check("randomness", "Archived PACF contains ten lags", int(sized), 1)]
    if sized and acf:
        rows.extend(numeric_row(f"Archived PACF lag {lag}", actual, reference, absolute=2e-11, relative=2e-10)
                    for lag, (actual, reference) in enumerate(zip(archived, expected, strict=True), 1))
    elif sized:
        rows.append(check("randomness", "Archived PACF unavailable for a constant cohort",
                          int(all(value is None for value in archived)), 1))
    return acf if not constant else [], evidence, rows


def cumulative_scores(centered, first, last):
    """Inclusive scan over one-based boundaries, with a separate scalar accumulator."""
    return map(abs, islice(accumulate(centered.tolist()), first - 1, last))


def saved_change_references(logged, findings, draws, seed, cancel):
    sample = logged[-50_000:]
    n, offset = len(sample), len(logged) - len(sample)
    tests = findings["tests"]
    available = bool(np.ptp(logged))
    rows = [check("randomness", "Archived CUSUM availability", int(CUSUM_TEST in tests), int(available))]
    candidate = findings.get("cusum_candidate_index")
    if not available:
        rows.append(check("randomness", "Constant cohort has no archived CUSUM boundary", int(candidate is None), 1))
        return {"status": "constant_cohort", "sample_size": n}, rows

    # Preserve the archived binary64 log and centering convention at equality in the permutation tail.
    boundary, peak = max(enumerate(cumulative_scores(sample - sample.mean(), 1, n), 1), key=itemgetter(1))
    rng = np.random.default_rng(seed)
    for _ in range(draws):
        cancel()
        rng.permutation(n)  # The previous mutual-information test consumes one shuffle per draw.
    exceedances = 0
    for _ in range(draws):
        cancel()
        permuted = rng.permutation(sample)
        exceedances += max(cumulative_scores(permuted - permuted.mean(), 1, n)) >= peak
    index = offset + boundary - 1
    effect, p_value = peak / sqrt(n), (1 + int(exceedances)) / (1 + draws)
    entry = tests.get(CUSUM_TEST)
    entry = entry if isinstance(entry, dict) else {}
    rows.extend((numeric_row("Archived CUSUM boundary index", candidate, index),
                 numeric_row("Archived CUSUM sample size", entry.get("n"), n),
                 numeric_row("Archived CUSUM scaled score", entry.get("effect"), effect, absolute=2e-12, relative=2e-12),
                 numeric_row("Archived CUSUM permutation probability", entry.get("p"), p_value)))
    return {"status": "available", "sample_size": n, "candidate_index": index, "scaled_score": effect,
            "global_permutation_p": p_value, "exceedances": int(exceedances), "draws": draws, "seed": seed}, rows


def chronological_change_references(values, archived, draws, seed, cancel):
    """Verify the separate trimmed and standardized Chronological diagnostics view."""
    logged = np.log(values)
    n = len(logged)
    spread = float(logged.std())
    if not spread:
        return [check("randomness", "Chronological CUSUM unavailable for an exact constant", int(archived is None), 1)]
    margin = max(2, n // 10)
    centered = logged - logged.mean()
    normalization = spread * n**.5
    scores = (item / normalization for item in cumulative_scores(centered, margin, n - margin))
    index, peak = max(enumerate(scores, margin), key=itemgetter(1))
    rng = np.random.default_rng(seed)
    exceedances = 0
    for _ in range(draws):
        cancel()
        exceedances += max(cumulative_scores(rng.permutation(centered), margin, n - margin)) / normalization >= peak - 1e-12
    entry = archived if isinstance(archived, dict) else {}
    return [numeric_row("Chronological CUSUM boundary after round", entry.get("candidate_boundary_after_round"), index),
            numeric_row("Chronological CUSUM standardized score", entry.get("score"), peak, absolute=2e-12, relative=2e-12),
            numeric_row("Chronological CUSUM draws", entry.get("draws"), draws),
            numeric_row("Chronological CUSUM permutation probability", entry.get("global_permutation_p"),
                        (1 + int(exceedances)) / (1 + draws))]

def chronological_spectral_references(values, archived, cancel):
    """Reconstruct a one-sided window comparison from the released round order."""
    logged = np.log(values)
    count = len(logged)
    low, high = float(logged.min()), float(logged.max())
    if low == high:
        row = check("spectral", "Constant chronology has no window comparison", int(archived is None), 1)
        return {"status": "constant_cohort", "passed": row["passed"], "references": [row]}

    rows = [check("spectral", "Chronological window comparison is present", int(isinstance(archived, dict)), 1)]
    if not isinstance(archived, dict):
        return {"status": "missing", "passed": False, "references": rows}

    # The production route centers binary64 log values. A near-flat series can
    # move the apparent peak under roundoff before either transform is applied.
    if high - low <= 16 * max(ulp(low), ulp(high)):
        rows.append(check("spectral", "Chronological log variation exceeds the centering precision floor", 0, 1))
        return {"status": "unresolved_at_binary64_precision", "passed": False, "references": rows}

    # Subtract an offset first to retain small oscillations when the log level is large.
    offsets = logged - low
    centered = offsets - fsum(offsets) / count
    window = np.asarray([.5 * (1 - cos(tau * i / count)) for i in range(count)])
    direct = count <= 128
    powers = []
    for weighted, energy in ((centered * window, fsum(window * window)), (centered, count)):
        cancel()
        if direct:
            power = [density(weighted, index, energy) for index in range(1, count // 2 + 1)]
        else:
            transforms = np.fft.rfft(weighted)[1:]
            power = (2 / energy) * np.square(np.abs(transforms))
            if count % 2 == 0:
                power[-1] /= 2
        powers.append(power)

    radius = archived.get("band_radius_bins")
    rows.append(check("spectral", "Chronological window excludes a shared two-bin radius",
                      int(type(radius) is int and radius == 2), 1))
    peak = archived.get("peak_frequency")
    valid_peak = type(peak) in (int, float) and isfinite(peak) and 0 < peak <= .5
    index = round(peak * count) if valid_peak else 0
    maximum = max(powers[0])
    reference_index = max(range(1, len(powers[0]) + 1), key=lambda i: powers[0][i - 1])
    tied_peaks = [i for i, candidate in enumerate(powers[0], 1) if maximum - candidate <= 2e-10 * maximum]
    valid_peak = index in tied_peaks and abs(peak - index / count) <= 1e-14
    rows.append(check("spectral", "Chronological strongest positive-frequency Hann bin", int(valid_peak), 1))
    band_center = index if valid_peak else reference_index
    fractions = {}
    for key, power in zip(("hann_outside_power_fraction", "rectangular_outside_power_fraction"), powers, strict=True):
        expected = fsum(value for i, value in enumerate(power, 1) if abs(i - band_center) > 2) / fsum(power)
        fractions[key] = expected
        actual = archived.get(key)
        if type(actual) not in (int, float) or not 0 <= actual <= 1:
            rows.append(check("spectral", f"Chronological {key} is a probability fraction", 0, 1))
        else:
            rows.append(check("spectral", f"Chronological {key}", actual, expected, absolute=2e-10, relative=2e-9))
    return {"status": "compared", "passed": all(row["passed"] for row in rows), "references": rows,
            "basis": "direct DFT" if direct else "independently windowed real FFT",
            "reference_peak_frequency": reference_index / count, "tied_peak_bins": tied_peaks,
            "band_radius_bins": 2, **fractions}

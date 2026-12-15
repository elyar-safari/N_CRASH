import math
from warnings import catch_warnings, simplefilter

import numpy as np
from scipy import stats

from .analysis import bootstrap_interval


SERIAL_LIMITATION = "The normal approximation assumes an uncorrelated, stationary null and can be inaccurate in short series."
TEST_LIMITATIONS = {
    **{f"Autocorrelation lag {lag}": SERIAL_LIMITATION for lag in range(1, 11)},
    "Ljung–Box": "The chi-square reference is asymptotic. This is a joint test of ten linear correlations.",
    "Runs": "The null is exchangeable threshold labels. The normal approximation needs adequate counts in both classes.",
    "Lag-1 mutual information permutation": "Shuffling assumes exchangeability. Quantile binning loses detail and ties can reduce the effective bin count.",
    "Kolmogorov–Smirnov between halves": "Calibration assumes independent continuous samples. Discrete ties or serial dependence can affect the p-value.",
    "Anderson–Darling between halves": "The two halves must be independent under the null. The reported p-value is capped by the tabulated range.",
    "Distribution stability across four blocks": "Kruskal–Wallis uses independent groups and an asymptotic reference. Changes in shape can contribute to rejection.",
    "CUSUM change point permutation": "The permutation reference requires exchangeability. The selected boundary is exploratory and has no archived location interval.",
    "Dickey–Fuller unit-root Monte Carlo": "The null is a Gaussian random walk. This regression omits augmented lags and a deterministic trend.",
}


def randomness_limitations(findings):
    """Describe the reported tests without changing the archived calculation."""
    return {
        "tests": {name: {"available": name in findings["tests"], "limitations": limitation}
                  for name, limitation in TEST_LIMITATIONS.items()},
        "multiplicity": "Holm controls family-wise error for valid individual p-values. Benjamini–Hochberg assumes "
                        "independence or suitable positive dependence for its usual false discovery rate guarantee.",
        "permutation_resolution": "The smallest Monte Carlo p-value is 1 divided by one plus the configured number of draws.",
        "coverage": "Each test addresses its stated null hypothesis and uses the recorded order and sample size.",
    }


def adjusted_pvalues(values, *, fdr=False):
    ranked = sorted((value, key) for key, value in values.items() if value is not None)
    corrected = {}
    if fdr:
        limit = 1.0
        for index in range(len(ranked) - 1, -1, -1):
            value, key = ranked[index]
            limit = min(limit, value * len(ranked) / (index + 1))
            corrected[key] = limit
    else:
        limit = 0.0
        for index, (value, key) in enumerate(ranked):
            limit = max(limit, min(1.0, value * (len(ranked) - index)))
            corrected[key] = limit
    return corrected


def entropy(counts):
    probabilities = np.asarray(counts, dtype=float)
    probabilities = probabilities[probabilities > 0]
    if not len(probabilities):
        return 0.0
    probabilities /= probabilities.sum()
    return float(-np.sum(probabilities * np.log2(probabilities)))


def autocorrelations(values, lags):
    centered = values - values.mean()
    denominator = np.dot(centered, centered)
    if denominator <= 0:
        return [None] * lags
    size = 1 << (2 * len(values) - 1).bit_length()
    transform = np.fft.rfft(centered, size)
    acf = np.fft.irfft(transform * transform.conj(), size)[:lags + 1] / denominator
    return acf[1:].tolist()


def mutual_information(left, right, bins):
    joint = np.bincount(left * bins + right, minlength=bins * bins)
    return max(0.0, entropy(np.bincount(left)) + entropy(np.bincount(right)) - entropy(joint))


def df_statistic(series):
    lag, difference = series[:-1], np.diff(series)
    lag = lag - lag.mean()
    difference = difference - difference.mean()
    scale = np.dot(lag, lag)
    if scale <= 0:
        return None
    coefficient = np.dot(lag, difference) / scale
    residual = difference - coefficient * lag
    variance = np.dot(residual, residual) / (len(lag) - 2)
    return float(coefficient / math.sqrt(variance / scale)) if variance > 0 else None


def statistical_report(multipliers, threshold, seed=42, draws=399):
    from .power_study import power_study

    values = np.log(np.asarray(multipliers, dtype=float))
    n = len(values)
    if n < 40:
        raise ValueError("At least 40 rounds are needed for statistical research.")
    sample = values[-50_000:]
    m = len(sample)
    rng = np.random.default_rng(seed)
    binary = values >= math.log(threshold)
    counts = np.bincount(binary.astype(int), minlength=2)
    acf = autocorrelations(values, 10)
    pacf = [None] * 10
    tests = {}

    def record(name, effect, p, count, unit):
        tests[name] = {"effect": float(effect) if effect is not None and math.isfinite(effect) else None,
                       "p": float(p) if p is not None and math.isfinite(p) else None,
                       "n": count, "effect_unit": unit}

    if acf[0] is not None:
        full = np.asarray([1.0, *acf])
        for lag in range(1, 11):
            index = np.arange(lag)
            matrix = full[np.abs(index[:, None] - index)]
            pacf[lag - 1] = float(np.linalg.lstsq(matrix, full[1:lag + 1], rcond=None)[0][-1])
            p = min(1.0, 2 * stats.norm.sf(abs(acf[lag - 1]) * math.sqrt(n)))
            record(f"Autocorrelation lag {lag}", acf[lag - 1], p, n, "correlation")
        q = n * (n + 2) * sum(value ** 2 / (n - lag) for lag, value in enumerate(acf, 1))
        record("Ljung–Box", q, stats.chi2.sf(q, 10), n, "Q")

    a, b = (int(value) for value in counts)
    if a and b:
        runs = 1 + int(np.count_nonzero(binary[1:] != binary[:-1]))
        expected = 1 + 2 * a * b / n
        variance = 2 * a * b * (2 * a * b - n) / (n * n * (n - 1))
        if variance > 0:
            record("Runs", runs - expected, 2 * stats.norm.sf(abs(runs - expected) / math.sqrt(variance)), n, "runs minus expected")

    boundaries = np.unique(np.quantile(sample, [.2, .4, .6, .8]))
    groups = np.searchsorted(boundaries, sample)
    bins = len(boundaries) + 1
    observed = mutual_information(groups[:-1], groups[1:], bins)
    exceed = 0
    for _ in range(draws):
        draw = rng.permutation(groups)
        exceed += mutual_information(draw[:-1], draw[1:], bins) >= observed - 1e-12
    record("Lag-1 mutual information permutation", observed, (1 + exceed) / (draws + 1), m, "bits")
    order = np.argsort(np.lib.stride_tricks.sliding_window_view(sample, 3), axis=1, kind="stable")
    ordinal = order[:, 0] * 9 + order[:, 1] * 3 + order[:, 2]
    permutation_entropy = entropy(np.bincount(ordinal)) / math.log2(6)

    middle = n // 2
    before, after = values[:middle], values[middle:]
    if np.ptp(values) > 0:
        ks = stats.ks_2samp(before, after)
        record("Kolmogorov–Smirnov between halves", ks.statistic, ks.pvalue, n, "KS distance")
        with catch_warnings():
            simplefilter("ignore", UserWarning)
            ad = stats.anderson_ksamp([before, after])
        record("Anderson–Darling between halves", ad.statistic, ad.pvalue, n, "AD statistic")
        test = stats.kruskal(*np.array_split(values, 4))
        record("Distribution stability across four blocks", test.statistic, test.pvalue, n, "H")
        deviations = np.abs(np.cumsum(sample - sample.mean()))
        point = int(np.argmax(deviations))
        exceed = sum(np.max(np.abs(np.cumsum(draw - draw.mean()))) >= deviations[point]
                     for draw in (rng.permutation(sample) for _ in range(draws)))
        record("CUSUM change point permutation", deviations[point] / math.sqrt(m),
               (1 + exceed) / (draws + 1), m, "scaled CUSUM")
    else:
        point = None

    stationary_sample = values[-4096:]
    df = df_statistic(stationary_sample)
    if df is not None:
        exceed = sum(df_statistic(np.cumsum(rng.normal(size=len(stationary_sample)))) <= df for _ in range(draws))
        record("Dickey–Fuller unit-root Monte Carlo", df, (1 + exceed) / (draws + 1), len(stationary_sample), "DF t")

    p_values = {name: row["p"] for name, row in tests.items()}
    holm, fdr = adjusted_pvalues(p_values), adjusted_pvalues(p_values, fdr=True)
    for name, row in tests.items():
        row.update(holm_p=holm.get(name), fdr_p=fdr.get(name))
    power = (stats.norm.ppf(1 - .05 / (2 * max(1, len(tests)))) + stats.norm.ppf(.8)) / math.sqrt(n)
    return {
        "rounds": n, "threshold": threshold, "acf": acf, "pacf": pacf, "tests": tests,
        "threshold_rate": float(binary.mean()), "threshold_entropy_bits": entropy(counts),
        "permutation_entropy_normalized": permutation_entropy,
        "ties_in_ordinal_windows": float(np.mean(np.any(np.diff(np.sort(
            np.lib.stride_tricks.sliding_window_view(sample, 3), axis=1), axis=1) == 0, axis=1))),
        "threshold_rate_interval": bootstrap_interval(binary.astype(float).tolist(), seed, draws),
        "approximate_80_percent_detectable_correlation": float(power),
        "simulated_power": power_study(n, seed),
        "cusum_candidate_index": n - m + point if point is not None else None,
        "rolling_distribution": [
            {"ending_index": stop, "rounds": min(500, stop),
             "median_multiplier": float(np.exp(np.median(values[max(0, stop - 500):stop]))),
             "threshold_rate": float(binary[max(0, stop - 500):stop].mean())}
            for stop in sorted(set(np.linspace(1, n, min(30, n), dtype=int).tolist()))
        ],
    }

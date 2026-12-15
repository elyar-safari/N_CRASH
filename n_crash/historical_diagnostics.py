"""Descriptive checks and bounded uncertainty for a selected historical cohort."""

from collections import Counter
from math import cos, isclose, sin, sqrt, tau

import numpy as np
from scipy.stats import kendalltau, ks_2samp, rankdata

from .dependence_references import dependence_reference, distance_sample, empirical_copula, rescale
from .istanbul import istanbul
from .research_control import check_cancelled
from .research_statistics import adjusted_pvalues
from .robust_covariance import robust_covariance


VERSION = "descriptive-temporal-4"
MAX_SAMPLE = 2048
DRAWS = 199


def sample(values):
    if len(values) <= MAX_SAMPLE:
        return np.asarray(values, dtype=float)
    return np.asarray(values, dtype=float)[np.linspace(0, len(values) - 1, MAX_SAMPLE, dtype=int)]


def block_indices(rng, count):
    width = max(2, round(count**(1/3)))
    starts = rng.integers(0, count, size=(count + width - 1)//width)
    return ((starts[:, None] + np.arange(width)) % count).ravel()[:count]


def rank_score(a, b):
    left, right = rankdata(a), rankdata(b)
    left, right = left - left.mean(), right - right.mean()
    length = float(np.linalg.norm(left) * np.linalg.norm(right))
    return float((left @ right) / length) if length else None


def distance_correlation(first, second):
    def centered(values):
        points = rescale(values)
        distance = np.abs(points[:, None] - points[None, :])
        means = distance.mean(axis=0)
        return distance - means[:, None] - means[None, :] + means.mean()

    left, right = centered(first), centered(second)
    denominator = sqrt(float(np.mean(left * left)) * float(np.mean(right * right)))
    return sqrt(float(np.clip(np.mean(left * right) / denominator, 0., 1.))) if denominator else None


def pair_dependence(a, b, rho, cancel=None):
    check_cancelled(cancel)
    small_a, small_b, indices = distance_sample(a, b)
    result = {
        "pearson_r": float(np.clip(np.corrcoef(rescale(a), rescale(b))[0, 1], -1., 1.)),
        "spearman_rho": float(np.clip(rho, -1., 1.)),
        "kendall_tau_b": float(kendalltau(a, b, variant="b").statistic),
        "distance_correlation": distance_correlation(small_a, small_b),
        "distance_sample_size": len(indices), "distance_sample_indices": indices.tolist(),
    }
    result["independent_reference"] = dependence_reference(a, b, result, cancel)
    result["robust_covariance"] = robust_covariance(a, b, cancel)
    result["empirical_copula"] = empirical_copula(a, b)
    return result


def rank_receipt(first, second, rng, cancel):
    a, b = sample(first), sample(second)
    if len(a) < 8:
        return {"eligible": len(first), "used": len(a), "status": "At least eight pairs are required."}
    observed = rank_score(a, b)
    if observed is None:
        return {"eligible": len(first), "used": len(a), "status": "A coordinate is constant."}
    intervals = []
    for attempt in range(DRAWS):
        if attempt % 16 == 0:
            check_cancelled(cancel)
        indices = block_indices(rng, len(a))
        estimate = rank_score(a[indices], b[indices])
        if estimate is not None:
            intervals.append(estimate)
    left, right = rankdata(a), rankdata(b)
    left, right = left - left.mean(), right - right.mean()
    denominator = np.linalg.norm(left) * np.linalg.norm(right)
    shifts = rng.integers(1, len(a), size=DRAWS)
    extreme = sum(abs((left @ np.roll(right, int(shift))) / denominator) >= abs(observed) - 1e-12
                  for shift in shifts)
    dependence = pair_dependence(a, b, observed, cancel)
    independent = dependence["independent_reference"]["values"]["spearman_rho"]
    return {"eligible": len(first), "used": len(a), "rho": observed, "dependence": dependence,
            "block_bootstrap_interval_95": np.quantile(intervals, [.025, .975]).tolist() if len(intervals) >= 20 else None,
            "rotation_p": (extreme + 1) / (DRAWS + 1),
            "reference_rho": independent, "reference_agrees": isclose(observed, independent, abs_tol=1e-12)}


def distribution(first, second, rng, cancel):
    a, b = sample(first), sample(second)
    if min(len(a), len(b)) < 8:
        return {"eligible": [len(first), len(second)], "status": "At least eight observations per date group are required."}
    bootstrap = []
    for attempt in range(DRAWS):
        if attempt % 16 == 0:
            check_cancelled(cancel)
        bootstrap.append(float(np.median(b[block_indices(rng, len(b))]) - np.median(a[block_indices(rng, len(a))])))
    coordinates = np.sort(np.concatenate((a, b)))
    empirical_gap = np.abs(np.searchsorted(np.sort(a), coordinates, "right") / len(a) -
                           np.searchsorted(np.sort(b), coordinates, "right") / len(b))
    distance = float(np.max(empirical_gap))
    reference = float(ks_2samp(a, b, method="asymp").statistic)
    return {"eligible": [len(first), len(second)], "used": [len(a), len(b)],
            "medians": [float(np.median(a)), float(np.median(b))],
            "quartiles": [np.quantile(values, [.25, .75]).tolist() for values in (a, b)],
            "median_difference_interval_95": np.quantile(bootstrap, [.025, .975]).tolist(),
            "empirical_cdf_distance": distance, "reference_distance": reference,
            "reference_agrees": isclose(distance, reference, abs_tol=1e-12)}


def diagnose(rows, *, cancel=None, seed=42):
    rng = np.random.default_rng(seed)
    rows = sorted(rows, key=lambda row: (row["started"], row["session_id"], row["round_id"]))
    values = np.asarray([row["multiplier"] for row in rows])
    pairs = [(a["multiplier"], b["multiplier"]) for a, b in zip(rows, rows[1:])
             if a["session_id"] == b["session_id"]]
    lag_left, lag_right = zip(*pairs) if pairs else ((), ())
    clocks = [istanbul(row["started"]) for row in rows]
    phase = [tau * (stamp.hour*3600 + stamp.minute*60 + stamp.second)/86400 for stamp in clocks]
    examples = {"Adjacent selected rounds within a session": (lag_left, lag_right),
                "Istanbul clock sine": (values, [sin(value) for value in phase]),
                "Istanbul clock cosine": (values, [cos(value) for value in phase])}
    ranked = {key: rank_receipt(a, b, rng, cancel) for key, (a, b) in examples.items()}
    for key, p in adjusted_pvalues({key: row.get("rotation_p") for key, row in ranked.items()}).items():
        ranked[key]["holm_p"] = p
    dates = Counter(row["date"] for row in rows)
    first_day = min(dates, default=None)
    first = [row["multiplier"] for row in rows if row["date"] == first_day]
    remaining = [row["multiplier"] for row in rows if row["date"] != first_day]
    split = distribution(first, remaining, rng, cancel)
    keep = min(len(values), MAX_SAMPLE)
    synthetic = rank_receipt(rng.random(keep), rng.normal(size=keep), rng, cancel)
    return {"version": VERSION, "seed": seed, "resamples": DRAWS, "rows": len(rows), "istanbul_dates": dict(dates),
            "correlations": ranked, "distribution": {"reference_group": first_day, "comparison_group": "Other matched dates",
                                                       **split},
            "independent_synthetic_control": synthetic,
            "scope": "Retrospective description of the selected clock matches. Ranks and quartiles limit heavy-tail "
                     "influence. Evenly spaced subsampling bounds computation. Adjacent pairs refer to the selected rows. "
                     "Circular block intervals and rotation p-values depend on stability and weak dependence in the "
                     "selected series. Holm adjusts the three Spearman hypotheses. Pearson, Kendall and distance "
                     "correlation are additional descriptive estimates. Distance correlation uses up to 512 evenly "
                     "spaced pairs from each retained series. Distribution comparisons give sample counts and an "
                     "empirical distance without an IID significance claim."}

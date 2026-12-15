"""Independent checks for the bounded historical pair-dependence report."""

from math import fsum, isclose, isfinite, sqrt

import numpy as np

from .numerical_references import doubled_midranks
from .research_control import check_cancelled


DISTANCE_LIMIT = 512
CORRELATION_TOLERANCE = 2e-12


def linear_reference(first, second):
    a = [value - first[0] for value in first]
    b = [value - second[0] for value in second]
    mean_a, mean_b = fsum(a) / len(a), fsum(b) / len(b)
    center_a = [value - mean_a for value in a]
    center_b = [value - mean_b for value in b]
    scale = sqrt(fsum(item * item for item in center_a)) * sqrt(fsum(item * item for item in center_b))
    return fsum(x * y for x, y in zip(center_a, center_b, strict=True)) / scale if scale else None


def kendall_reference(first, second, cancel):
    tied_a, tied_b, tied_both, score = 0, 0, 0, 0
    for index in range(len(first) - 1):
        if index % 128 == 0:
            check_cancelled(cancel)
        a = np.sign(first[index] - first[index + 1:])
        b = np.sign(second[index] - second[index + 1:])
        tied_a += int(np.count_nonzero(a == 0))
        tied_b += int(np.count_nonzero(b == 0))
        tied_both += int(np.count_nonzero((a == 0) & (b == 0)))
        score += int(np.sum(a * b))
    pairs = len(first) * (len(first) - 1) // 2
    scale = sqrt((pairs - tied_a) * (pairs - tied_b))
    return {"tau_b": score / scale if scale else None, "total_candidate_pairs": pairs,
            "ties_left": tied_a, "ties_right": tied_b, "ties_both": tied_both,
            "concordance_minus_discordance": score}


def distance_sample(first, second):
    indices = np.linspace(0, len(first) - 1, min(len(first), DISTANCE_LIMIT), dtype=int)
    return first[indices], second[indices], indices


def rescale(values):
    width = float(np.ptp(values))
    return (values - values.min()) / width if width else np.zeros_like(values)


def distance_squared_reference(first, second, cancel):
    """Use raw pair products and row means in lieu of double-centering matrices."""
    left, right = rescale(first), rescale(second)
    means_a, means_b, products, squares_a, squares_b = [], [], [], [], []
    for index, (x, y) in enumerate(zip(left, right, strict=True)):
        if index % 64 == 0:
            check_cancelled(cancel)
        a, b = np.abs(left - x), np.abs(right - y)
        means_a.append(float(a.mean()))
        means_b.append(float(b.mean()))
        products.append(float(a @ b))
        squares_a.append(float(a @ a))
        squares_b.append(float(b @ b))
    size = len(left)
    a_mean, b_mean = fsum(means_a) / size, fsum(means_b) / size
    squared_covariance = fsum(products) / size**2 - 2 * fsum(x * y for x, y in zip(means_a, means_b, strict=True)) / size
    squared_covariance += a_mean * b_mean
    variance_a = fsum(squares_a) / size**2 - 2 * fsum(value * value for value in means_a) / size + a_mean**2
    variance_b = fsum(squares_b) / size**2 - 2 * fsum(value * value for value in means_b) / size + b_mean**2
    denominator = sqrt(max(0., variance_a) * max(0., variance_b))
    return max(0., squared_covariance) / denominator if denominator else None


def dependence_reference(first, second, saved, cancel=None):
    first, second = np.asarray(first, dtype=float), np.asarray(second, dtype=float)
    references = {"pearson_r": linear_reference(first, second),
                  "spearman_rho": linear_reference(doubled_midranks(first)[0], doubled_midranks(second)[0])}
    counts = kendall_reference(first, second, cancel)
    references["kendall_tau_b"] = counts["tau_b"]
    small_a, small_b, indices = distance_sample(first, second)
    squared_distance = distance_squared_reference(small_a, small_b, cancel)
    references["distance_correlation"] = min(1., sqrt(squared_distance)) if squared_distance is not None else None
    checks = {}
    for name, expected in references.items():
        value = saved.get(name)
        available = type(value) in (int, float) and isfinite(value)
        if expected is None:
            checks[name] = name in saved and value is None
        elif name == "distance_correlation":
            checks[name] = available and 0. <= value <= 1. and isclose(
                value**2, squared_distance, abs_tol=CORRELATION_TOLERANCE, rel_tol=0.)
        else:
            checks[name] = available and -1. <= value <= 1. and isclose(
                value, expected, abs_tol=CORRELATION_TOLERANCE, rel_tol=0.)
    checks["distance_sample"] = (type(saved.get("distance_sample_size")) is int
                                 and saved["distance_sample_size"] == len(indices)
                                 and saved.get("distance_sample_indices") == indices.tolist())
    return {"passed": all(checks.values()), "checks": checks, "values": references, "kendall_pair_counts": counts}

COPULA_GRID = (.25, .50, .75)


def copula_reference(first, second, recorded):
    """Check pseudo-observation counts by integer doubled midranks."""
    count = len(first)
    left = doubled_midranks(first)[0]
    right = doubled_midranks(second)[0]
    expected = [[sum(a - 1 <= 2 * count * u and b - 1 <= 2 * count * v
                     for a, b in zip(left, right, strict=True)) for v in COPULA_GRID] for u in COPULA_GRID]
    try:
        return (recorded["grid"] == list(COPULA_GRID) and recorded["pairs"] == count
                and recorded["counts"] == expected
                and len(recorded["probabilities"]) == len(expected)
                and all(len(row) == len(reference)
                        and all(isclose(value, number / count, abs_tol=1e-15, rel_tol=0.)
                                for value, number in zip(row, reference, strict=True))
                        for row, reference in zip(recorded["probabilities"], expected, strict=True)))
    except (KeyError, TypeError, ValueError):
        return False


def empirical_copula(first, second):
    from scipy.stats import rankdata

    if len(first) != len(second) or not len(first):
        raise ValueError("Choose aligned nonempty pairs for the empirical copula.")
    size = len(first)
    u, v = ((rankdata(column, method="average") - .5) / size for column in (first, second))
    counts = np.count_nonzero(((u[None, :] <= np.asarray(COPULA_GRID)[:, None])[:, None, :]
                               & (v[None, :] <= np.asarray(COPULA_GRID)[:, None])[None, :, :]), axis=2)
    result = {"grid": list(COPULA_GRID), "pairs": size, "counts": counts.tolist(),
              "probabilities": (counts / size).tolist(),
              "definition": "Empirical joint CDF of (average rank − 0.5) / pair count. Ties use midranks."}
    result["reference_passed"] = copula_reference(first, second, result)
    return result

"""Winsorized covariance and fixed-preprocessing influence for matched historical pairs."""

from math import fsum, isclose, isfinite

import numpy as np

from .research_control import check_cancelled
from .statistical_references import interpolated_quantile


QUANTILES = (.05, .25, .5, .75, .95)


def covariance_reference(first, second):
    mean_first = fsum(first) / len(first)
    mean_second = fsum(second) / len(second)
    return fsum((x - mean_first) * (y - mean_second)
                for x, y in zip(first, second, strict=True)) / (len(first) - 1)


def robust_reference(first, second, saved, cancel=None):
    """Reconstruct clipping, covariance and delete-one influence using scalar sums."""
    sources = tuple(tuple(map(float, column)) for column in (first, second))
    count = len(first)

    def close(value, expected):
        return type(value) in (int, float) and isfinite(value) and isclose(
            value, expected, rel_tol=5e-10, abs_tol=2e-11)

    def matrix_matches(actual, expected):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(isinstance(row, list) and len(row) == len(reference)
                        and all(close(value, wanted) for value, wanted in zip(row, reference, strict=True))
                        for row, reference in zip(actual, expected, strict=True)))

    cuts = [[interpolated_quantile(ordered, q) for q in QUANTILES] for ordered in map(sorted, sources)]
    cut_counts = [[sum(value < row[0] for value in column), sum(value > row[-1] for value in column)]
                  for column, row in zip(sources, cuts, strict=True)]
    checks = {
        "frozen_matched_pairs": type(saved.get("sample_size")) is int and saved["sample_size"] == count,
        "quantile_grid": saved.get("percentiles") == list(QUANTILES),
        "fixed_quantile_values": matrix_matches(saved.get("quantiles"), cuts),
        "strict_clipping_counts": saved.get("clipped_per_coordinate") == cut_counts,
    }
    shifted = [[min(max(value, cut[0]), cut[-1]) - cut[2] for value in column]
               for column, cut in zip(sources, cuts, strict=True)]
    expected = [[covariance_reference(x, y) for y in shifted] for x in shifted]
    checks["winsorized_covariance"] = matrix_matches(saved.get("winsorized_covariance"), expected)
    iqr = [row[3] - row[1] for row in cuts]
    checks["coordinate_iqr"] = matrix_matches([saved.get("iqr")], [iqr])
    if min(iqr) == 0.:
        checks["standardized_availability"] = saved.get("standardized_status") == "zero_coordinate_iqr" and all(
            key in saved and saved[key] is None for key in ("robust_scaled_covariance", "influence"))
        return {"passed": all(checks.values()), "checks": checks}

    scaled = [[value / factor for value in column] for column, factor in zip(shifted, iqr, strict=True)]
    checks["standardized_availability"] = saved.get("standardized_status") == "available"
    matrix = [[covariance_reference(x, y) for y in scaled] for x in scaled]
    checks["robust_scaled_covariance"] = matrix_matches(saved.get("robust_scaled_covariance"), matrix)

    means = [fsum(column) / count for column in scaled]
    first_scaled, second_scaled = ([value - mean for value in column] for column, mean in zip(scaled, means, strict=True))
    sum_a, sum_b = fsum(first_scaled), fsum(second_scaled)
    product = fsum(a * b for a, b in zip(first_scaled, second_scaled, strict=True))
    covariance = matrix[0][1]
    changes = []
    for index, (a, b) in enumerate(zip(first_scaled, second_scaled, strict=True)):
        if index % 256 == 0:
            check_cancelled(cancel)
        centered_product = product - a * b - (sum_a - a) * (sum_b - b) / (count - 1)
        changes.append(centered_product / (count - 2) - covariance)
    archive = saved.get("influence")
    index = archive.get("most_influential_pair_index") if isinstance(archive, dict) else None
    valid = type(index) is int and 0 <= index < count
    largest = max(map(abs, changes))
    checks["influence_uses_fixed_clipping_and_scaling"] = (
        valid and close(archive.get("change_in_cross_covariance"), changes[index])
        and close(abs(changes[index]), largest) and close(archive.get("maximum_absolute_change"), largest))
    return {"passed": all(checks.values()), "checks": checks}


def robust_covariance(first, second, cancel=None):
    check_cancelled(cancel)
    matrix = np.column_stack((first, second))
    count = len(matrix)
    cuts = np.quantile(matrix, QUANTILES, axis=0).T
    iqr = cuts[:, 3] - cuts[:, 1]
    limits_low, limits_high = cuts[:, 0], cuts[:, -1]
    counts = np.column_stack(((matrix < limits_low).sum(axis=0), (matrix > limits_high).sum(axis=0)))
    clipped = np.clip(matrix, limits_low, limits_high) - cuts[:, 2]
    result = {"sample_size": count, "percentiles": list(QUANTILES), "quantiles": cuts.tolist(), "iqr": iqr.tolist(),
              "clipped_per_coordinate": counts.tolist(), "winsorized_covariance": np.cov(clipped, rowvar=False).tolist(),
              "robust_scaled_covariance": None, "influence": None, "standardized_status": "zero_coordinate_iqr",
              "scope": "Marginal quantile clipping preserves the matched rows. Influence removes one pair from the "
                       "covariance while keeping the original clipping and scaling. Clip counts describe the statistic."}
    if np.all(iqr > 0.):
        scaled = clipped / iqr
        cov = np.cov(scaled, rowvar=False)
        centered = scaled - scaled.mean(axis=0)
        products = centered[:, 0] * centered[:, 1]
        # Compare leave-one-out covariance using the full mean and centered cross-products.
        change = (cov[0, 1] - count / (count - 1) * products) / (count - 2)
        index = int(np.argmax(np.abs(change)))
        result.update(standardized_status="available", robust_scaled_covariance=cov.tolist(),
                      influence={"most_influential_pair_index": index, "change_in_cross_covariance": float(change[index]),
                                 "maximum_absolute_change": float(abs(change[index]))})
    result["independent_reference"] = robust_reference(first, second, result, cancel)
    return result

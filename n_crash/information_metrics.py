"""Versioned information measures for the existing offline information study."""

from math import log, sqrt

import numpy as np
from scipy.spatial import cKDTree

from .research_control import check_cancelled


VERSION = 2
MAX_SAMPLE_ENTROPY_OBSERVATIONS = 2048
ENTROPY_RADIUS_SD = .2


def directed_kl(first, second):
    support = first > 0
    missing = int(np.count_nonzero(support & (second == 0)))
    if missing:
        return {"status": "positive_infinity", "bits": None, "unsupported_bins": missing}
    distance = float(first[support] @ np.log2(first[support] / second[support]))
    return {"status": "finite", "bits": max(0., distance), "unsupported_bins": 0}


def sample_entropy(values, cancel):
    result = {"observations": len(values), "maximum_observations": MAX_SAMPLE_ENTROPY_OBSERVATIONS,
              "dimension": 2, "radius_sd": ENTROPY_RADIUS_SD, "scale": "log_multiplier",
              "distance": "Chebyshev", "match_rule": "inclusive", "overlapping_templates_included": True,
              "self_matches_included": False}
    if len(values) > MAX_SAMPLE_ENTROPY_OBSERVATIONS:
        return dict(result, status="above_work_bound", tolerance=None, templates=None,
                    matches_m=None, matches_m_plus_one=None, nats=None)
    logged = np.log(values)
    tolerance = ENTROPY_RADIUS_SD * float((logged - logged[0]).std())
    templates = np.lib.stride_tricks.sliding_window_view(logged, 3)
    matches = []
    for dimension in (2, 3):
        check_cancelled(cancel)
        tree = cKDTree(templates[:, :dimension])
        # A self comparison counts each diagonal once and each distinct pair twice.
        matches.append((int(tree.count_neighbors(tree, tolerance, p=np.inf)) - len(templates)) // 2)
    if not matches[0]:
        status, estimate = "no_base_matches", None
    elif not matches[1]:
        status, estimate = "positive_infinity", None
    else:
        status, estimate = "finite", max(0., -log(matches[1] / matches[0]))
    return dict(result, status=status, tolerance=tolerance, templates=len(templates),
                matches_m=matches[0], matches_m_plus_one=matches[1], nats=estimate)


def extended_metrics(values, left, right, joint, mutual, first_half, second_half, cancel):
    scale = sqrt(left * right)
    normalized = {"status": "finite", "estimate": min(1., mutual / scale)} if scale else {
        "status": "zero_marginal_entropy", "estimate": None}
    return {
        "version": VERSION,
        "joint_entropy_bits": joint,
        "normalized_mutual_information": dict(normalized, denominator="geometric_mean_of_marginal_entropies"),
        "directed_kl": {"first_to_second": directed_kl(first_half, second_half),
                        "second_to_first": directed_kl(second_half, first_half)},
        "sample_entropy": sample_entropy(values, cancel),
        "scope": "Adjacent-bin information and chronological half-sample KL use the shared empirical quantile grid. "
                 "Finite-sample plug-in bias and the choice of bins can affect the estimates. KL uses no pseudocount. "
                 "Sample entropy matches two-point and three-point templates on the log multiplier using the same "
                 "starting positions. Gaps, overlap, tolerance and small match counts can affect interpretation.",
    }

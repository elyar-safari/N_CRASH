"""Check temporal provenance independently of estimator fitting."""

import hashlib
import hmac
import json
from operator import attrgetter

from .research_control import check_cancelled


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def record_digest(identifier, created, dataset, cutoff, version, config, output):
    return hashlib.sha256(canonical([identifier, created, dataset, cutoff, version, config, output]).encode()).hexdigest()


def intact_record(row):
    digest = row["digest"]
    if not isinstance(digest, str) or len(digest) != 64 or not digest.isascii():
        return False
    try:
        expected = record_digest(row["id"], row["created"], row["dataset_hash"], row["cutoff"],
                                 row["model_version"], row["config"], row["output"])
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(digest, expected)


def audit_feature_values(rows, matrix, feature_times, threshold, *, cancel=None):
    """Replay every cutoff in receipt order, independently of the feature builder's heap."""
    import numpy as np
    from .feature_reference import standard_row
    from .research_data import FEATURES

    if matrix.shape != (len(rows), len(FEATURES)) or len(feature_times) != len(rows):
        return ["The feature matrix does not match the registered input shape."]
    check_cancelled(cancel)
    by_receipt = sorted(rows, key=attrgetter("available"))
    end = 0
    block_size = 2048
    for start in range(0, len(rows), block_size):
        check_cancelled(cancel)
        stop = min(start + block_size, len(rows))
        expected = np.full((stop - start, len(FEATURES)), np.nan, dtype=np.float32)
        for index in range(start, stop):
            row = rows[index]
            while end < len(rows) and by_receipt[end].available < row.start:
                end += 1
            eligible = [prior for prior in by_receipt[max(0, end - 32):end]
                        if prior.session == row.session and row.start - prior.available <= 60_000_000]
            if feature_times[index] != (eligible[-1].available if eligible else None):
                return [f"Feature receipt could not be reproduced at chronological row {index + 1}."]
            expected[index - start] = standard_row(row.start, eligible, threshold)
        if not np.array_equal(expected, matrix[start:stop], equal_nan=True):
            for index in range(start, stop):
                if not np.array_equal(expected[index - start], matrix[index], equal_nan=True):
                    return [f"Registered features could not be reproduced at chronological row {index + 1}."]
    return []


def audit_training(rows, feature_times, partitions, *, feature_names, allowed_features, fit_dependencies,
                   matrix=None, threshold=None, cancel=None):
    problems = []
    if len(feature_times) != len(rows) or any(
        available is not None and available >= row.start for row, available in zip(rows, feature_times)
    ):
        problems.append("A feature was unavailable at the prediction cutoff.")
    if not set(feature_names) <= set(allowed_features):
        problems.append("A feature has unapproved provenance.")
    if any(row.start > row.crash or row.crash > row.available for row in rows):
        problems.append("A round has inconsistent timestamps.")
    if any(a.start >= b.start or a.crash >= b.start for a, b in zip(rows, rows[1:])):
        problems.append("Round boundaries overlap or are out of chronological order.")
    if len({row.identifier for row in rows}) != len(rows):
        problems.append("Duplicate round identifiers are present.")
    assigned = bytearray(len(rows))
    previous = None
    for name, indices in partitions.items():
        if (not len(indices) or min(indices) < 0 or max(indices) >= len(rows)
                or any(a >= b for a, b in zip(indices, indices[1:]))):
            problems.append(f"Invalid chronology for {name}.")
            continue
        overlap = False
        for index in indices:
            overlap |= bool(assigned[index])
            assigned[index] = 1
        if overlap:
            problems.append(f"Observations overlap in {name}.")
        if previous is not None and max(rows[index].available for index in previous) >= rows[indices[0]].start:
            problems.append(f"An earlier partition uses an outcome unavailable at the start of {name}.")
        previous = indices
    permitted = {"model": {"train"}, "selection": {"train", "validation"},
                 "calibration": {"train", "validation", "calibration"}}
    if set(fit_dependencies) != set(permitted) or any(
        not set(fit_dependencies.get(key, ())) <= allowed for key, allowed in permitted.items()
    ):
        problems.append("A fitting step has access to a prohibited partition.")
    checks = ["event availability", "feature provenance", "chronology", "duplicates",
              "partition overlap", "outcome purge", "fit partition access"]
    if matrix is not None and not problems:
        checks.append("complete reconstruction at cutoff")
        problems.extend(audit_feature_values(rows, matrix, feature_times, threshold, cancel=cancel))
    return {"passed": not problems, "issues": problems, "checks": checks}

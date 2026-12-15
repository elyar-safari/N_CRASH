"""Read-only, reproducible diagnostics for a pinned Formula Comparison view."""

from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
import json
from math import isclose

import numpy as np
from scipy.stats import binomtest

from .datasets import research_cutoff
from .formula_performance import valid_point
from .istanbul import istanbul
from .model_provenance import state_digest
from .point_tolerance import EPSILON, RANGES, matched_replay, sensitivity
from .research import decode_run
from .storage import connect


LEGACY_VERSION = "matched-comparison-1"
VERSION = "matched-comparison-2"
BOOTSTRAP_DRAWS = 999
BOOTSTRAP_SEED = 1425


def residual_histograms(formulas):
    extrema = [value for form in formulas.values() for value in (min(form["residuals"]), max(form["residuals"]))]
    low, high = min(extrema), max(extrema)
    edges = sorted({(1 - fraction) * low + fraction * high for fraction in np.linspace(0., 1., 33)})
    if len(edges) == 1:
        edges *= 2
    counts = {}
    for key, formula in formulas.items():
        values = formula["residuals"]
        counts[key] = np.histogram(values, bins=edges)[0].tolist()
        expected = [0] * (len(edges) - 1)
        for value in values:
            expected[min(bisect_right(edges, value) - 1, len(expected) - 1)] += 1
        if counts[key] != expected or sum(counts[key]) != len(values):
            raise ValueError("Residual histogram failed its independent bin count.")
    return {"edges": edges, "counts": counts,
            "rule": "Signed estimate minus actual in multiplier units. Left-closed bins include the final right edge."}


def paired_intervals(indices, observations, formulas, reference):
    width = max(2, round(len(indices) ** (1 / 3)))
    # Keep each block inside one contiguous portion of the displayed archive.
    boundaries = [0]
    for position, (left, right) in enumerate(zip(indices, indices[1:]), 1):
        if (right != left + 1 or observations[left].get("session_id") != observations[right].get("session_id")
                or position - boundaries[-1] == width):
            boundaries.append(position)
    sizes = np.diff([*boundaries, len(indices)])
    result = {"reference": reference, "block_width": width, "block_count": len(boundaries),
              "draws": BOOTSTRAP_DRAWS, "seed": BOOTSTRAP_SEED, "comparisons": {},
              "session_boundaries_recorded": all(observations[index].get("session_id") is not None for index in indices),
              "assumption": "Approximate paired percentile intervals. Contiguous blocks are treated as exchangeable. "
                            "The method does not establish independence or prospective performance."}
    if len(boundaries) < 4:
        return {**result, "unavailable": "Paired intervals require at least four matched blocks."}
    if len(formulas) < 2:
        return {**result, "unavailable": "Select at least two formulas for paired intervals."}
    baseline = np.abs(formulas[reference]["residuals"])
    alternatives = [(key, np.abs(item["residuals"]) - baseline) for key, item in formulas.items() if key != reference]
    totals = np.array([np.add.reduceat(delta, boundaries) for _, delta in alternatives])
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    samples = []
    for start in range(0, BOOTSTRAP_DRAWS, 64):
        draws = rng.integers(len(sizes), size=(min(64, BOOTSTRAP_DRAWS - start), len(sizes)))
        frequencies = np.array([np.bincount(row, minlength=len(sizes)) for row in draws])
        samples.append((frequencies @ totals.T) / (frequencies @ sizes)[:, None])
    bounds = np.quantile(np.vstack(samples), [.025, .975], axis=0).T
    for (key, delta), interval in zip(alternatives, bounds, strict=True):
        low, high = delta.min(), delta.max()
        tolerance = EPSILON * max(1., abs(low), abs(high))
        if not low - tolerance <= interval[0] <= interval[1] <= high + tolerance:
            raise ValueError("Paired uncertainty exceeded the observed loss-difference bounds.")
        result["comparisons"][key] = {"mae_difference": float(delta.mean()), "interval_95": interval.tolist()}
    return result


def historical_slices(observations, matched, cohort, keys, unit, limit):
    selected = {row[0]: row for row in cohort}
    eligible_match = set(matched)
    groups = {"date": defaultdict(list), "multiplier": defaultdict(list)}
    range_labels = [f"{low:g}–{high:g}×" if np.isfinite(high) else f"{low:g}× and above" for low, high in RANGES]
    for index, observation in enumerate(observations):
        try:
            date = istanbul(observation["started"]).date().isoformat()
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            date = "Date unavailable"
        actual = observation.get("actual")
        multiplier = "Multiplier unavailable"
        if valid_point(actual):
            multiplier = next(label for (lower, upper), label in zip(RANGES, range_labels, strict=True)
                              if lower <= actual < upper)
        groups["date"][date].append(index)
        groups["multiplier"][multiplier].append(index)

    result = {}
    threshold = limit + EPSILON if limit else 0.
    for dimension, group in groups.items():
        rows = []
        labels = (sorted(group) if dimension == "date" else
                  [label for label in (*range_labels, "Multiplier unavailable") if label in group])
        for label in labels:
            members = group[label]
            included = [selected[index] for index in members if index in selected]
            unmatched = [index for index in members if index not in eligible_match]
            invalid = sum(not valid_point(observations[index].get("actual")) for index in unmatched)
            counts = []
            for offset in range(len(keys)):
                errors = [abs(row[4][offset] - row[3]) for row in included]
                if unit == "relative":
                    errors = [error * 100. / row[3] for error, row in zip(errors, included, strict=True)]
                hits = sum(error <= threshold for error in errors)
                interval = binomtest(hits, len(included)).proportion_ci(method="wilson") if included else None
                counts.append({"within": hits, "coverage": hits / len(included) if included else None,
                               "wilson_95": [interval.low, interval.high] if interval else None})
            rows.append({"label": label, "archived_rows": len(members), "matched_rows": len(included),
                         "selected_indices": [row[0] for row in included],
                         "cohort_sha256": state_digest([keys, included]) if included else None,
                         "exclusions": {"invalid_outcome": invalid, "missing_matched_forecast": len(unmatched) - invalid,
                                        "outside_view": len(members) - len(unmatched) - len(included)},
                         "formulas": dict(zip(keys, counts, strict=True))})
        result[dimension] = rows
    return result


def build_receipt(path, identifier, indices, keys, reference, *, unit, limit, version=VERSION):
    if version not in (LEGACY_VERSION, VERSION):
        raise ValueError("The diagnostics receipt version is unsupported.")
    with closing(connect(path, read_only=True)) as database:
        database.execute("BEGIN")
        if version == VERSION:
            header = database.execute("SELECT cutoff FROM research_runs WHERE id=?", (identifier,)).fetchone()
            if header is not None:
                research_cutoff(header["cutoff"])
        row = database.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone()
        archive = decode_run(row)
        if archive is None or archive.get("status") != "completed":
            raise ValueError("Open a completed immutable replay first.")
    if "holdout_observations" not in archive:
        from .formula_lab import with_comparison_observations

        archive = with_comparison_observations(path, archive)
    return verified_archive_receipt(archive, identifier, row["digest"], indices, keys, reference, unit=unit,
                                    limit=limit, version=version)


def build_registry_receipt(research, identifier, indices, keys, reference, *, unit, limit):
    from .experiments import read
    from .registry_eval import METHOD

    saved = read(research, identifier)
    if saved["experiment"]["method"] != METHOD or not saved["result"]:
        raise ValueError("Open a completed Formula Registry evaluation.")
    archive = saved["result"]["calculation"]["findings"]["comparisons"].get("multiplier")
    if archive is None:
        raise ValueError("These residual diagnostics require multiplier estimates.")
    research_cutoff(archive["dataset"]["cutoff"])
    return verified_archive_receipt(archive, identifier, saved["result_sha256"], indices, keys, reference, unit=unit,
                                    limit=limit, version=VERSION, source_kind="formula_registry")


def verified_archive_receipt(archive, identifier, record_digest, indices, keys, reference, *, unit, limit, version,
                             source_kind=None):
    if not indices or any(type(index) is not int for index in indices) or list(indices) != sorted(set(indices)):
        raise ValueError("The selected matched indices must be in unique archive order.")
    matched, forecasts = matched_replay(archive)
    if (not set(indices) <= set(matched) or not keys or len(set(keys)) != len(keys)
            or not set(keys) <= forecasts.keys() or reference not in keys):
        raise ValueError("The selected formulas or rounds no longer match the archived replay.")
    observations = archive["holdout_observations"]
    actual = [observations[index]["actual"] for index in indices]
    traces = {key: [forecasts[key][index] for index in indices] for key in keys}
    diagnostics = sensitivity(actual, traces, unit=unit, limit=limit)
    for key, formula in diagnostics["formulas"].items():
        for coverage in formula["coverage"]:
            threshold = coverage["tolerance"]
            errors = (abs(estimate - value) if unit == "absolute" else abs(estimate - value) * 100. / value
                      for estimate, value in zip(traces[key], actual, strict=True))
            hits = sum(error <= (threshold + EPSILON if threshold else 0.) for error in errors)
            expected = binomtest(hits, len(actual)).proportion_ci(method="wilson")
            if coverage["within"] != hits or not all(
                    isclose(a, b, abs_tol=.00001) for a, b in zip(coverage["wilson_95"], expected, strict=True)):
                raise ValueError("Pointwise coverage failed its independent numerical check.")
    candidates = {row["id"]: row for row in archive["candidates"]}
    cohort = [[index, observations[index]["round_id"], observations[index].get("started"), value,
               [traces[key][offset] for key in keys]] for offset, (index, value) in enumerate(zip(indices, actual, strict=True))]
    result = {
        "version": version, "source_run": identifier, "source_record_sha256": record_digest,
        "dataset_sha256": archive["dataset"]["sha256"], "research_cutoff": archive["dataset"]["cutoff"],
        "selected_indices": list(indices), "selected_round_ids": [entry[1] for entry in cohort],
        "cohort_sha256": state_digest([keys, cohort]), "formula_ids": list(keys), "reference": reference,
        "names": {key: candidates[key].get("method") or key for key in keys},
        "source_scope": ("Synthetic fixture" if archive.get("synthetic") else "Stored historical replay"), "limit": limit,
        **diagnostics,
        "histogram": residual_histograms(diagnostics["formulas"]),
        "paired_uncertainty": paired_intervals(indices, observations, diagnostics["formulas"], reference),
        "verification": {"source_record": "Checksum verified", "matched_cohort": "Verified in archive order",
                         "histogram": "Independent bin counts reconciled",
                         "pointwise_coverage": "Counts and SciPy Wilson reference agree within 0.00001",
                         "paired_uncertainty": "Seeded historical resampling with observed-range checks"},
    }
    if source_kind:
        result.update(source_kind=source_kind, source_scope="Frozen Formula Registry evaluation")
    if version == VERSION:
        slices = historical_slices(observations, matched, cohort, keys, unit, limit)
        for groups in slices.values():
            if (sum(group["archived_rows"] for group in groups) != len(observations)
                    or sorted(index for group in groups for index in group["selected_indices"]) != list(indices)):
                raise ValueError("Historical slice identities did not partition the archived observations.")
            for key in keys:
                total_hits = next(point["within"] for point in diagnostics["formulas"][key]["coverage"]
                                  if point["tolerance"] == limit)
                if sum(group["formulas"][key]["within"] for group in groups) != total_hits:
                    raise ValueError("Historical slice coverage did not reconcile with the matched archive.")
        result["historical_coverage"] = slices
    return {**result, "receipt_sha256": state_digest(result)}


def export_receipt(path, target, receipt, *, research=None):
    parameters = (receipt["source_run"], receipt["selected_indices"], receipt["formula_ids"], receipt["reference"])
    options = {"unit": receipt["unit"], "limit": receipt["limit"]}
    if receipt.get("source_kind") == "formula_registry":
        if research is None:
            raise ValueError("The Formula Registry research archive is required.")
        replay = build_registry_receipt(research, *parameters, **options)
    else:
        replay = build_receipt(path, *parameters, version=receipt["version"], **options)
    if replay != receipt:
        raise ValueError("The diagnostics did not reproduce from the pinned immutable source.")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2, ensure_ascii=False, allow_nan=False)

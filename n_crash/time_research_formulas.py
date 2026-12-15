"""Time slices of archived Formula Laboratory holdout scores."""

from collections import defaultdict
from contextlib import closing
from math import fsum, sqrt
from zoneinfo import ZoneInfo

from .datasets import DEVELOPMENT_END
from .forecast_records import RESEARCH_VERSIONS, training_provenance
from .formula_performance import valid_point
from .model_provenance import state_digest
from .point_tolerance import replay_points
from .research import decode_run
from .research_control import check_cancelled
from .research_data import microseconds
from .storage import connect
from .time_research import STOP, local_time


PARTITIONS = ("train", "validation", "calibration", "holdout")


def archives(path):
    placeholders = ",".join("?" for _ in RESEARCH_VERSIONS)
    with closing(connect(path, read_only=True)) as db:
        return [dict(row) for row in db.execute(
            f"""SELECT id,created,model_version FROM research_runs
                WHERE model_version IN ({placeholders}) AND cutoff<=? ORDER BY created DESC,id""",
            (*RESEARCH_VERSIONS, DEVELOPMENT_END))]


def chronological_bounds(partitions, cutoff):
    bounds = {}
    for name in PARTITIONS:
        part = partitions.get(name, {})
        if not part.get("rows") or not part.get("first") or not part.get("last"):
            raise ValueError(f"The archived {name} partition has no complete time bounds.")
        first, last = microseconds(part["first"]), microseconds(part["last"])
        if not first <= last < cutoff or (bounds and first <= bounds[PARTITIONS[len(bounds) - 1]][1]):
            raise ValueError("Archived training, validation, calibration and holdout bounds must be disjoint and chronological.")
        bounds[name] = first, last
    return bounds


def open_holdout(path, identifier, canonical, cancel):
    with closing(connect(path, read_only=True)) as db:
        row = db.execute("SELECT * FROM research_runs WHERE id=?", (identifier,)).fetchone()
        if row is None or row["model_version"] not in RESEARCH_VERSIONS or microseconds(row["cutoff"]) > STOP:
            raise ValueError("This archive is outside the permitted Formula Laboratory development catalog.")
        record = decode_run(row)
        digest = row["digest"]
    dataset = record.get("dataset", {})
    if (record.get("status") != "completed" or record.get("holdout_opened") is not True
            or dataset.get("source") != "verified passive live capture replay"
            or dataset.get("cutoff_exclusive") is not True or dataset.get("cutoff") != row["cutoff"]
            or dataset.get("sha256") != row["dataset_hash"]):
        raise ValueError("This archive has no completed, protected live-capture replay.")
    proof = training_provenance(record)
    bounds = chronological_bounds(record.get("partitions", {}), microseconds(row["cutoff"]))
    observed = record.get("holdout_observations", ())
    ids = tuple(item["round_id"] for item in observed)
    if (len(ids) != record["partitions"]["holdout"]["rows"] or len(set(ids)) != len(ids)
            or ids != tuple(record.get("holdout_round_ids", ()))):
        raise ValueError("Saved holdout identifiers, row count or order are inconsistent.")
    matched = []
    first, last = bounds["holdout"]
    for index, item in enumerate(observed):
        if index % 256 == 0:
            check_cancelled(cancel)
        original = canonical.get(item["round_id"])
        stamp = microseconds(item["started"])
        if (not first <= stamp <= last or (matched and stamp <= matched[-1].start)
                or original is None or original.start != stamp or original.multiplier != item["actual"]
                or original.available >= microseconds(row["cutoff"])):
            raise ValueError("An archived holdout observation no longer agrees with protected canonical capture.")
        matched.append(original)
    if (matched[0].start, matched[-1].start) != (first, last):
        raise ValueError("The archived holdout observations do not match the saved holdout bounds.")
    baseline = record.get("baseline", {}).get("holdout", {}).get("point")
    if not valid_point(baseline):
        raise ValueError("This archive has no frozen historical point baseline.")
    points = {}
    names = {}
    for item in record.get("candidates", ()):
        check_cancelled(cancel)
        values = replay_points(item, len(matched))
        if values and any(value is not None for value in values):
            key = item["id"]
            points[key] = values
            names[key] = f"{item.get('method', key)} · {key[:8]}"
    metadata = {"archive": identifier, "archive_sha256": digest, "dataset_sha256": dataset["sha256"],
                "cutoff": row["cutoff"], "partitions": record["partitions"], "training_provenance": proof,
                "baseline": "Frozen Formula Laboratory training median, used solely as a historical scoring reference.",
                "candidates": names, "original_holdout_count": len(matched)}
    return metadata, matched, points, baseline


def score_holdout(archive, query, selected, cancel):
    metadata, observed, points, baseline = archive
    if not selected or len(selected) != len(set(selected)) or set(selected) - points.keys():
        raise ValueError("Select one or more formulas from the current archive.")
    zone = ZoneInfo(query.zone)
    slices = defaultdict(list)
    in_window = 0
    for index, row in enumerate(observed):
        if index % 256 == 0:
            check_cancelled(cancel)
        local = local_time(row.start, zone)
        if not query.includes(local):
            continue
        in_window += 1
        if any(points[key][index] is None for key in selected):
            continue
        slices["all", "Matched holdout"].append(index)
        for dimension, name in query.keys(local, row.start, timeline=False):
            if dimension in ("date", "hour", "minute", "clock", "weekday", "period"):
                slices[dimension, name].append(index)
    results = []
    for (dimension, name), indices in slices.items():
        check_cancelled(cancel)
        actual = [observed[index].multiplier for index in indices]
        baseline_mae = fsum(abs(val - baseline) for val in actual) / len(indices)
        digest = state_digest([observed[index].identifier for index in indices])
        for key in selected:
            errors = [points[key][index] - val for index, val in zip(indices, actual, strict=True)]
            mae = fsum(map(abs, errors)) / len(errors)
            results.append({"dimension": dimension, "window": name, "formula": metadata["candidates"][key],
                            "formula_id": key, "n": len(errors), "holdout_ids_sha256": digest, "mae": mae,
                            "rmse": sqrt(fsum(error * error for error in errors) / len(errors)),
                            "baseline_mae": baseline_mae, "mae_minus_baseline": mae - baseline_mae,
                            "below_minimum": len(errors) < query.minimum})
    return {**metadata, "window_holdout_count": in_window, "matched_count": len(slices["all", "Matched holdout"]),
            "selected_formulas": list(selected), "results": results,
            "limitations": "Window scores describe the archived chronological holdout. Subgroup inspection is exploratory. "
                           "No refitting or formula promotion is performed."}


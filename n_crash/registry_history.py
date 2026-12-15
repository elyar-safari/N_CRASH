"""Read matched historical evidence without modifying a study or its archived fits."""

from collections import Counter
from math import fsum, isfinite, log, sqrt

from . import experiments
from .istanbul import istanbul
from .model_provenance import state_digest
from .registry_eval import METHOD
from .v4_verification import receipt


METRICS = {"multiplier": ("MAE", "RMSE"), "probability": ("Brier", "Log loss")}


def jobs(path):
    return [row for row in experiments.jobs(path)
            if row["method"] == METHOD and row["state"] in ("completed", "verified", "rejected", "archived")]


def open_study(path, identifier):
    archive = experiments.read(path, identifier)
    if archive["experiment"]["method"] != METHOD or not archive["result"]:
        raise ValueError("Choose an archived Formula Registry evaluation.")
    verification = receipt(path, identifier)
    if verification and verification["result_sha256"] != archive["result_sha256"]:
        raise ValueError("The verification checksum does not match the archived evaluation.")
    return archive, verification


def groups(archive):
    return archive["result"]["calculation"]["findings"]["comparisons"]


def verification_status(verification):
    if verification is None:
        return "Unverified"
    return "Reproducible" if verification["passed"] else "Verification rejected"


def candidate_status(row, verification):
    status = verification_status(verification)
    return "Scientifically validated" if status == "Reproducible" and row.get("status") == "Validated" else status


def eligible(estimate, domain):
    return estimate is not None and isfinite(estimate) and (
        0. <= estimate <= 1. if domain == "probability" else estimate >= 1.)


def ranking(archive, verification, domain, metric, *, version=None, group=None, start=None, end=None,
            status=None, dataset=None):
    if metric not in METRICS.get(domain, ()) or (start and end and start > end):
        raise ValueError("Choose a compatible metric and an ordered Istanbul date range.")
    study = groups(archive).get(domain)
    if study is None:
        raise ValueError("The selected study does not contain this output domain.")
    population = study["holdout_observations"]
    rows = [row for row in study["candidates"] if (version is None or str(row["formula_version"]) == version)
            and (group is None or group in row.get("feature_groups", ()))
            and (status is None or candidate_status(row, verification) == status)
            and (dataset is None or study["dataset"]["id"] == dataset)
            and "point_estimates" in row.get("holdout", {})]
    selected = []
    for index, item in enumerate(population):
        date = istanbul(item["started"]).date()
        if ((start is None or start <= date) and (end is None or date <= end) and rows
                and all(eligible(row["holdout"]["point_estimates"][index], domain) for row in rows)):
            selected.append(index)
    scores = []
    for row in rows:
        pred = row["holdout"]["point_estimates"]
        y = [population[index]["actual"] for index in selected]
        points = [pred[index] for index in selected]
        if not points:
            continue
        if metric == "MAE":
            answer = fsum(abs(a - b) for a, b in zip(points, y, strict=True)) / len(y)
        elif metric == "Log loss":
            limited = [min(1 - 1e-8, max(1e-8, p)) for p in points]
            answer = fsum(-log(p if a else 1 - p) for p, a in zip(limited, y, strict=True)) / len(y)
        else:
            mean = fsum((a - b) ** 2 for a, b in zip(points, y, strict=True)) / len(y)
            answer = sqrt(mean) if metric == "RMSE" else mean
        scores.append({"id": row["id"], "name": row["method"], "version": row["formula_version"],
                       "groups": row.get("feature_groups", ()), "metric": answer,
                       "verification": candidate_status(row, verification)})
    identities = [population[index] for index in selected]
    return {"scores": sorted(scores, key=lambda row: (row["metric"], row["id"])), "dataset": study["dataset"]["id"],
            "metric": metric, "result_sha256": archive["result_sha256"], "output_domain": domain,
            "comparison_sha256": state_digest([identities, domain, study.get("threshold")]),
            "rows": len(selected), "total_holdout": len(population)}


def formula_errors(archive, historical, formula):
    study = groups(archive).get("multiplier")
    if not study:
        raise ValueError("Choose a study containing point multiplier estimates.")
    candidates = {row["id"]: row for row in study["candidates"] if "point_estimates" in row.get("holdout", {})}
    if formula not in candidates:
        raise ValueError("Choose a candidate with archived point estimates.")
    timings = study["holdout_observations"]
    estimates = candidates[formula]["holdout"]["point_estimates"]
    lookup = {}
    counts = Counter((row["round_id"], row["started"]) for row in historical)
    archived_counts = Counter((row["round_id"], row["started"]) for row in timings)
    for item, value in zip(timings, estimates, strict=True):
        key = item["round_id"], item["started"]
        supplied = item.get("session_id")
        if eligible(value, "multiplier") and (supplied is not None or counts[key] == archived_counts[key] == 1):
            lookup[supplied, *key] = (value, item["actual"])
    points = []
    for row in historical:
        key = row["round_id"], row["started"]
        matched = lookup.get((row["session_id"], *key)) or lookup.get((None, *key))
        if matched is None or row["multiplier"] != matched[1]:
            continue
        prediction, actual = matched
        points.append(dict(row, estimate=prediction, signed_error=prediction - actual,
                           absolute_error=abs(prediction - actual)))
    return {"result_sha256": archive["result_sha256"], "dataset": study["dataset"]["id"],
            "formula": formula, "archived_holdout_rows": len(timings), "historical_rows": len(historical),
            "matched_rows": len(points), "rows": points}

"""Classify historical evidence independently of estimator training."""

from datetime import datetime


STABILITY_CHECKS = ("early_holdout", "late_holdout", "noisy_features", "missing_features", "replayed_capture_faults")


def _passes(test):
    return bool(test and test.get("holm_p", 1) < .05 and test.get("interval")
                and test["interval"]["lower"] > 0)


def classify(report, replication=None):
    if not report.get("audit", {}).get("passed"):
        return "Data leakage detected" if report.get("audit", {}).get("issues") else "Insufficient evidence"
    scores = report.get("evidence", {})
    combined = scores.get("combined")
    if not combined or not combined.get("interval"):
        return "Insufficient evidence"
    if not _passes(combined):
        if report["validation_gain"] > 0 and combined["brier_improvement"] < 0:
            return "Potentially overfitted"
        return "Statistically insignificant"
    coverage_ok = report.get("uncertainty_check", {}).get("coverage_compatible")
    stable = all(scores.get(name, {}).get("brier_improvement", 0) > 0 for name in STABILITY_CHECKS)
    if not stable:
        return "Potentially overfitted"
    if can_replicate(report, replication) and coverage_ok and replication["uncertainty_check"]["coverage_compatible"]:
        return "Reproducible historical statistical relationship"
    return "Requires further independent validation"


def can_replicate(report, replicate):
    if not replicate or not replicate.get("audit", {}).get("passed"):
        return False
    for key in ("model_id", "protocol_sha256"):
        if not report.get(key) or report[key] != replicate.get(key):
            return False
    left, right = report.get("dataset", {}), replicate.get("dataset", {})
    if not left.get("range_us") or not right.get("range_us") or left.get("sha256") == right.get("sha256"):
        return False
    # Both complete input periods must be disjoint. Repeated scoring on a new cutoff
    # of the same observations is a comparison, never a replication.
    a, b = left["range_us"], right["range_us"]
    if not (a[1] < b[0] or b[1] < a[0]):
        return False
    evidence = replicate.get("evidence", {})
    return (_passes(evidence.get("combined")) and all(
        evidence.get(name, {}).get("brier_improvement", 0) > 0
        for name in STABILITY_CHECKS
    ) and bool(replicate.get("uncertainty_check", {}).get("coverage_compatible")))


def compare_reports(left, right):
    keys = ("id", "created", "version", "dataset", "classification", "artifact_sha256", "model_id", "protocol_sha256")
    summaries = [{**{key: run.get(key) for key in keys if key in run},
                  "combined": run.get("evidence", {}).get("combined")}
                 for run in (left, right)]
    first, second = sorted((left, right), key=lambda entry: datetime.fromisoformat(entry["created"]))
    independent = can_replicate(first, second)
    return {"experiments": summaries, "eligible_independent_replication": independent,
            "finding": classify(first, second) if independent else None}

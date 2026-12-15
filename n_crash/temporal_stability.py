"""History and fresh replay for immutable temporal experiments."""

from contextlib import closing
import json

from . import experiments
from .storage import connect
from .temporal_research import METHOD, VERSION
from .v4_verification import receipt


def rerun(path, identifier):
    saved = experiments.read(path, identifier)
    job = saved["experiment"]
    if job["method"] != METHOD or not saved["result"] or saved["result"]["calculation"]["version"] != VERSION:
        raise ValueError("Choose a completed temporal study of the available method version.")
    new = experiments.create(path, ("Replay " + job["name"])[:120], METHOD, dataset=job["dataset"],
                             config=experiments.Configuration(**json.loads(job["config"])))
    experiments.request(path, new, "queued")
    return new


def pattern_history(path, pattern):
    with closing(connect(path, read_only=True)) as db:
        found = db.execute("""SELECT e.id, r.created FROM v4_experiments e JOIN v4_experiment_results r ON e.id=r.experiment
            WHERE e.method=? AND EXISTS (
                SELECT 1 FROM json_each(r.payload,'$.calculation.findings.patterns') p
                WHERE json_extract(p.value,'$.id')=?)
            ORDER BY json_extract(r.payload,'$.calculation.findings.partitions.holdout.end_exclusive'), r.created, e.id""",
                           (METHOD, pattern)).fetchall()
    history = []
    independent_reference = None
    reference_effect = None
    reference_sessions = set()
    for match in found:
        saved = experiments.read(path, match["id"])
        result = saved["result"]
        get = result["calculation"]["findings"]
        entry = next(item for item in get["patterns"] if item["id"] == pattern)
        proof = receipt(path, match["id"])
        verified = bool(proof and proof["passed"] and proof["result_sha256"] == saved["result_sha256"])
        scope = get["partitions"]
        start, end = scope["discovery"]["start"], scope["holdout"]["end_exclusive"]
        status = entry["status"]
        sessions = {session for quality in get["sequences"]["partitions"].values() for session in quality["session_counts"]}
        independent = (independent_reference is not None and start >= independent_reference
                       and sessions.isdisjoint(reference_sessions))
        current_inference = entry["holdout"]["inference"]
        effect = current_inference.get("effect")
        if verified and reference_effect is not None and independent and effect is not None:
            same_direction = effect * reference_effect > 0
            if status == "Temporarily supported" and same_direction:
                status = "Independently validated"
                independent_reference, reference_effect, reference_sessions = end, effect, sessions
            elif effect * reference_effect < 0 and current_inference.get("holm_p", 1.) < result["configuration"]["temporal_study"]["alpha"]:
                status = "No longer supported"
            elif status != "Insufficient data":
                status = "Weakened"
        elif verified and status == "Temporarily supported" and effect is not None and independent_reference is None:
            independent_reference, reference_effect, reference_sessions = end, effect, sessions
        history.append({"experiment": match["id"], "result_sha256": saved["result_sha256"], "archived_at": match["created"],
                        "discovery_date": entry["discovery"]["first_observed_date"], "period_start": start, "period_end": end,
                        "dataset_sha256": result["dataset"]["fingerprint"], "discovery_n": entry["discovery"]["n"],
                        "validation_n": entry["validation"]["n"], "holdout_n": entry["holdout"]["n"],
                        "holdout_effect": entry["holdout"]["effect"],
                        "holdout_holm_p": entry["holdout"]["inference"].get("holm_p"),
                        "independently_replayed": verified, "separate_from_prior_support": independent, "status": status})
    return history


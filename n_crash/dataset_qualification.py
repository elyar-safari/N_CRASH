"""Versioned read-only qualification of immutable development snapshots."""

from collections import defaultdict
from statistics import median

from .datasets import DEVELOPMENT_END, load_dataset
from .historical_regimes import METHOD as REGIME, MINIMUM, MIN_COVERAGE, MIN_PAIRS, collection
from .model_provenance import state_digest
from .regime_quality import collection_evidence
from .regime_references import rank_runs
from .research_data import utc_text


VERSION = "dataset-quality-qualification-1"
LIMITATIONS = (
    "Capture completeness and the number of missing rounds are unknown.",
    "Provider identifiers link observations. Their arithmetic does not establish elapsed or missing rounds.",
    "The registered regime rule uses adjacent identifiers, observed timing and the same capture session. "
    "These checks document the retained stream. Historical exchangeability and selection effects remain assumptions.",
    "A local receipt establishes when the collector observed the message. Provider clock accuracy is unverified.",
)


def qualify(research, identifier, *, comparison=None):
    manifest, rows = load_dataset(research, identifier)
    counts = manifest.get("quality")
    excluded = manifest.get("excluded")
    if counts is not None and excluded is not None:
        if counts.get("verified") != len(rows) or sum(counts.values()) != len(rows) + sum(excluded.values()):
            raise ValueError("Frozen observation dispositions do not reconcile with the manifest.")
    streams = defaultdict(list)
    for row in rows:
        streams[row.session].append(row)
    runs, diagnostics = collection(rows)
    reference, gaps, steps = rank_runs(rows)
    if (runs != reference or gaps != diagnostics["long_or_overlapping_intervals"]
            or steps != diagnostics["provider_identifier_discontinuities"]):
        raise ValueError("Independent reconstruction disagrees with retained continuity evidence.")
    lag = [(row.available - row.crash) / 1e6 for row in rows]
    receipts = manifest.get("original_ingress") == "recorded"
    report = {
        "version": VERSION,
        "snapshot": {"id": identifier, "manifest_version": manifest["version"], "fingerprint": manifest["fingerprint"],
                     "exclusive_cutoff": manifest["research_cutoff"], "eligibility": manifest.get("eligibility"),
                     "recorded_quality_rules": manifest.get("provenance", {}).get("quality_rules")},
        "observations": {"valid_completed": len(rows), "exclusions": excluded, "dispositions": counts,
                         "scoped_source_records": sum(counts.values()) if counts is not None else None},
        "timestamps": {"retained_provider_starts": len(rows), "retained_provider_completions": len(rows),
                       "retained_local_receipts": len(rows), "original_receipt_links": len(rows) if receipts else None,
                       "receipt_lag_median_seconds": median(lag), "receipt_lag_maximum_seconds": max(lag),
                       "receipt_order_reversals": sum(a.available > b.available for stream in streams.values()
                                                      for a, b in zip(stream, stream[1:]))},
        "coverage": {"capture_completeness": "unknown", "missing_round_count": None,
                     "counting_rule": "Same-session retained adjacency under the registered design",
                     "sessions": [{"session": session, "observed_first_start": utc_text(stream[0].start),
                                   "observed_last_completion": utc_text(stream[-1].crash),
                                   "observed_last_receipt": utc_text(max(row.available for row in stream)),
                                   "retained_completed": len(stream), "documented_runs": len(runs[session]),
                                   "longest_documented_run": max(map(len, runs[session]))}
                                  for session, stream in sorted(streams.items())],
                     "identifier_discontinuities": steps, "timing_discontinuities": gaps},
        "verification": {"status": "independently_reconstructed", "frozen_manifest_and_chronology": True,
                         "retained_stream_continuity": True, "frozen_exclusions_reconciled": counts is not None and excluded is not None,
                         "original_receipt_links_verified": receipts,
                         "source_scope": "Frozen observations and their stored evidence. Excluded raw records are outside this snapshot."},
        "qualification": comparison_status(research, identifier, comparison, receipts),
        "limitations": list(LIMITATIONS),
    }
    return {**report, "qualification_sha256": state_digest(report)}


def comparison_status(research, identifier, comparison, receipts):
    if comparison is None:
        return {"status": "descriptive_only", "reason": "Open an independently verified registered comparison to assess its inference requirements."}
    from .experiments import read
    from .v4_verification import receipt

    archive = read(research, comparison)
    job = archive["experiment"]
    if job["dataset"] != identifier or job["method"] != REGIME or not archive["result"]:
        raise ValueError("Select a historical regime comparison on this frozen dataset.")
    evidence = collection_evidence(research, archive)
    verified = receipt(research, job["id"]) or {}
    checks = verified.get("checks", {})
    reconstructed = (verified.get("passed") is True and verified.get("development_cutoff") == DEVELOPMENT_END
                     and verified.get("result_sha256") == archive["result_sha256"]
                     and all(checks.get(key) is True for key in ("dataset_identity", "configuration_identity",
                                                                  "exclusive_observation_cutoff", "historical_regime_references")))
    size = evidence["registered_block_size"]
    pairs = evidence["matched_complete_pairs"][str(size)]
    counts = [window["count"] for window in evidence["windows"]]
    covered = [pairs * size / count if count else 0. for count in counts]
    intact = all(not (window["identifier_discontinuities"] or window["long_or_overlapping_intervals"]
                      or window["unfinished_at_window_end"]) for window in evidence["windows"])
    inference = evidence["inference"]
    reason = inference["reason"]
    status = "descriptive_only"
    if not reconstructed:
        reason = "The comparison has no passing independent receipt for this result. " + reason
    elif not receipts:
        reason = "Original receipt links are unavailable in this legacy snapshot. " + reason
    elif not evidence["shared_sessions"]:
        reason = "The selected windows contain incompatible capture sessions."
    elif inference["status"] == "synthetic_control_warning":
        reason = "The registered synthetic controls did not support inference for this configuration."
    elif (intact and min(counts) >= MINIMUM and pairs >= MIN_PAIRS and min(covered) >= MIN_COVERAGE
          and inference["status"] in ("supported_under_assumptions", "insufficient_evidence")):
        status = "eligible_under_declared_assumptions"
    return {"status": status, "reason": reason, "registered_method": REGIME, "comparison_id": job["id"],
            "result_sha256": archive["result_sha256"], "independent_comparison_receipt": bool(reconstructed),
            "verification_sha256": verified.get("verification_sha256") if reconstructed else None,
            "window_counts": counts, "shared_capture_sessions": evidence["shared_sessions"],
            "registered_block_size": size, "matched_complete_pairs": evidence["matched_complete_pairs"],
            "matched_fraction": covered, "inference_status": inference["status"]}

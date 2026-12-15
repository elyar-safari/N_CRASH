"""Read-only collection evidence for archived historical regime studies."""

from collections import Counter
from statistics import median

from .datasets import load_dataset
from .historical_regimes import BLOCKS, collection, matched_blocks, window_rows
from .research_data import fingerprint, microseconds, utc_text


VALIDATED_BAYESIAN_NULL_ALARMS = {"Gaussian": 24, "Skewed": 123, "Heavy-tailed": 144, "Stationary dependent": 184}


def collection_evidence(research, archive):
    payload = archive["result"]
    manifest, observations = load_dataset(research, archive["experiment"]["dataset"])
    if manifest != payload["dataset"]:
        raise ValueError("The archived study does not match its frozen dataset.")
    windows = []
    segments = []
    for window in payload["calculation"]["findings"]["windows"]:
        start, end = map(microseconds, (window["start"], window["end_exclusive"]))
        used, unfinished = window_rows(observations, start, end)
        runs, diagnostics = collection(used)
        if len(used) != window["count"] or fingerprint(used) != window["fingerprint"]:
            raise ValueError("A frozen historical window does not match its archived observations.")
        segments.append(runs)
        windows.append(window_evidence(window, used, unfinished, runs, diagnostics))
    size = payload["calculation"]["findings"]["block_size"]
    left, right = segments
    return {"dataset_id": archive["experiment"]["dataset"], "dataset_sha256": manifest["fingerprint"],
            "dataset_count": manifest["count"], "cutoff": manifest["research_cutoff"],
            "cohort_exclusions": manifest["excluded"], "cohort_quality": manifest["quality"],
            "windows": windows, "shared_sessions": len(left.keys() & right.keys()),
            "registered_block_size": size,
            "matched_complete_pairs": {str(length): len(matched_blocks(left, right, length)) for length in BLOCKS},
            "inference": payload["calculation"]["findings"]["inference"],
            "assumptions": payload["calculation"]["assumptions"]}


def window_evidence(window, observations, unfinished, runs, diagnostics):
    sessions = []
    for number, pieces in sorted(runs.items()):
        observed = [row for piece in pieces for row in piece]
        gaps = [(right.start-left.crash)/1e6 for left, right in zip(observed, observed[1:])]
        sessions.append({"session": number, "count": len(observed), "observed_first_start": utc_text(observed[0].start),
                         "observed_last_completion": utc_text(max(row.crash for row in observed)),
                         "observed_last_receipt": utc_text(max(row.available for row in observed)),
                         "longest_run": max(map(len, pieces)), "longest_gap_seconds": max(gaps, default=None)})
    receipt_lags = [(row.available-row.crash)/1e6 for row in observations]
    identifiers = Counter(row.identifier for row in observations)
    return {"start": window["start"], "end_exclusive": window["end_exclusive"],
            "count": window["count"], "unfinished_at_window_end": unfinished,
            "identifier_discontinuities": diagnostics["provider_identifier_discontinuities"],
            "long_or_overlapping_intervals": diagnostics["long_or_overlapping_intervals"],
            "repeated_retained_identities": sum(n-1 for n in identifiers.values()),
            "invalid_retained_chronology": sum(not row.start <= row.crash <= row.available for row in observations),
            "median_receipt_lag_seconds": median(receipt_lags) if receipt_lags else None,
            "maximum_receipt_lag_seconds": max(receipt_lags, default=None),
            "longest_run": max((session["longest_run"] for session in sessions), default=0),
            "sessions": sessions}

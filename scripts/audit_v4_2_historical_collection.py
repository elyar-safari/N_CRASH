"""Read-only qualification and independent window reconstruction for the approved cohort."""

import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
from statistics import median

from n_crash import ai_research, experiments
from n_crash.datasets import DEVELOPMENT_END, QualityRules, analyze, load_dataset
from n_crash.regime_quality import collection_evidence
from n_crash.regime_references import rank_runs, verify as reference
from n_crash.research_data import fingerprint, microseconds, receipt_instant
from n_crash.storage import connect
from n_crash.v4_verification import receipt
from scripts.accept_v4_2_historical_aggregate import ARCHIVE, ARCHIVED, COHORT, DATASET, RESEARCH
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


PREVIOUS = Path("build/v4-2-adaptive-validation-20261208/historical-codex-verified-harness")
CAPTURE = Path("build/v4-auto-formula-20261204/restored-capture.sqlite3")


def reconstruct(capture, directory):
    historical = json_file(directory / "authenticated-historical-result.json")
    assert historical["status"] == "passed"
    provenance = json_file(directory / "historical-archive-provenance.json")
    assert provenance["dataset_id"] == DATASET and provenance["dataset_sha256"] == COHORT
    research = directory / RESEARCH
    ai_path = directory / ARCHIVE
    protected = {path: digest(path) for path in (capture, ARCHIVED, research, ai_path)}
    manifest, frozen = load_dataset(research, DATASET)
    assert manifest["fingerprint"] == COHORT and manifest["research_cutoff"] == DEVELOPMENT_END
    cutoff = microseconds(DEVELOPMENT_END)
    assert all(row.start <= row.crash <= row.available < cutoff for row in frozen)
    rules = QualityRules(**manifest["provenance"]["quality_rules"])
    with closing(connect(capture, read_only=True)) as db:
        db.execute("BEGIN")
        observed, source, exclusions = analyze(db, DEVELOPMENT_END, rules)
    assert tuple(observed) == frozen and fingerprint(observed) == COHORT
    assert source["quality"] == manifest["quality"] and source["reasons"] == manifest["excluded"]

    key = provenance["experiment"]
    saved = experiments.read(research, key)
    numerical = receipt(research, key)
    evidence = collection_evidence(research, saved)
    assert numerical["passed"] and numerical["checks"]["exclusive_observation_cutoff"]
    assert numerical["checks"]["historical_regime_references"]
    approved_report = historical["archive"]["evidence"]["historical_summary"]
    assert approved_report["result_sha256"] == saved["result_sha256"] == numerical["result_sha256"]
    assert approved_report["verification_sha256"] == numerical["verification_sha256"]
    config = experiments.Configuration(**saved["result"]["configuration"])
    checks = reference(saved["result"]["calculation"], frozen, config, DEVELOPMENT_END)
    assert checks and all(check["passed"] for check in checks)
    source_sessions = {item["session"]: item for item in source["sessions"]}

    rebuilt = []
    streams = []
    for window in evidence["windows"]:
        start, end = map(microseconds, (window["start"], window["end_exclusive"]))
        reconstructed = [row for row in frozen if start <= row.start <= row.crash <= row.available < end]
        runs, gaps, jumps = rank_runs(reconstructed)
        streams.append(runs)
        assert len(reconstructed) == window["count"] == 256
        assert max(len(piece) for group in runs.values() for piece in group) == window["longest_run"] == 1
        assert (gaps, jumps) == (window["long_or_overlapping_intervals"], window["identifier_discontinuities"])
        assert window["invalid_retained_chronology"] == window["repeated_retained_identities"] == 0
        lags = sorted((row.available-row.crash)/1e6 for row in reconstructed)
        assert median(lags) == window["median_receipt_lag_seconds"] and lags[-1] == window["maximum_receipt_lag_seconds"]
        scoped = Counter(issue.reason for issue in exclusions
                         if (seen := receipt_instant(issue.first_seen)) is not None and start <= seen < end)
        session_limits = {str(session): {name: source_sessions[session][name] for name in ("started", "ended")}
                          for session in runs}
        rebuilt.append({"cohort_window_exclusions_by_first_seen": scoped,
                        "recorded_session_boundaries": session_limits,
                        "exclusion_scope": "First-seen timestamps of excluded source records. Retained windows use round start."})
    left, right = streams
    counts = {str(length): sum(min(sum(len(run)//length for run in left[session]),
                                  sum(len(run)//length for run in right[session]))
                               for session in left.keys() & right.keys()) for length in (8, 16, 32)}
    assert counts == evidence["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
    assert evidence["inference"]["status"] == "descriptive_only"

    reopened = ai_research.verify_archive(ai_path, historical["session"], research_path=research)
    archive = ai_research.read(ai_path, historical["session"])
    assert reopened == historical["verification"] and archive == historical["archive"]
    assert reopened["status"] == "independently_reconstructed" and archive["scientific_status"] == "unverified"
    assert archive["reports"][0]["verification"]["status"] == "unverified"
    assert all(digest(path) == expected for path, expected in protected.items())

    return {"source_matches_frozen_snapshot": True, "source_qualifier": source["rules"],
            "source_rows_examined": source["rows_examined"], "source_capture_sha256": protected[capture],
            "source_research_sha256": protected[ARCHIVED], "historical_archive_sha256": protected[ai_path],
            "source_unchanged": True, "scope": "Read-only permitted development observations through the exclusive cutoff.",
            "capture_completeness": "Completeness is unknown. Identifier steps and timing gaps describe retained observations.",
            "window_quality": evidence, "excluded_source_context": rebuilt,
            "independent_mathematical_references": checks, "result_sha256": saved["result_sha256"],
            "verification_sha256": numerical["verification_sha256"], "ai_session": historical["session"],
            "ai_archive_check": reopened, "ai_scientific_status": archive["scientific_status"], "new_provider_requests": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    result = reconstruct(CAPTURE, PREVIOUS)
    options.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"snapshot_reconciled": result["source_matches_frozen_snapshot"],
                      "rows_examined": result["source_rows_examined"], "ai_status": result["ai_scientific_status"]}))

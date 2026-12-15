"""Generate the audited CSV and GUI matrix from current source and test evidence."""

import argparse
import ast
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "build" / "audit-run"
REPORTS = ROOT / "reports"

# Each row references an evidence group below, with optional status and limits.
INVENTORY = """
[COL Data collection]
Microsoft Edge CDP integration|edge
WebSocket monitoring|cdp
Nested iframe monitoring|cdp
SignalR parsing|signalr
Automatic reconnection|recover
Raw event preservation|capture_metadata|PARTIAL|New capture records payload representation metadata and a digest of retained data. Approved text may be retained verbatim. Sensitive, outgoing, opaque and off-scope bytes remain withheld.
High-resolution timestamps|arrival
Event ordering|replay
Duplicate detection|storage
Missing event detection|capture_metadata|VERIFIED|Interior gaps and leading, trailing and wholly dropped frames are counted when the closing collector watermark is available. Entirely unobserved connections cannot be counted.
Connection health monitoring|gaps
Protocol schema change detection|schema
[RND Round lifecycle]
Round state machine|observed_lifecycle|PARTIAL|New OnStage, OnStart, OnCrash and recovery observations are reconciled. Betting-open and settled phases lack provider-confirmed mappings.
Round identification|lifecycle
Round boundary detection|lifecycle
Event classification|lifecycle
Event availability timestamps|available
Incomplete round detection|gaps
Delayed event detection|timing
Out-of-order event handling|timing
Round integrity validation|available
[DB Database]
SQLite integration|integrity
WAL mode|integrity
Database indexes|integrity
Batch inserts|batch
Schema migrations|integrity
Automatic backups|integrity
Database integrity checks|integrity
CSV export|export
Parquet export|parquet
Large dataset support|large_database|VERIFIED|Verified on 1,000,001 synthetic recorded rounds with indexed subset selection and the default CPU benchmark. Optional full-scale training and live-network performance are separate workloads.
Historical data preservation|integrity
[STAT Statistical analysis]
Autocorrelation|stats
Partial autocorrelation|stats
Mutual information|stats
Conditional mutual information|conditional
Shannon entropy|stats
Permutation entropy|stats
Ljung-Box test|stats
Runs test|stats
Kolmogorov-Smirnov test|stats
Anderson-Darling test|stats
Stationarity tests|stats|VERIFIED|Gaussian-reference unit-root test only. Rejection does not establish independence.
Change-point detection|stats
Rolling distribution analysis|stats
Bootstrap confidence intervals|uncertainty
Monte Carlo simulations|stats
Permutation testing|conditional
Multiple-hypothesis correction|multiplicity
Statistical power analysis|power|VERIFIED|Nine tests under stated Gaussian dependence, shift and stationarity alternatives. Power figures depend on the simulated regime.
Effect-size estimation|stats
Signal-to-noise analysis|conditional
[ML Experimental machine-learning models]
Empirical distribution baseline|benchmark
Independent random baseline|random|VERIFIED|Seeded Bernoulli guesses are scored against observed outcomes and excluded from model selection.
Historical frequency baseline|benchmark
Logistic regression|benchmark
CatBoost|cat
LightGBM|light
XGBoost|xgb
Random Forest|benchmark
Extra Trees|benchmark
LSTM|sequential
GRU|sequential
Temporal Convolutional Network|sequential
Temporal Transformer|sequential
Hidden Markov Model|hmm
[FEAT Feature research]
Feature registry|benchmark
Feature availability timestamps|available
Historical feature calculations|available
Feature ablation|ablation
Feature group ablation|ablation
Permutation importance|ablation
Feature redundancy detection|ablation
Feature stability analysis|ablation
SHAP analysis|shap|VERIFIED|Exact interventional linear SHAP in log odds. Scope is the fitted logistic estimator.
Automatic invalid-feature rejection|leak
[VAL Independent validation]
Chronological dataset splitting|leak
Walk-forward validation|walk
Expanding-window validation|benchmark
Rolling-window validation|benchmark
Purged validation where necessary|leak
Nested validation|nested
Independent holdout evaluation|replicate
Synthetic negative controls|synthetic
Bootstrap uncertainty estimation|uncertainty
Reproducible experiments|record
Independent baseline comparisons|replicate
[LEAK Data leakage prevention]
Future information detection|leak
Target leakage detection|prefix_audit|PARTIAL|Verified timing and provenance checks now independently reconstruct sampled rows at their cutoffs. Arbitrary target-derived transformations and corruption outside sampled rows remain outside detection.
Training and testing overlap detection|leak
Look-ahead bias detection|leak
Preprocessing leakage detection|prefix_audit|VERIFIED|Built-in preprocessing uses independent training slices and registered features are checked at sampled cutoffs. Arbitrary external preprocessing is outside application scope.
Timestamp integrity validation|leak
Duplicate dataset observation detection|leak
Experiment integrity verification|record
[CAL Calibration and uncertainty]
Platt scaling|benchmark
Isotonic regression|benchmark
Reliability diagrams|calchart
Calibration curves|calchart
Expected calibration error|metrics
Bayesian hypothesis testing|opinions
Bayesian credible intervals|opinions
Posterior uncertainty estimation|opinions
Conformal prediction research|opinions
Empirical coverage evaluation|opinions
[ENS Ensemble research]
Simple averaging|benchmark
Weighted averaging|benchmark
Leakage-safe stacking|benchmark
Model disagreement analysis|benchmark
Ensemble uncertainty evaluation|uncertainty|VERIFIED|Paired Brier uncertainty for each ensemble and mean component disagreement. No per-round prediction interval is implied.
Independent ensemble benchmarking|benchmark
[MET Evaluation metrics]
Brier score|metrics
Log loss|metrics
ROC-AUC|metrics
Precision|metrics
Recall|metrics
F1 score|metrics
Calibration error|metrics
Confidence intervals|uncertainty
False discovery rate|multiplicity
Statistical significance|uncertainty
Baseline-relative performance|uncertainty
[DRIFT Anomaly and drift detection]
Isolation Forest|drift
Statistical outlier detection|drift
Distribution anomalies|stats
Event timing anomalies|timing
Missing-data anomalies|gaps
Protocol changes|schema
Feature distribution drift|drift
Outcome distribution drift|drift
Calibration drift|persistent_drift|VERIFIED|Signed calibration-in-the-large compares chronological holdout blocks. Two consecutive corrected flags trigger a saved alert.
Model performance degradation|persistent_drift|VERIFIED|Held-out Brier loss is monitored with effect thresholds and corrected significance. Alerts are saved with each run.
Adversarial validation|shap
[FAIR Fairness verification]
Commitment hash verification|fair
Revealed seed verification|linked_fairness|VERIFIED|Exact user-supplied UTF-8 reveal is checked against the supplied digest and can be associated with a captured round. Provider credentials and algorithm are separate requirements.
Nonce verification|provider|BLOCKED
SHA-256 verification|fair
HMAC verification|fair
Published multiplier verification|provider|BLOCKED
Historical fairness auditing|linked_fairness|PARTIAL|Local batch proofs now match captured historic rounds. Provider-wide proof collection and authenticated proof provenance remain unavailable.
[RES Advanced research infrastructure]
Deterministic event replay|replay
Adjustable replay speed|clock
Pause and resume|clock
Simulated network interruptions|clock
Synthetic data laboratory|synthetic
Optuna hyperparameter optimization|optuna
Experiment versioning|record
Dataset fingerprinting|scale|VERIFIED|Dataset fingerprints are deterministic. The million-row test covers fingerprinting and partitioning only.
Configuration hashing|record
Model artifact versioning|replicate
Append-only experiment history|integrity
Automated report generation|replicate
Independent scientific verification|classify
[GUI GUI]
Overview|gui
Live protocol monitor|gui
Historical analysis|gui
Statistical research|stats
Model laboratory|benchmark
Validation center|calchart
Calibration center|calchart
Anomaly monitor|drift
Fairness verification|fair
Explainable AI|shap
System diagnostics|gaps
Settings|gui
[PERF Performance and stability]
Asynchronous collection|recover
Background workers|gui
Responsive GUI|gui
Efficient memory management|large_database|VERIFIED|Recorded rows stream into the results collection without a second lookup, and overlap tracking uses one byte per row. Default million-row CPU benchmark memory was measured.
Paginated tables|historygui
Incremental chart updates|incremental_chart|VERIFIED|The rolling chart reuses overlapping logarithmic values and transforms new values only. Axis layout and painting use the visible data.
CPU execution|benchmark
Optional CUDA acceleration|cuda
Graceful cancellation|cancel
Error logging|recover
Recovery from connection failures|recover
[AUD Completion dashboard]
Completion dashboard and drill-down|audit
"""

# Dominant source symbol, targeted test, runtime checkpoint, integration entry.
GROUPS = {
    "edge": ("browser:monitor", "test_nested_capture_and_restart[msedge]", "tests", "Settings → browser selector → separate profile → CDP"),
    "cdp": ("browser:capture_page", "test_nested_capture_and_restart[chrome]", "tests", "Dashboard → separate profile → CDP scopes"),
    "signalr": ("storage:parse", "test_signalr_separation_and_redaction", "capture", "Collector → SQLite raw_messages and parsed_events"),
    "capture_metadata": ("research_diagnostics:capture_loss", "test_receipt_metadata_and_final_watermark_find_all_delivered_gaps",
                         "capture_coverage", "Collector → stored receipt and final sequence → System Diagnostics"),
    "observed_lifecycle": ("feed_rounds:recent_lifecycle", "test_observed_stage_and_historical_proof_are_linked_without_inventing_settlement",
                           "capture_coverage", "Observed feed stages and outcomes → System Diagnostics"),
    "recover": ("browser:monitor", "test_monitor_reopens_context_after_browser_error", "capture", "Collector worker → retry loop and Settings logs"),
    "arrival": ("storage:save_message", "test_relay_records_arrival_timing_once_per_message", "capture", "Collector → SQLite message_arrival"),
    "gaps": ("research_diagnostics:system_diagnostics", "test_research_lab_completes_background_diagnostics", "capture", "Research Lab → System Diagnostics"),
    "schema": ("storage:save_message", "test_schema_duplicate_and_backup", "capture", "Protocol Explorer and System Diagnostics"),
    "storage": ("storage:save_message", "test_schema_duplicate_and_backup", "capture", "Capture transaction → unique sequence constraint"),
    "lifecycle": ("feed_rounds:store_round_event", "test_cdp_round_projection_and_timing_anomalies", "capture", "CDP and extension → Round Tracker"),
    "available": ("research_data:make_features", "test_temporal_features_and_audit_reject_late_or_overlapping_inputs", "phase1", "Verified outcomes → research feature matrix"),
    "timing": ("research_diagnostics:event_timing", "test_cdp_round_projection_and_timing_anomalies", "capture", "Phase observations → receipt diagnostics"),
    "integrity": ("storage:initialize", "test_schema_eleven_detects_integrity_and_refuses_replace", "capture", "Startup migrations and Settings → integrity check"),
    "batch": ("tab_capture:TabCapture.batch", "test_tab_relay_preserves_scope_and_projects_events", "capture", "Extension relay → SQLite batch transaction"),
    "export": ("exporting:export", "test_schema_duplicate_and_backup", "capture", "Live Monitor → Export messages"),
    "parquet": ("exporting:export_parquet", "test_parquet_export_round_trips_live_filters", "tests", "Live Monitor → Export messages → Parquet"),
    "scale": ("research_data:fingerprint", "test_partition_and_fingerprint_over_one_million_rounds", "scale", "Research Lab → chronological splits and dataset hashing"),
    "large_database": ("research_data:load_rounds", "test_recorded_time_window_and_incremental_chart_cache",
                       "million", "Research Lab → indexed date range and offline benchmark"),
    "power": ("power_study:power_study", "test_power_curves_and_sustained_drift_have_independent_controls",
              "power", "Research Lab → Statistical Research → simulated power"),
    "prefix_audit": ("leakage:audit_feature_values", "test_registered_feature_reconstruction_and_fit_slice_reject_label_leakage",
                     "preprocessing", "Registered pipeline → sampled chronological reconstruction and training-only fit"),
    "persistent_drift": ("drift_monitor:drift_alerts", "test_power_curves_and_sustained_drift_have_independent_controls",
                         "persistent_drift", "Model benchmark → saved drift evidence → Anomaly Monitor"),
    "linked_fairness": ("fairness:import_round_proofs", "test_observed_stage_and_historical_proof_are_linked_without_inventing_settlement",
                        "linked_fairness", "Provably-Fair Verifier → digest and captured round history"),
    "incremental_chart": ("ui_theme:RoundTrend.set_values", "test_recorded_time_window_and_incremental_chart_cache",
                          "tests", "Dashboard → incremental cached rolling chart"),
    "stats": ("research_statistics:statistical_report", "test_statistical_inventory_outputs_and_metrics", "phase1", "Research Lab → Statistical Research"),
    "conditional": ("phase2_statistics:signal_report", "test_saved_end_to_end_run_and_frozen_replication", "phase2", "Phase 2 → statistical research and synthetic controls"),
    "uncertainty": ("research_models:paired_gain", "test_injected_dependency_and_independent_negative_control", "phase1", "Holdout scoring → baseline-relative gains and intervals"),
    "multiplicity": ("research_statistics:adjusted_pvalues", "test_statistical_inventory_outputs_and_metrics", "phase1", "Research statistics and model comparison"),
    "benchmark": ("research_models:benchmark", "test_injected_dependency_and_independent_negative_control", "phase1", "Research Lab → Model Laboratory"),
    "cat": ("research_models:factories", "test_optional_tree_fits_the_shared_training_pipeline[CatBoost-catboost]", "optional_trees", "Model Laboratory → include installed optional trees"),
    "light": ("research_models:factories", "test_optional_tree_fits_the_shared_training_pipeline[LightGBM-lightgbm]", "optional_trees", "Model Laboratory → include installed optional trees"),
    "xgb": ("research_models:factories", "test_optional_tree_fits_the_shared_training_pipeline[XGBoost-xgboost]", "optional_trees", "Model Laboratory → include installed optional trees"),
    "sequential": ("sequence_models:build_network", "test_optional_sequence_benchmark_scores_each_model_on_holdout[cpu]",
                   "sequence_cpu", "Research Lab → sequence models on CPU/CUDA"),
    "hmm": ("sequence_models:hmm_predictions", "test_optional_sequence_benchmark_scores_each_model_on_holdout[cpu]",
            "sequence_cpu", "Research Lab → CPU hidden Markov candidate"),
    "cuda": ("sequence_models:sequence_predictions", "test_optional_sequence_benchmark_scores_each_model_on_holdout[cuda]",
             "sequence_cuda", "Research Lab → sequence models on CUDA"),
    "random": ("research_models:benchmark", "test_optional_sequence_benchmark_scores_each_model_on_holdout[cpu]",
               "sequence_cpu", "Research Lab → independently scored Bernoulli reference"),
    "ablation": ("phase2_models:feature_study", "test_saved_end_to_end_run_and_frozen_replication", "phase2", "Phase 2 → Explainable AI"),
    "shap": ("phase2_models:explain_model", "test_tuning_ignores_future_labels_and_linear_shap_reconstructs", "phase2", "Phase 2 → Explainable AI and domain shift"),
    "leak": ("leakage:audit_training", "test_temporal_features_and_audit_reject_late_or_overlapping_inputs", "phase2", "Offline experiment audit before fitting"),
    "walk": ("analysis:walk_forward", "test_round_import_and_walk_forward", "phase1", "Prediction Research → walk-forward experiment"),
    "nested": ("phase2_models:tune", "test_tuning_ignores_future_labels_and_linear_shap_reconstructs", "phase2", "Phase 2 → chronological nested tuning"),
    "replicate": ("phase2:run_phase2", "test_saved_end_to_end_run_and_frozen_replication", "phase2", "Phase 2 → replicate open run and report export"),
    "synthetic": ("phase2_synthetic:synthetic_report", "test_saved_end_to_end_run_and_frozen_replication", "phase2", "Phase 2 → synthetic controls"),
    "record": ("research:save_run", "test_research_records_are_append_only_and_reveal_audit_omits_keys", "phase2", "SQLite runs → research history and comparison"),
    "calchart": ("research_ui:ResearchPanel.render_calibration", "test_injected_dependency_and_independent_negative_control", "phase1", "Research Lab → Validation and Calibration"),
    "metrics": ("research_models:quality", "test_statistical_inventory_outputs_and_metrics", "phase1", "Validation and holdout evaluation"),
    "opinions": ("phase2_statistics:conformal_report", "test_conditional_information_bayesian_and_conformal_implementations", "phase2", "Phase 2 → Bayesian gain and conformal coverage"),
    "drift": ("research_models:data_drift", "test_injected_dependency_and_independent_negative_control", "phase1", "Research Lab → Anomaly Monitor"),
    "fair": ("fairness:verify_reveal", "test_research_records_are_append_only_and_reveal_audit_omits_keys", "gui", "Provably-Fair Verifier and local digest history"),
    "provider": ("", "", None, "Public provider proof not available for this feed"),
    "replay": ("replay:load_events", "test_replay_preserves_receipt_order_and_delays_visibility", "gui", "Research Lab → Event Replay"),
    "clock": ("replay:ReplayClock", "test_replay_preserves_receipt_order_and_delays_visibility", "gui", "Event Replay playback controls and deterministic fault schedule"),
    "optuna": ("phase2_models:tune", "test_optuna_backend_keeps_the_saved_chronological_folds", "optuna", "Phase 2 → optional Optuna optimizer"),
    "classify": ("scientific_verification:classify", "test_independent_evidence_rejects_overlapping_or_refitted_replications", "phase2", "Phase 2 → Scientific verification"),
    "gui": ("gui:Window.refresh", "test_window_offscreen", "gui", "Desktop sidebar and background refresh"),
    "historygui": ("gui:Window.show_round_page", "test_individual_rounds_use_the_same_clock_window_across_dates", "gui", "Prediction Research → same-time score table"),
    "cancel": ("research_ui:ResearchPanel.cancel", "test_cancelled_research_does_not_commit_a_result", "tests", "Research Lab → Cancel research"),
    "audit": ("audit_view:AuditView.load", "test_audit_dashboard_lists_evidence_and_uses_applicable_denominator", "tests", "Research Lab → Audit"),
}


SPECIFIC = {
    "Raw event preservation": "storage:save_message",
    "Database integrity checks": "storage:inspect_database",
    "WebSocket monitoring": "browser:capture_page",
    "Protocol schema change detection": "research_diagnostics:system_diagnostics",
    "Event availability timestamps": "research_data:load_rounds",
    "Chronological dataset splitting": "research_data:split_indices",
    "Conditional mutual information": "phase2_statistics:conditional_information",
    "Adversarial validation": "phase2_models:adversarial_report",
    "Bayesian hypothesis testing": "phase2_statistics:bayesian_gain",
    "Bayesian credible intervals": "phase2_statistics:bayesian_gain",
    "Posterior uncertainty estimation": "phase2_statistics:bayesian_gain",
    "Append-only experiment history": "storage:initialize",
    "Experiment integrity verification": "leakage:intact_record",
    "Configuration hashing": "phase2:hash_json",
    "Historical fairness auditing": "fairness:reveal_history",
    "Automated report generation": "phase2:report_text",
    "Simulated network interruptions": "replay:simulate",
}


def location(reference):
    if not reference:
        return "", "", ""
    module, symbol = reference.split(":")
    path = f"n_crash/{module}.py"
    scope = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    for name in symbol.split("."):
        scope = next(node for node in scope.body if getattr(node, "name", None) == name)
    return path, symbol, f"{scope.lineno}–{scope.end_lineno}"


def tests_by_name(evidence_dir):
    results = {}
    for case in ET.parse(evidence_dir / "pytest.xml").iter("testcase"):
        outcome = next((kind for kind in ("failure", "error", "skipped") if case.find(kind) is not None), "passed")
        name = case.get("name")
        results[name] = (f'{case.get("classname").replace(".", "/")}.py::{name}', outcome)
    return results


def generate(evidence_dir=EVIDENCE):
    runtime = json.loads((evidence_dir / "runtime.json").read_text(encoding="utf-8"))
    coverage = json.loads((evidence_dir / "coverage.json").read_text(encoding="utf-8"))["totals"]
    test_results = tests_by_name(evidence_dir)
    rows = []
    for line in INVENTORY.strip().splitlines():
        if line.startswith("["):
            prefix, category = line[1:-1].split(" ", 1)
            index = 0
            continue
        index += 1
        name, group, *overrides = line.split("|")
        status, limit = [*overrides, *[""] * (2 - len(overrides))]
        status = status or "VERIFIED"
        ref, test, evidence_key, integration = GROUPS[group]
        path, symbol, lines = location(SPECIFIC.get(name, ref))
        test_id, outcome = test_results.get(test, (test, "not run")) if test else ("", "not applicable")
        evidence = ("Local fixture exercised this runtime path." if evidence_key == "tests" and outcome == "passed"
                    else runtime.get(evidence_key, "Not verified in this audit."))
        if status == "VERIFIED" and (outcome != "passed" or evidence.startswith("Not verified")):
            status = "BROKEN" if outcome in {"error", "failure"} else "IMPLEMENTED_UNTESTED"
        if not limit:
            limit = {"sequential": "Optional PyTorch candidate fitted on bounded windows and audited historical folds.",
                     "hmm": "Optional hmmlearn CPU model with forward-only, receipt-aware inference.",
                     "cuda": "Optional PyTorch CUDA runtime. HMM and tabular candidates run on CPU.",
                     "provider": "No provider-issued specification or round proof linking these fields to the Canadian feed.",
                     "edge": "Verified using real Edge on a local fixture. Provider access from Edge remains unverified.",
                     "parquet": "Requires optional PyArrow.", "optuna": "Optional Optuna backend. Deadline checked between trials.",
                     "cancel": "Cooperative checkpoints. An active estimator call may complete before shutdown.",
                     "clock": "Offline simulation on retained frames. Delays can deliberately reorder arrival.",
                     "cat": "Optional CPU package.", "light": "Optional CPU package.", "xgb": "Optional CPU package.",
                     }.get(group, "Verified in the cited scope of the test and runtime check.")
        rows.append(dict(id=f"{prefix}-{index:02}", category=category, feature=name, status=status, source_file=path,
                         symbol=symbol, source_lines=lines, integration=integration, automated_test=test_id,
                         test_result=outcome, runtime_result=evidence, limitations=limit))
    result = {"audited_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "test_coverage": {"display": f"{coverage['percent_covered_display']}% combined line/branch",
                                "totals": coverage, "scope": "n_crash Python, audited test process and threads"},
              "features": rows}
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "FEATURE_VERIFICATION_MATRIX.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                                                               encoding="utf-8")
    with (REPORTS / "FEATURE_VERIFICATION_MATRIX.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return result


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--evidence", type=Path, default=EVIDENCE)
    result = generate(args.parse_args().evidence)
    from collections import Counter
    print(len(result["features"]), dict(Counter(row["status"] for row in result["features"])))

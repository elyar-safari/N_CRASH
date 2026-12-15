"""Evidence-driven dispositions for the comprehensive completion candidate."""

import csv
from math import ceil


# Each group requires evidence produced by the current acceptance or the exact regression suite.
GROUPS = (
    ("03-002 03-006 03-007", "n_crash/v4_health.py", "n_crash/studio/v4_stress.py",
     "evidence/hardware.json", "The Windows host reports an i5-12450H, 4 GiB GPU memory and a 1 TB SSD."),
    ("07-001 07-013 07-014 07-018 56-007 56-010", "V4_PROGRESS.md", "scripts/verify_v4_preservation.py",
     "evidence/python-regression.json", "Git checkpoints, read-only integrity checks and full regression close each implementation phase."),
    ("08-005 08-006 09-005 09-009 09-012 29-012 44-004 48-004",
     "n_crash/datasets.py; n_crash/feature_provenance.py; n_crash/quality_timeline.py",
     "tests/test_v4_datasets.py; tests/test_v4_feature_provenance.py",
     "evidence/quality-timeline.json",
     "Filtered Istanbul dates reconcile with immutable evidence. Session interruptions are observed cross-session gaps."),
    ("11-001 11-002 11-003 11-010 11-014 50-003 50-005 50-006 50-013",
     "n_crash/storage.py; n_crash/feature_provenance.py; scripts/benchmark_v4.py",
     "tests/test_v4_feature_provenance.py; scripts/benchmark_v4.py", "BEFORE_AFTER_COMPARISON.csv",
     "Matched snapshot inputs, query plans, feature identities and timings. Benchmarks use a shared host."),
    ("11-004 11-005 11-007 11-008", "n_crash/storage.py; n_crash/studio/v4_stress.py",
     "tests/test_v4_completion_references.py", "evidence/python-regression.json",
     "A disposable WAL reader retained its pinned view during a background commit and saw it on reopening the transaction."),
    ("08-007 12-005 12-006 12-007 12-008 12-019 12-020 12-021 12-027 13-003 13-006 14-005 20-009",
     "n_crash/formula_builder.py; n_crash/v4_math.py", "tests/test_v4_completion_references.py",
     "evidence/python-regression.json",
     "Independent 50-digit checks, exact polynomial simplification, finite real-domain checks and archived intervals."),
    ("12-025 12-029", "main.py; n_crash/formula_search.py; n_crash/exporting.py", "scripts/smoke_v4_package.py",
     "evidence/frozen-smokes.json", "The exact executable exercised gplearn and filtered Parquet export."),
    ("12-023", "n_crash/v4_diagnostics.py", "n_crash/studio/v4_acceptance.py",
     "evidence/scientific-fixture.json", "The exact archived diagnostic uses both statsmodels ADF and KPSS kernels."),
    ("14-007 14-012 14-013 14-015 14-016 14-017 14-020 14-024 16-006 17-002 17-005 17-006 17-007 17-008 18-007",
     "n_crash/v4_math.py; n_crash/research_statistics.py",
     "tests/test_v4_completion_references.py; tests/test_v4_math.py; tests/test_v4_verification.py",
     "evidence/python-regression.json",
     "Known alternation, disjoint samples, degenerate controls and analytical references exercise the bounded methods. Inference retains its stated assumptions."),
    ("08-009 09-015 24-005 24-008 24-012 24-013 24-014 24-016 46-005 46-007 46-008",
     "n_crash/v4_verification.py; n_crash/v4_diagnostics.py; n_crash/datasets.py",
     "tests/test_v4_verification.py; n_crash/studio/v4_acceptance.py", "evidence/supplementary-references.json",
     "Independent negative controls and multiplicity references accompany uncertainty. A checksummed dataset at the excluded cutoff is rejected."),
    ("15-009 18-006 18-008 18-009 18-010 22-012 29-016",
     "n_crash/v4_diagnostics.py; n_crash/v4_visuals.py; n_crash/studio/v4_experiments.py",
     "tests/test_v4_verification.py; n_crash/studio/v4_acceptance.py", "evidence/desktop.json",
     "Charts and diagnostics read immutable cohorts, event history and exact saved intervals. Historical tests remain retrospective."),
    ("29-011", "n_crash/v4_visuals.py; n_crash/v4_math.py", "tests/test_v4_completion_references.py",
     "evidence/python-regression.json", "An archived period-16 control draws both the Hann and rectangular stored spectra."),
    ("13-014 20-002 20-005 21-017 21-018",
     "n_crash/formula_registry.py; n_crash/formula_builder.py; n_crash/studio/v4_data.py",
     "tests/test_v4_formula_builder.py; n_crash/studio/v4_acceptance.py", "evidence/desktop.json",
     "Search and exact bounded equivalence operate on versioned formulas. Unrecorded legacy parameters stay unavailable."),
    ("12-024 26-002 26-003 26-004 26-009", "n_crash/model_provenance.py; n_crash/formula_lab.py",
     "tests/test_fit_reconstruction.py; tests/test_windows_closeout.py", "evidence/python-regression.json",
     "Stored numeric coefficients, preprocessing, symbolic program and applicable fitted folds reproduce evaluations. Legacy gaps stay explicit."),
    ("08-010 31-002 31-003 40-006 47-007 49-009",
     "n_crash/ai_assistant.py; n_crash/studio/v4_services.py", "tests/test_v4_ai.py; n_crash/studio/v4_acceptance.py",
     "evidence/desktop.json",
     "Loopback streaming, local citations, sanitized selected context, split-credential redaction and cancellation are exercised. Live providers await their own validation."),
    ("40-008 40-009 40-010", "n_crash/diagnostics.py; n_crash/formula_expression.py; n_crash/ai_assistant.py",
     "tests/test_corrective.py; tests/test_v4_formula_builder.py; tests/test_v4_ai.py",
     "evidence/python-regression.json",
     "Negative fixtures exercise old diagnostic redaction, restricted expression inputs, credential exclusion and endpoint authorization."),
    ("08-015 33-001 33-005 33-006 33-010 33-012 33-014 33-015",
     "n_crash/v4_reports.py; n_crash/v4_pdf.py", "tests/test_v4_experiments.py; n_crash/studio/v4_acceptance.py",
     "evidence/pdf-render-check.json", "The exact exported report and machine-readable receipt expose the archived calculation, provenance, intervals and charts."),
    ("25-002 25-007", "docs/STABILIZATION_RESEARCH_PROTOCOL.md; n_crash/v4_verification.py",
     "tests/test_v4_verification.py; tests/test_v4_experiments.py", "evidence/python-regression.json",
     "Protocol SHA-256 verification and exact seeded archive replay preserve the predeclared criteria and repeated results."),
    ("25-008 27-021", "n_crash/formula_registry.py; n_crash/point_tolerance.py",
     "tests/test_windows_closeout.py; tests/test_point_tolerance.py", "evidence/python-regression.json",
     "Archived baselines have a separate role. The replay exposes unavailable metadata and missing traces without hiding valid results."),
    ("26-017", "n_crash/model_provenance.py; n_crash/v4_verification.py", "tests/test_v4_verification.py",
     "REPRODUCIBILITY_REPORT.md", "The report states exact-runtime identity and explains limits across different library builds or hardware."),
    ("14-025 17-013 17-014 18-015", "n_crash/v4_diagnostics.py; n_crash/v4_math.py",
     "tests/test_v4_verification.py", "RANDOMNESS_ANALYSIS_REPORT.md",
     "The evidence states the observed-sequence scope and defines the separate evidence needed for prospective or provider-security claims."),
    ("28-011", "n_crash/point_tolerance.py", "tests/test_v4_tolerance.py", "evidence/python-regression.json",
     "Matched tolerance counts and the Wilson interval agree with a fixed numerical reference under the stated assumptions."),
    ("08-011 29-014 37-012 37-018 37-019 37-020 43-019 51-014 54-011",
     "n_crash/v4_health.py; n_crash/windows_job.py; n_crash/studio/v4_services.py",
     "tests/test_v4_windows_memory.py; n_crash/studio/v4_acceptance.py", "FRESH_30_MINUTE_BENCHMARK.json",
     "Measured RSS, private commit and chart latency use bounded sampling. The Windows worker commit ceiling has independent native evidence."),
    ("36-004 45-014 47-003 47-004 47-005 47-008 49-012 50-014",
     "n_crash/studio/v4_stress.py; n_crash/studio/v4_desktop.py",
     "n_crash/studio/v4_stress.py", "FRESH_30_MINUTE_BENCHMARK.json",
     "Fresh exact candidate workload runs concurrent SQLite, local Chromium, charts and offline jobs with an observed lease recovery."),
    ("08-012 48-017 48-023 49-002 49-003 49-004 51-004 51-005 54-001 54-003 54-016",
     "n_crash/studio/v4_acceptance.py; scripts/audit_windows_package.py",
     "scripts/smoke_v4_package.py; tests/test_chrome_extension.py", "EXACT_EXECUTABLE_ACCEPTANCE.md",
     "Exact 15-workspace checks, bytecode/inventory comparison, embedded Chromium, Chrome integration and regression evidence."),
    ("48-001 48-002 48-005 48-006 48-007 48-008 48-009 48-014 48-015 48-020 48-022",
     "tests/; n_crash/", "Recorded individually in the exact regression case inventory",
     "evidence/python-regression.json", "All baseline cases and the expanded disposable reference suite passed."),
    ("54-014", "scripts/check_v4_dependencies.py; scripts/v4_audit.py", "scripts/smoke_v4_package.py",
     "NATIVE_SECURITY_REMEDIATION.md", "Publisher and frozen inventory review completed. Qt and OpenSSL release gates remain blocked."),
)

PENDING_ITEMS = {
    "03-005": "The available device reports RTX 3050 Laptop GPU. Prove RTX 3050 Ti-specific behavior on the requested model.",
    "08-013": "Verify the boundaries among Chromium, provider TLS and credential storage after the native release dependencies are remediated.",
    "08-014": "Connect measured collector, worker and renderer failure histories to stable sanitized codes and validate each source independently.",
    "08-017": "Define typed injectable interfaces at the collector and inference transport boundaries and exercise alternate fixtures.",
    "08-018": "Add an import-boundary check for the desktop, research, storage and service layers, including late imports.",
    "09-001": "Close the outstanding schema, malformed-record and normalization-provenance checks in the Data Intelligence workspace.",
    "09-011": "Add read-only integrity findings for targeted page corruption and malformed normalization payloads without opening the sealed cohort.",
    "09-013": "Join historical feature rows to missing fitted-state receipts and distinguish unavailable prior provenance.",
    "09-014": "Expose a drain-safe schema mismatch report covering schema, foreign keys, indexes and migration fixtures.",
    "09-026": "Persist normalization-decision receipts at ingress, including those that never materialize as a round row.",
    "11-009": "Benchmark idempotent incremental persistence against the same causal cohort and compare with a full replay.",
    "11-015": "Inject failures into a disposable multi-step migration and verify rollback and reopen at each boundary.",
    "12-001": "Connect the remaining advanced method families to the active laboratory and validate results on exact historical or synthetic cohorts.",
    "12-022": "Measure whether pandas improves a named research workload. Keep the current NumPy and SQLite paths for the existing calculations.",
    "12-026": "Evaluate the optional PySR/Julia runtime and archive deterministic synthetic expression recovery before adding it to the package.",
    "12-028": "Compare a bounded Numba kernel with the exact CPU baseline, including compile latency and precision.",
    "12-031": "Record a measured dependency decision for each optional numerical library still under evaluation.",
    "12-032": "Extend independent numerical references to each new fitted, symbolic and optimization operation beyond the covered families.",
    "13-001": "Extend exact symbolic coverage to the remaining supported expression families and verify preservation of real-domain restrictions.",
    "13-010": "Represent real domain intervals analytically beyond sampled coordinates and low-degree denominator roots.",
    "14-009": "Calibrate goodness-of-fit tests independently of parameter fitting or use a refit bootstrap with tested coverage.",
    "15-001": "Extend the analytical threshold study to additional historical Bayesian model families with independent synthetic checks.",
    "15-005": "Verify posterior predictive checks on archived historical-model replicas beyond the conjugate binary model.",
    "15-007": "Add model-specific diagnostics for prior sensitivity, calibration and convergence for each supported Bayesian model.",
    "15-011": "Benchmark optional PyMC sampling against the existing analytical reference before adding the dependency.",
    "15-012": "Verify that all Bayesian displays and exports attach their historical cohort and assumption scope to posterior estimates.",
    "16-001": "Complete finite-sample uncertainty and test binning sensitivity for the information measures available on archived cohorts.",
    "16-011": "Report finite-sample estimator uncertainty beyond the shuffle null, including binning sensitivity.",
    "16-012": "Add a repeatability check using separate development blocks and display whether observed dependence replicates.",
    "17-009": "Add an archived simulation design comparing the false-positive behavior of the full randomness test family.",
    "17-010": "Compare multiple independent synthetic generators against known dependent controls through the packaged randomness workflows.",
    "17-012": "Attach assumptions and finite-sample limitations to each named randomness test in the desktop review and export.",
    "18-004": "Verify leakage measurements on an off-grid sinusoid and compare energy outside explicit peak bands.",
    "19-001": "Add simulation designs beyond the existing one-sample t-test, with reproducible parameters and checkpointed validation.",
    "19-007": "Run a precision-sensitivity simulation over known ill-conditioned inputs against a higher precision reference.",
    "19-014": "Test the synthetic generator receipt and verify that all simulation entry points keep outputs in the research archive.",
    "20-012": "Show exact feasible intervals and exclusions alongside sampled function and derivative values in Formula Builder.",
    "21-005": "Complete the algorithm or expression specifications for catalog families with legacy descriptions and indeterminate definitions.",
    "21-007": "Expose typed bounds, defaults and units for the remaining built-in formula parameters. Mark missing legacy values explicitly.",
    "21-008": "Document the admissible variables, input ranges and singularities for each reproducible built-in formula family.",
    "21-009": "Specify input type, units and observation requirements for the remaining registered methods.",
    "21-011": "Replace generic numerical-precision descriptions with operation-specific tolerances justified by reference checks.",
    "21-012": "Record each family's missing-data behavior, including explicit abort, unavailable output or fitted imputation.",
    "21-013": "Define complexity measures for built-in algorithms beyond the stored structural costs of authored expressions.",
    "21-015": "Connect formula validation status to its independently archived scientific result rather than registration alone.",
    "21-016": "Report reconstruction status for each mathematical family and classify incomplete archived metadata.",
    "22-001": "Complete numeric checkpoint history, per-job resource policy and the remaining schedule and recovery acceptance paths.",
    "22-013": "Persist explicit per-job resource allocation and prove enforcement across differently configured queued jobs.",
    "24-001": "Expand independent reference coverage to each supported mathematical family and expose linked failures in the verification workspace.",
    "24-011": "Verify test-specific assumptions on historical inputs and expose which assumptions remain unevaluated.",
    "26-001": "Complete solver, stopping and per-family state provenance and replay the resulting artifacts on immutable fixtures.",
    "26-007": "Archive the applicable solver, bounds, precision and stopping settings and verify replays under the same settings.",
    "26-008": "Persist optimization termination and convergence evidence for each supported fitting family.",
    "27-001": "Complete matched residual charts, confidence intervals and exact comparison export across stored formula families.",
    "27-008": "Verify signed-residual interaction and matching through the active historical comparison workspace.",
    "27-011": "Add residual-distribution counts from matched archived observations and verify all bin totals.",
    "27-012": "Show and independently calibrate matched comparison confidence intervals for declared dependence assumptions.",
    "27-020": "Export the complete matched comparison receipt and check cohort identity, provenance, intervals and exact values.",
    "27-022": "Add exact desktop checks linking every comparison series to its archive or labeled synthetic input receipt.",
    "28-009": "Display matched archived coverage across historical date and multiplier slices with cohort identities and exclusions.",
    "29-007": "Draw residual histograms with full-cohort bin totals from archived matched formula pairs.",
    "29-013": "Persist numeric checkpoints over time. The existing chart displays immutable state transitions.",
    "29-018": "Stress each new historical chart and its interaction controls while offline jobs are active on the same frozen build.",
    "30-002": "Run the approved local LM Studio OpenAI-compatible endpoint with the actual requested model and archive its protocol receipt.",
    "30-003": "Check a real local llama.cpp HTTP server for context limits, stop events and streamed completion.",
    "30-004": "Run the actual Ollama compatibility endpoint on an approved local model and verify streamed and ordinary JSON response framing.",
    "30-005": "Validate an authorized RunPod endpoint's URL, confirmed consent, token handling and response protocol.",
    "30-006": "Exercise an approved vLLM endpoint with selected-context and streaming cancellation fixtures.",
    "30-007": "Validate a specifically authorized remote compatible API over TLS and record model, timeout and redaction observations.",
    "30-012": "Reconcile the configured character budget with provider token limits and test a controlled oversized context response.",
    "31-001": "Include selected structured formula metadata and exercise citations for a known expression on the local mock.",
    "31-004": "Provide a two-archive selection path and verify that the response uses both exact experiment receipts.",
    "31-005": "Exercise the local mock on a rejected verification receipt and inspect the returned citation and reason.",
    "31-006": "Expose exact comparison discrepancies and test the explanation against a deliberately inconsistent synthetic archive.",
    "31-007": "Supply typed interval estimates and verify that the response distinguishes bootstrap, credible and simulation intervals.",
    "31-008": "Verify that the explanation quotes selected quality counts and excludes row-level evidence in a dedicated mock.",
    "31-009": "Expose checked configuration, package and dataset differences from a failed reproduction and test the resulting explanation.",
    "31-010": "Test a documentation request whose output cites archived methods and qualitative limitations without copying private evidence.",
    "31-011": "Add a sanitized bounded diagnostic summary to the opt-in assistant context and verify output redaction.",
    "31-012": "Verify that methodological suggestions preserve preregistered cohorts and distinguish candidate ideas from measured findings.",
    "31-015": "Add adverse prompt and mock output fixtures that attempt fabrication and check the displayed evidence boundaries.",
    "33-003": "Persist a user-stated research objective in the job specification. Current reports derive the objective from the selected study method.",
    "34-001": "Compare equal workloads across worker-thread profiles on the measured i5-12450H and select the fastest responsive profile.",
    "34-002": "Measure application task pool sizes separately from configured BLAS thread counts.",
    "34-003": "Measure serial versus bounded parallel execution throughput and independent numerical agreement.",
    "34-007": "Measure Numba cold and warm performance against the same bounded NumPy kernel before adopting it.",
    "34-012": "Measure the observed CPU profile at several thread counts including 12 threads and document the resulting tradeoff.",
    "34-013": "Benchmark app and ingestion responsiveness alongside Chromium and the offline worker across thread budgets.",
    "35-001": "Validate optional acceleration on the requested RTX 3050 Ti variant with numerical and memory limits.",
    "35-004": "Verify exact CUDA driver, runtime and library compatibility for each eligible optional backend.",
    "35-006": "Publish a tested GPU backend matrix with architecture, supported library versions and CPU fallbacks.",
    "35-007": "Define and verify an automatic device choice using measured end-to-end workload speedups and numerical tolerance.",
    "35-009": "Exercise allocation refusal and CPU fallback using a disposable GPU workload.",
    "36-003": "Measure main process, browsers and worker memory against declared budgets and establish a moderate-use baseline.",
    "36-005": "Exercise the Performance profile with sustained queue work and report effective worker or numerical thread allocation.",
    "36-007": "Validate the optional compute route under the specified GPU, including the CPU fallback and profile behavior.",
    "36-009": "Verify a bounded cache eviction policy or clearly scope the existing SQLite page-cache target.",
    "36-010": "Measure idle sampling and queue polling overhead in the Low resource profile and suppress redundant background work.",
    "36-013": "Implement and test an enforced GPU budget before treating the available telemetry as enforcement.",
    "36-014": "Exercise planned concurrency against coordinated resource limits and concurrent job submissions.",
    "36-015": "Measure aggregate SQLite cache usage across open connections under the same application budget.",
    "39-001": "Run an authorized observation-only session through the exact build and verify durable receipt collection and recovery.",
    "39-002": "Measure sustained live collector uptime with explicit disconnected and intentional stop intervals.",
    "39-008": "Measure recovery duration from an authorized external browser or relay session with an observed interruption.",
    "39-009": "Inject a real write failure in a disposable observation database and verify the recorder counts it without losing pending receipts.",
    "39-014": "Verify the real authorized collector's interruption and resumption across relay and browser restarts.",
    "39-016": "Verify the permission boundary on an authorized provider session using the standard authentication flow.",
    "40-001": "Verify current package vulnerability closure across all shipped entry points and schedule an inventory refresh for newly disclosed advisories.",
    "40-002": "Verify signed patched native dependencies and recheck the frozen dependency tree and renderer launch.",
    "40-005": "Repeat navigation, loopback and sandbox checks after the patched Chromium runtime is bundled.",
    "40-007": "Test redaction at each application logging boundary, including recovered worker and collector error messages.",
    "40-011": "Exercise targeted negative tests for production read-only queries, migrator bounds and experiment write authority.",
    "40-012": "Test file creation, sandboxed fixture paths, malformed names and existing-target refusal across each export and backup entry point.",
    "40-014": "Archive publisher provenance for every bundled runtime dependency beyond the pinned inventory and pip wheel attestation.",
    "41-001": "Finish the remaining V4 workspace controls and verify the full Windows shell by exact-workspace acceptance.",
    "41-013": "Review all packaged workspaces at compact and standard sizes and correct remaining scrolling and report pagination.",
    "42-016": "Organize the expanded statistical and mathematical controls into tested related sub-tabs.",
    "42-017": "Review navigation depth and primary task discoverability across all 15 workspaces on supported display sizes.",
    "42-019": "Verify disabled and empty states per workspace and remove controls or plots without measured or archived data.",
    "43-003": "Show Chrome extension connection and freshness state from observed relay activity and verify reconnect transitions.",
    "43-006": "Expose development quality counts with the exact audit cutoff and evidence age on the dashboard.",
    "43-007": "Expose auditable built-in and user-authored registry counts with versions and update behavior.",
    "43-011": "Show preregistration stage and cutoff status from signed protocol evidence without reading the sealed outcomes.",
    "43-017": "Add the sanitized recent error summary to the dashboard and verify it on a disposable error event.",
    "43-018": "Verify dashboard sections for observation, research, and system measurements independently and distinguish freshness and scope.",
    "45-001": "Add and verify a guided draft flow that validates required method, cohort, assumptions and schedule before queueing.",
    "45-007": "Connect the experiment control to archived per-job resource budgets and show applied limits.",
    "46-011": "Expose test-specific limitations beside the verification result and verify them from independent fixtures.",
    "46-012": "Render measurable check descriptions, expected values, scope and failure explanations as a readable report for each result.",
    "47-001": "Benchmark the active observation collection path during a controlled browser relay workload with GUI sampling.",
    "47-002": "Measure historical paging, filtering and search latency while ingestion and numerical jobs are active.",
    "47-006": "Measure large Markdown, CSV, HTML and PDF export responsiveness separately while the application processes background work.",
    "47-011": "Measure redraw frequency and skip unchanged chart data while preserving selection and axis state.",
    "50-001": "Measure startup for two exact candidates with the same host conditions and identical disposable dataset contents.",
    "50-004": "Measure feature-row loading separately from independent feature replay on matched inputs.",
    "50-009": "Match CPU process sampling across the same workload and fixture in both candidates.",
    "50-010": "Compare private commit and RSS in the same controlled before-and-after workload.",
    "50-011": "Match GPU utilization and workload timing across candidates and account for device transfers explicitly.",
    "50-012": "Measure database write throughput on the same fixture and workload across both exact candidates.",
    "51-012": "Verify the authorized observation-only workflow through a real-provider session.",
    "54-004": "Close the remaining Data Intelligence validation paths for normalization, schema mismatches and corrupted records.",
    "54-009": "Extend complete independent verification to the remaining mathematical methods and task-level acceptance checks.",
    "56-008": "Complete outstanding precision, deterministic reconstruction and matched performance evidence before closing the overall objective.",
    "56-009": "Use the open scientific, usability and release checks in the matrix to finish the remaining platform requirements.",
}


def apply_completion(previous_path, requirements):
    with previous_path.open(encoding="utf-8-sig", newline="") as stream:
        previous = {row["id"]: row for row in csv.DictReader(stream)}
    mapped = {}
    for identifiers, source, test, artifact, limits in GROUPS:
        for raw in identifiers.split():
            key = f"V4-{raw}"
            if key in mapped or previous[key]["status"] != "Partially implemented":
                raise ValueError(f"Unexpected completion disposition for {key}")
            mapped[key] = (source, test, artifact, limits)
    partial = []
    comparison = []
    for row in requirements:
        old = previous[row["id"]]
        if old["description"] != row["description"] or old["status"] != row["status"]:
            raise ValueError(f"The candidate baseline differs for {row['id']}")
        if row["id"] in mapped:
            source, test, artifact, limits = mapped[row["id"]]
            row.update(status="Verified", source_files=source, test_references=test,
                       verification_evidence=artifact, known_limitations=limits)
        if old["status"] == "Partially implemented":
            pending = "" if row["status"] == "Verified" else PENDING_ITEMS[row["id"][3:]]
            partial.append({**row, "previous_status": old["status"], "remaining_work": pending})
        comparison.append({"id": row["id"], "description": row["description"], "previous": old["status"],
                           "current": row["status"], "verification_evidence": row["verification_evidence"]})
    if len(partial) != 301 or len(comparison) != 973:
        raise ValueError("The completeness audit requires the 301-row partial baseline and 973 total rows.")
    return partial, comparison


def validate_receipts(info, receipts, accepted, source, build, reports):
    checks = set(accepted["checks"])
    assert {
        "Daily quality timeline matches the development audit",
        "Filtered quality timeline opens dated gap and feature evidence",
        "Quality timeline exported the selected date range",
        "Archived uncertainty intervals rendered", "Immutable experiment state history rendered",
        "Archived stationarity and change-point diagnostics", "Five supplementary independent controls passed",
        "Loopback inference streamed bounded research context",
        "Formula registry shows mathematical families and metadata",
        "Registry search found the exact archived formula", "Safe formula comparison established exact equivalence",
        "Chart crosshair reports the exact stored plotted value",
        "Measured resource history separates application and worker RSS",
    } <= checks
    required_tests = {
        "test_formula_families_against_50_digit_precision_reference",
        "test_independent_statistics_for_known_alternation_and_disjoint_samples",
        "test_sqlite_snapshot_allows_concurrent_background_commit",
        "test_archived_spectral_window_comparison_uses_the_saved_period",
        "test_non_numeric_stored_feature_is_quarantined",
        "test_shared_cohort_tolerance_and_wilson_agree_with_reference",
        "test_streaming_redacts_split_keys_and_cancels_on_loopback",
        "test_retrospective_controls_and_validly_checksummed_cutoff_contamination",
        "test_registry_preserves_versions_and_only_establishes_safe_equivalence",
        "test_timeline_uses_istanbul_midnight_and_observed_session_boundaries",
        "test_phase2_folds_and_calibration_reconstruct",
        "test_symbolic_fold_receipts_reconstruct_and_adapter_records_program",
        "test_archive_labels_baselines_and_refuses_mismatched_fitted_parameters",
        "test_older_completed_archives_show_missing_ui_metadata_without_hiding_results",
        "test_telemetry_export_reapplies_redaction_for_old_rows",
        "test_polynomial_and_piecewise_and_restricted_expression_grammar",
        "test_endpoint_opt_in_and_sanitized_loopback",
    }
    assert required_tests <= {name.rsplit(".", 1)[-1] for name in reports["cases"]}
    assert source["modules"]["n_crash.studio.v4_stress"]["status"] == "match"
    raw = info(receipts / "exact-stress-1800/benchmark.json")
    assert raw["seconds"] >= 1800 and raw["research_workload"] and raw["loopback_browser_loaded"]
    assert raw["executable_sha256"] == source["executable_sha256"] and raw["build"]["build_sha256"] == build["build_sha256"]
    assert raw["gui_heartbeat_p95_ms"] < 100 and not raw["worker_errors"] and not raw["experiment_failures"]
    assert 0 < raw["gui_heartbeat_p50_ms"] <= raw["gui_heartbeat_p95_ms"] <= raw["gui_heartbeat_p99_ms"]
    assert raw["capture_integrity_schema"] == 13 and raw["research_integrity_schema"] == 4
    assert raw["experiments_completed"] and raw["chart_interactions"] and raw["writes"]
    assert any((item.get("worker") or {}).get("private_commit_bytes") and item["browser"]["children"]
               for item in raw["samples"])
    assert raw["recovery"] == {"worker_exit_injected": True, "lease_expired_events": 1, "job_completed": True}
    hardware = info(receipts / "hardware.json")
    assert "i5-12450H" in hardware["cpu"] and raw["gpu"]["capacity_mib"] == 4096
    assert any(990_000_000_000 < disk["bytes"] < 1_020_000_000_000 and "SSD" in disk["model"]
               for disk in hardware["disks"])
    return raw


def progress_summary(summary):
    current = summary["status_counts"]["Verified"]
    target = ceil(.95 * summary["applicable_rows"])
    return (f"The previous audited baseline verified 614 of 918 applicable requirements. "
            f"This exact candidate verifies {current} of {summary['applicable_rows']} ({summary['verified_percent']:.2f}%). "
            f"The 95% target requires {target} verified rows. {max(0, target - current)} additional verifications are needed. "
            "The partial resolution file records the previous disposition, verified work and remaining checks for all 301 rows. "
            "[Resolution](PARTIAL_REQUIREMENTS_RESOLUTION.csv) · [Comparison](REQUIREMENT_PROGRESS_COMPARISON.csv)")

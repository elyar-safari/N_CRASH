"""Seal the unified coordinator, package, regression and scientific evidence."""

import argparse
import json
from pathlib import Path
import subprocess

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_2_adaptive_research_audit import BACKUP, BACKUP_SHA
from scripts.build_v4_3_data_integrity_audit import encode
from scripts.build_v4_3_scientific_evidence_audit import PRIOR as INTEGRITY, PRIOR_SHA as INTEGRITY_SHA
from scripts.verify_v4_workload_continuity import verify as workload_continuity


PRIOR = Path("N_CRASH_V4_3_SCIENTIFIC_EVIDENCE_AUDIT.zip")
PRIOR_SHA = "49f36330895f444d8dd9eab59a00fb1c6ba5fa14d36e063c0f615d9ef4868c66"
REVISION = "a3fd813513075b2a81c9c5cb49e648a370d87212"
INTEGRITY_RUN = Path("build/v4-3-data-integrity-20261208")


def package_evidence(run, previous):
    before = json.loads(previous["EXECUTABLE_IDENTITY.json"])
    runtime = json_file(run / "package-verification.json")
    candidate = Path(runtime["executable"])
    assert digest(candidate) == runtime["executable_sha256"]
    old = dict(accepted_v4_3=before["v4_3"], **before["preserved_executables"])
    assert all(digest(Path(item["file"])) == item["sha256"] and Path(item["file"]) != candidate for item in old.values())
    assert all(digest(BACKUP / name) == sha for name, sha in BACKUP_SHA.items())
    a = Path(before["v4_3"]["file"]).parent / "_internal"
    b = candidate.parent / "_internal"
    files = {path.relative_to(a) for path in a.rglob("*") if path.is_file()}
    assert files == {path.relative_to(b) for path in b.rglob("*") if path.is_file()}
    unchanged = files - {Path("build-identity.json")}
    assert len(unchanged) == 6322 and all(digest(a / path) == digest(b / path) for path in unchanged)
    build = json_file(b / "build-identity.json")
    assert build["revision"] == REVISION and runtime["external_extension"] == before["chrome_extension_sha256"]
    matched = {key for key, value in runtime["modules"].items() if value["status"] == "match"}
    assert len(matched) == 209 and {"n_crash.research_coordinator", "n_crash.studio.v4_coordinator"} <= matched
    assert not runtime["bundle_only_modules"] and not any(row["status"] == "different" for row in runtime["modules"].values())
    lock = digest(Path("requirements-studio-lock.txt"))
    assert lock == before["dependency_lock_sha256"]
    protected = ("requirements-studio-lock.txt", "main.py", "chrome_extension", "mobile", "n_crash/storage.py", "n_crash/v4_store.py",
                 "n_crash/research_providers.py", "n_crash/research_tools.py", "n_crash/historical_regimes.py", "n_crash/dataset_qualification.py",
                 "n_crash/regime_references.py", "n_crash/v4_math.py", "n_crash/datasets.py", "n_crash/v4_verification.py",
                 "docs/STABILIZATION_RESEARCH_PROTOCOL.md")
    assert not subprocess.check_output(["git", "diff", "--name-only", before["v4_3"]["revision"], "--", *protected]).strip()
    return {"candidate": {"file": str(candidate), "sha256": runtime["executable_sha256"], "source_revision": REVISION,
                          "build_sha256": build["build_sha256"], "signed": False},
            "preserved_candidates": old, "matching_modules": len(matched), "preserved_runtime_files": len(unchanged),
            "dependency_lock_sha256": lock, "preserved_backup_hashes": BACKUP_SHA, "external_extension_sha256": runtime["external_extension"]}


def method_inventory():
    from n_crash.automatic_discovery import METHOD as discovery
    from n_crash.registry_eval import METHOD as registry
    from n_crash.studio.v4_coordinator import METHODS_FOR_HISTORY
    from n_crash.v4_math import METHODS

    rows = ["| Registered method | Dataset minimum | Existing workspace | Declared assumptions and scope |",
            "|---|---:|---|---|"]
    for identifier in METHODS_FOR_HISTORY:
        item = METHODS[identifier]
        route = "Formula Laboratory / Registry" if identifier == registry else "Formula Laboratory / Automatic Discovery" if identifier == discovery else "Experiment Manager"
        rows.append(f"| {item.title} | {item.minimum:,} | {route} | {item.assumption} |")
    return ("# Mathematical method inventory\n\n"
            "The selector reads the registered definitions and reports sample-size availability. A compatible sample count opens the existing method configuration. "
            "The selected method and its independent checks determine the scope of any inference.\n\n" + "\n".join(rows) + "\n")


def documents(native, workload, controls, real_review, benchmark_warnings):
    study_rows = "\n".join(f"| {name.capitalize()} | {row['preflight']['status']} | {row['version']['assessment']['status']} |"
                           for name, row in controls["controls"].items())
    gui_checks = "\n".join(f"- {step}" for step in native["checks"])
    return {
        "RESEARCH_COORDINATOR_ARCHITECTURE.md": """# Research Coordinator architecture

The coordinator is a sidebar workspace with a Dashboard shortcut. A selected
immutable development snapshot drives qualification, method availability,
study inspection, hypothesis versions and related historical AI archives.
Background pools perform SQLite inspection and approval preparation. The
existing Experiment Manager worker owns numerical calculation and scheduling.
Scientific Verification owns numerical replay and its immutable receipt.

The coordinator carries the same cohort and registered method to Experiment
Manager. Formula Registry and Automatic Discovery open their current
Formula Laboratory controls, where historical dataset and execution mode
remain explicit selections. The Codex links open the existing AI Research
Center on a verified regime aggregate or a frozen quality summary.

Hypotheses live in the separate `research-v4/hypotheses.sqlite3` sidecar. Its
version and assessment tables are checksummed and append-only. Capture,
mathematical research, AI and mobile database schemas retain their previous
versions. No new mathematical engine or provider adapter was introduced.
""",
        "MATHEMATICAL_METHOD_INVENTORY.md": method_inventory(),
        "HYPOTHESIS_REGISTRY_VERIFICATION.md": f"""# Hypothesis registry verification

Each version stores the question, immutable dataset checksum and cutoff,
assumptions, proposed relationship, supporting evidence, alternatives,
limitations and optional archived AI provenance. Revisions retain previous
wording and any rejection or assessment. SQLite rejects replacement, update
and delete. A read verifies the canonical record checksum.

A proposal may be documented without a test. A registered inference test
requires a never-queued regime draft on the same frozen dataset. The version
stores the exact configuration digest, fixed endpoint, direction and the
existing Holm threshold. Each draft can be bound to one version. Assessment
checks the recorded queue time and calculation and verification hashes.
The free-text hypothesis and any unrelated effect remain untested.

| Exact-package fixture | Preflight | Archived assessment |
|---|---|---|
{study_rows}

The additional Python controls cover opposite direction, unavailable
verification, stale revisions, integrity tampering and an explicit rejection
that remains visible after revision. A nonsignificant test records insufficient
evidence. Independent receipt integrity cannot establish an AI suggestion.
""",
        "DATA_QUALIFICATION_INTEGRATION.md": """# Data qualification integration

The dashboard reads the V4.3 versioned qualification with eligible count,
receipt links, exclusions, per-session coverage, retained continuity and
unknown completeness. Method options use existing sample-size requirements.
Regime draft review exposes window counts, same-session pairs, and a reason
for unavailable inference before calculation starts. A structurally eligible
design still requires the existing synthetic controls and documented assumptions.

The approved historical archive still has 256 observations on each side and
zero matched pairs at all registered lengths. The qualified 19,390 records and
frozen exclusions remain preserved. Identifier steps supply no verified missing
round count. The cohort cutoff and prospective seal are unchanged.
""",
        "CODEX_RESEARCH_WORKFLOW.md": """# Codex research workflow

The same isolated official CLI, permission settings and MCP broker remain in
place. The coordinator asks for independently testable hypotheses in the
bounded structured response. Its one-call preview binds the verified aggregate,
the request to propose hypotheses, and the `statistical_assumptions` tool with
typed empty arguments. Exact approval is required. There is no automatic
paid retry. Archived findings and reported provider usage are displayed locally.

The exact package reopened the prior authenticated synthetic, historical and
quality archives. The historical interpretations remain scientifically
unverified. The local coordinator fixture exercised the actual packaged MCP
process and confirmed that a mismatched approval and spent approval are rejected.
No new external request was submitted for this phase.
""",
        "SCIENTIFIC_VERIFICATION_REPORT.md": """# Scientific verification report

The dashboard distinguishes independent numerical reconstruction, eligibility
under the declared retrospective design, insufficient evidence, and rejected
or unverified hypotheses. A generic AI explanation cannot be promoted by an
archive restart or tool receipt. Hypothesis assessment relies on the existing
verified regime output and Holm endpoint criteria.

The previous 2,016 descriptive checks, eight independent numerical comparisons,
48 reference pairs and 288 evaluation pairs are preserved with their trial
receipts. The selective-removal controls demonstrate how a descriptive contrast
can appear under the same outcome law. All previous negative Bayesian, CUSUM
and PELT results retain their original evidence and exploratory status.
""",
        "GUI_ACCEPTANCE.md": f"""# GUI acceptance

The exact separately packaged application passed {len(native['checks'])} native
desktop checks at {native['heartbeat_ms_p95']:.2f} ms GUI heartbeat p95. The
acceptance reproduced startup contention in a routed Codex review. The popup
now loads the routed archive once, and immediate preview preparation passed
on the corrected Windows package. A fresh continuous workload verified that
package afterward.

The exact package also opened the frozen {real_review['retained_observations']['valid_completed']:,}-observation development cohort
on disposable copies. Its verified historical study remains descriptive with
zero matched blocks. The native Coordinator and AI Research Center reopened
the same authenticated V4.3 quality report with the prior usage and the
scientifically unverified label. The copied archive tables and frozen snapshot
matched the originals after closing the app.

{gui_checks}
""",
        "TEST_RESULTS.md": f"""# Test results

- Python. 841 passed, preserving all 835 earlier identities and adding six focused controls.
- JavaScript. Four passed.
- Continuous Windows workload. {workload['seconds']:.3f} seconds and {workload['gui_heartbeat_p95_ms']:.2f} ms GUI heartbeat p95 across {workload['gui_heartbeat_samples']:,} samples.
- All {workload['experiment_acceptance']['eligible']} eligible jobs completed and exported. The run included lease recovery, chart actions, cancellation and {workload['ai_research_workload']['sessions_verified']} local provider fixture sessions.
- Numerical diagnostics. {benchmark_warnings} convergence warnings were emitted during the sustained run. The raw diagnostics are included.
- Exact package. 209 matching project modules and 6,322 unchanged inherited runtime files.
- Companion packaging. The six companion-only modules remain in the separate mobile build.
""",
        "REMAINING_LIMITATIONS.md": """# Remaining limitations

- Capture completeness and the historical missingness mechanism remain unknown. Historical conclusions are scoped to retained observations.
- Registered endpoint assessment covers the specific retrospective comparison. Local preregistration records when the exact draft was bound. It cannot establish observer blinding or control repeated study, dataset or window choices.
- Algebraic or scientific verification of new general AI claims requires a separately designed independent control. The registry can preserve general proposals with no registered test.
- The matched-block hypothesis assessment currently supports the registered regime endpoints. Other existing mathematical methods retain their own Scientific Verification workflow.
- The coordinator-specific outbound request was exercised with the packaged MCP broker offline. The preserved authenticated reports establish earlier real provider acceptance. A new coordinator request requires its own exact approval.
""",
    }


def assemble(run):
    previous = read_sealed_zip(PRIOR, PRIOR_SHA, 28)
    integrity = read_sealed_zip(INTEGRITY, INTEGRITY_SHA, 35)
    package = package_evidence(run, previous)
    candidate = package["candidate"]["sha256"]
    candidate_path = Path(package["candidate"]["file"])
    bench = json_file(run / "continuous-workload/benchmark.json")
    continuity = workload_continuity(run)
    terminal = json_file(run / "continuous-exit.json")
    loaded = json_file(run / "loaded-native-modules.json")
    assert candidate == bench["executable_sha256"] == continuity["executable_sha256"] == loaded["executable_sha256"]
    assert {"_internal/Qt6Core.dll", "_internal/Qt6WebEngineCore.dll"} <= loaded["modules"].keys()
    assert all(digest(candidate_path.parent / file) == sha for file, sha in loaded["modules"].items())
    assert bench["build"]["revision"] == REVISION and bench["gui_heartbeat_p95_ms"] < 100 and not bench["window_closed_early"]
    assert terminal["fixture_unchanged"] and terminal["released_temporary_awake_request"] and not terminal["exit"]
    assert not any(bench[key] for key in ("application_errors", "worker_errors", "experiment_failures"))
    assert bench["chart_interactions"] and bench["report_exports"] and bench["loopback_browser_loaded"]
    assert bench["experiment_acceptance"]["unfinished_eligible"] == bench["experiment_acceptance"]["unexported_eligible"] == 0
    assert bench["recovery"]["job_completed"] and bench["recovery"]["lease_expired_events"] == 1
    ai_bench = bench["ai_research_workload"]
    assert ai_bench["sessions_verified"] >= 6 and ai_bench["archive_integrity"] == ai_bench["network_requests"] == 0
    regime = json_file(run / "sustained-regime-receipt.json")
    monitor = (run / "continuous-monitor.jsonl").read_bytes()
    samples = [json.loads(line) for line in monitor.splitlines()]
    assert {row["pid"] for row in samples} == {regime["desktop_pid"]}
    first_visible = next(index for index, row in enumerate(samples) if row["visible_windows"])
    assert samples[first_visible]["elapsed"] < 45 and all(row["visible_windows"] for row in samples[first_visible:])
    continuity.update(pid=regime["desktop_pid"], first_observed_visible_seconds=samples[first_visible]["elapsed"])
    assert regime["executable_sha256"] == candidate and regime["frozen_fixture_unchanged"] and regime["cancelled_result"] is None
    assert regime["cancellation_events"][-2:] == ["cancelling", "cancelled"]
    export = run / f"sustained-regime-export-{regime['verified_experiment'][:8]}.json"
    reloaded = json_file(export)
    assert reloaded["verification"]["passed"] and reloaded["result_sha256"] == regime["result_sha256"]
    py = (run / "full.xml").read_bytes()
    assert (run / "full-exit.txt").read_text().strip() == "0"
    current, baseline = test_ids(py), test_ids(previous["PYTHON_JUNIT.xml"])
    assert len(baseline) == 835 and baseline <= current and len(current) == 841
    js = (run / "javascript.log").read_bytes()
    assert b"pass 4" in js and b"fail 0" in js
    native = json_file(run / "packaged-native/native-regime-acceptance.json")
    source = json_file(run / "source-native/native-regime-acceptance.json")
    assert all((run / name).read_text().strip() == "0" for name in ("source-native-exit.txt", "packaged-native-exit.txt"))
    assert native["checks"] == source["checks"] and len(native["checks"]) == 41
    assert native["heartbeat_ms_p95"] < 100 and native["provider_attempts"] == 0
    preview = json_file(run / "packaged-native/coordinator-approval-preview.json")
    assert preview["outbound_evidence"]["hypothesis_request"] and preview["provider_order"] == ["codex"]
    assert "fixture" not in preview["outbound_evidence"] and "approved_source_review" not in preview["outbound_evidence"]
    exact = json_file(run / "exact-coordinator-evidence.json")
    assert exact["package_sha256"] == candidate and len(exact["prior_archives"]) == 3
    assert exact["offline_coordinator_review"]["external_attempts"] == 0 and exact["offline_coordinator_review"]["approval_reuse_rejected"]
    real_review = json_file(run / "real-desktop-review.json")
    assert real_review["package_sha256"] == candidate and real_review["archive_session"] == exact["prior_archives"]["quality"]["session"]
    assert real_review["archive_scientific_status"] == "unverified" and real_review["new_provider_attempts"] == 0
    assert real_review["frozen_snapshot_matches_original"] and real_review["historical_inference"]["status"] == "descriptive_only"
    assert real_review["capture_completeness"] == "unknown" and not any(real_review["historical_inference"]["matched_complete_pairs"].values())
    science = json.loads(previous["SYNTHETIC_CONTROL_SUMMARY.json"])
    assert science["integrity"]["scalar_descriptive_checks"] == 2016
    stderr = (run / "continuous.err.log").read_bytes()
    contents = {name: value.encode() for name, value in documents(native, bench, exact, real_review, stderr.count(b"ConvergenceWarning")).items()}
    contents.update({"EXECUTABLE_VERIFICATION.json": encode(package), "FULL_SUSTAINED_BENCHMARK.json": encode(bench),
                     "WORKLOAD_CONTINUITY.json": encode(continuity), "WORKLOAD_EXIT.json": encode(terminal),
                     "WORKLOAD_LOADED_MODULES.json": encode(loaded), "WORKLOAD_MONITOR.jsonl": monitor, "WORKLOAD_DIAGNOSTICS.log": stderr,
                     "SUSTAINED_REGIME_RECEIPT.json": encode(regime), "SUSTAINED_REGIME_EXPORT.json": export.read_bytes(),
                     "EXACT_PACKAGED_COORDINATOR_EVIDENCE.json": encode(exact), "PACKAGED_REAL_COORDINATOR_REVIEW.json": encode(real_review),
                     "PACKAGED_PROJECT_MODULES.json": (run / "package-verification.json").read_bytes(),
                     "PYTHON_JUNIT.xml": py, "JAVASCRIPT_TESTS.log": js,
                     "REGRESSION_IDENTITIES.json": encode({"previous": len(baseline), "current": len(current), "added": sorted(current - baseline)}),
                     "V4_3_PROGRESS.md": Path("V4_3_PROGRESS.md").read_bytes(), "DATASET_QUALIFICATION_REPORT.json": integrity["DATASET_QUALIFICATION_REPORT.json"]})
    for name in ("HISTORICAL_DESCRIPTIVE_REPLAY.json", "SYNTHETIC_CONTROL_PROTOCOL.md", "SYNTHETIC_CONTROL_SUMMARY.json",
                 "SYNTHETIC_CONTROL_TRIALS.json", "v4_2/PREVIOUS_DETECTOR_RESULTS.json", "v4_2/PREVIOUS_BAYESIAN_NEGATIVE_CONTROL.json",
                 "v4_2/SYNTHETIC_CONTROL_RESULTS.json", "AUTHENTICATED_CODEX_RESULT.json"):
        contents[f"prior/{Path(name).name}"] = previous[name]
    for name in ("native-regime-acceptance.json", "coordinator-qualification.png", "coordinator-hypothesis.png", "coordinator-approval-preview.json"):
        contents[f"native/{name}"] = (run / "packaged-native" / name).read_bytes()
    return write_archive(Path("N_CRASH_V4_3_UNIFIED_RESEARCH_AUDIT.zip"), contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    checksum, files = assemble(parser.parse_args().run)
    print(json.dumps({"sha256": checksum, "payload_files": files}))

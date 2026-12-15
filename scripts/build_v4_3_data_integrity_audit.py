"""Verify and seal the V4.3 historical data-integrity and release evidence."""

import argparse
import json
from pathlib import Path
import subprocess

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_2_adaptive_research_audit import BACKUP, BACKUP_SHA
from scripts.verify_v4_workload_continuity import verify as verify_continuity


BASELINE_ZIP = Path("N_CRASH_V4_2_STATISTICAL_RELIABILITY_AUDIT.zip")
BASELINE_SHA = "309c982c9dd57e2c3061517f1b0c507cf70d4ad0ae0336dc45f7c28f01929528"


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def package_evidence(run, prior):
    baseline = json.loads(prior["EXECUTABLE_VERIFICATION.json"])
    previous = {key: baseline[key] for key in ("reliability_candidate", "previous_v4_2", "previous_v4_2_usability", "v4_1_rollback")}
    for item in previous.values():
        assert digest(Path(item["file"])) == item["sha256"]
    for name, expected in BACKUP_SHA.items():
        assert digest(BACKUP / name) == expected
    package = json_file(run / "package-verification.json")
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"] and all(Path(item["file"]) != executable for item in previous.values())
    first = Path(previous["reliability_candidate"]["file"]).parent / "_internal"
    second = executable.parent / "_internal"
    runtime = {file.relative_to(first) for file in first.rglob("*") if file.is_file()}
    assert runtime == {file.relative_to(second) for file in second.rglob("*") if file.is_file()}
    unchanged = runtime - {Path("build-identity.json")}
    assert len(unchanged) == 6322 and all(digest(first / path) == digest(second / path) for path in unchanged)
    previous_package = json_file(Path("build/v4-2-statistical-reliability-20261208/package-verification.json"))
    assert package["external_extension"] == previous_package["external_extension"]
    assert len([item for item in package["modules"].values() if item["status"] == "match"]) == 207
    assert package["modules"]["n_crash.dataset_qualification"]["status"] == "match"
    assert not package["bundle_only_modules"] and not any(item["status"] == "different" for item in package["modules"].values())
    identity = json_file(second / "build-identity.json")
    protected = ("requirements-studio-lock.txt", "n_crash/datasets.py", "n_crash/feed_rounds.py", "n_crash/storage.py",
                 "n_crash/historical_regimes.py", "n_crash/regime_references.py", "n_crash/temporal_diagnostics.py",
                 "n_crash/research_providers.py", "n_crash/research_mcp.py", "docs/STABILIZATION_RESEARCH_PROTOCOL.md",
                 "chrome_extension", "mobile")
    assert not subprocess.check_output(["git", "diff", "--name-only", previous["reliability_candidate"]["revision"], "--", *protected]).strip()
    lock = digest(Path(protected[0]))
    assert lock == baseline["unmodified_dependency_lock_sha256"]
    return {"v4_3": {"file": str(executable), "sha256": package["executable_sha256"], "revision": identity["revision"],
                     "build_sha256": identity["build_sha256"], "signed": False},
            "preserved_executables": previous, "packaged_source_match_count": 207,
            "runtime_files_unchanged": len(unchanged), "dependency_lock_sha256": lock,
            "backup_sha256": BACKUP_SHA, "chrome_extension_sha256": package["external_extension"]}


def documents(source, report, ai, controls, bench, native, preserved, tests):
    counts, clocks = report["observations"], source["source_provider_clocks"]
    retained_time = report["timestamps"]
    windows = source["historical"]["window_quality"]["windows"]
    exclusion_rows = "\n".join(f"| {key.replace('_', ' ')} | {value:,} |" for key, value in counts["exclusions"].items())
    control_rows = "\n".join(
        f"| {name.replace('_', ' ')} | {value['observations']['valid_completed']} | "
        f"{', '.join(f'{key} ({count})' for key, count in value['observations']['exclusions'].items()) or 'none'} | "
        f"{len(value['coverage']['sessions'])} | {value['coverage']['identifier_discontinuities']} | "
        f"{value['timestamps']['receipt_order_reversals']} | {value['verified_comparison']['status'].replace('_', ' ')} |"
        for name, value in controls.items())
    steps = source["same_session_identifier_steps"]
    return {
        "DATA_CONTRACT_INVENTORY.md": """# Data contract inventory

| Contract | Recorded evidence | Qualification boundary |
|---|---|---|
| SignalR transport | Incoming invocation target and typed arguments | Transport specification leaves game fields to the application. |
| Chrome projection | `telemetry.mjs` retains bounded `l`, `f` and `ts` for the recognized lifecycle messages | Browser observation remains passive. Provider timing and identifier allocation have no verified public contract in the reviewed material. |
| Round lifecycle | `feed_rounds.py` maps `OnStart`, `OnCrash`, `OnStage` and registration history into the existing tables | A registration result lacks the corroborating clocks and receipt required for a completed development observation. |
| Capture receipt | `tab_capture.py` stores relay receipt UTC separately from browser monotonic timing and optional relay delay | Receipt establishes local availability. Browser monotonic time supplies no absolute game time. |
| Storage identity | Capture messages are keyed by session, connection and sequence. Parsed events include a message-local ordinal. A stored round uses session and `feed-l`. | Repeated transport messages and repeated cross-session round observations are distinct evidence. |
| Frozen snapshot | `datasets.py` binds ordered observations, cutoff, dispositions, original receipt links where available, schema and digest | The V4.3 report is derived read-only. Legacy manifests retain their reported evidence scope. |
| Historical comparison | `historical_regimes.py` registers disjoint windows, same-session blocks and independent verification | Available inference remains conditional on declared statistical assumptions. |

The audit used the authorized restored capture and existing development
sidecar. The extension, capture contract, qualifier, statistical engines and
capture and research schemas retain their previous implementations.
[SignalR Hub Protocol](https://github.com/dotnet/aspnetcore/blob/main/src/SignalR/docs/specs/HubProtocol.md)
""",
        "HISTORICAL_DATA_QUALITY.md": f"""# Historical data quality

Read-only requalification reproduced {counts['valid_completed']:,} immutable
development observations from {counts['scoped_source_records']:,} scoped
round records through the exclusive cutoff. The original capture, research
sidecar and historical AI archive retained their SHA-256 digests.

| Frozen exclusion reason | Records |
|---|---:|
{exclusion_rows}

The {clocks['sessions_with_scoped_round_rows']} sessions with scoped round rows
yielded {len(report['coverage']['sessions'])} sessions with eligible observations.
The time and identity checks found {report['coverage']['timing_discontinuities']}
same-session timing disruptions and {report['coverage']['identifier_discontinuities']:,}
identifier discontinuities across retained observations. The qualification
JSON includes observed session boundaries and retained counts. Capture
completeness and the number of missing rounds remain unknown.

The approved windows each contain {windows[0]['count']} eligible observations.
Their longest uninterrupted runs contain {windows[0]['longest_run']} and
{windows[1]['longest_run']} observation each. The frozen comparison has zero
matched blocks at 8, 16 and 32 rounds and remains descriptive.
""",
        "ROUND_IDENTITY_SEMANTICS.md": f"""# Round identity semantics

The capture parser treats `l` as a positive integer that can be represented
exactly by JavaScript. The application projects it as `feed-l` and uses the
same-session incoming `OnCrash` receipt with the same normalized multiplier.
Equal multipliers on distinct identities remain distinct observations.
Duplicate cross-session observations require agreeing start, completion and
result. The existing qualifier keeps the earliest matching local receipt.
Conflicting records for the same identity are quarantined.

Within retained sessions the audit observed {steps.get('adjacent_plus_one', 0):,}
steps of exactly one, {steps.get('forward_skip', 0):,} larger positive steps,
{steps.get('decrease', 0)} decreases, and {steps.get('equal', 0)} equal steps.
These are identity diagnostics. The documented application and transport
contracts establish no sequential provider counter and no historical
missing-round count. Existing conservative blocks were preserved.
""",
        "TIMESTAMP_INTEGRITY_REPORT.md": f"""# Timestamp integrity

| Clock evidence in the scoped source | Records |
|---|---:|
| Unstored provider start | {clocks['provider_start_absent']:,} |
| Unstored provider completion | {clocks['provider_completion_absent']:,} |
| Both provider clocks unstored | {clocks['both_provider_clocks_absent']:,} |
| Stored start before cutoff | {clocks['starts_before_cutoff']:,} |
| Stored completion before cutoff | {clocks['completions_before_cutoff']:,} |
| Unusable timestamp representation in either stored column | {clocks['start_unusable'] + clocks['completion_unusable']:,} |

The raw-column counts overlap. The frozen 2,598 timestamp exclusions are a
separate disposition assigned by the existing qualifier. A start with a
missing recorded completion can also lack a completion clock. No timestamps
were imputed. For retained rows every local receipt is linked and follows
its own completion after the start. The median apparent lag was
{retained_time['receipt_lag_median_seconds']:.6f} s and the maximum was
{retained_time['receipt_lag_maximum_seconds']:.6f} s. These figures compare
stored clocks. They do not establish synchronization or network latency.

There were {retained_time['receipt_order_reversals']} receipt-order reversals
within retained historical sessions. A valid reversed receipt in the
synthetic fixture is identified separately from impossible chronology,
which is quarantined. Availability still follows the original strict cutoff.
""",
        "DATASET_QUALIFICATION_REPORT.md": f"""# Dataset qualification report

The deterministic `{report['version']}` report is keyed to the immutable
snapshot and hashed without altering its manifest or admission rules.
The snapshot and registered retained continuity are independently
reconstructed. Frozen exclusions are reconciled, and the separate capture
replay checks the historical source evidence. The approved comparison retains
a passing independent numerical receipt and a `descriptive_only` qualification.

A comparison can qualify under declared assumptions after an independent
receipt confirms the exact result and the existing observation, session,
block, coverage and synthetic-control gates pass. Eligibility is scoped to
that comparison. Capture completeness and historical exchangeability remain
unestablished. Data Intelligence shows snapshot qualification and its export.
Experiment Manager shows the qualification for a specific comparison.

| Disposable control | Completed | Recorded exclusions | Retained sessions | Identity discontinuities | Receipt-order reversals | Verified comparison qualification |
|---|---:|---|---:|---:|---:|---|
{control_rows}

The separately verified complete comparison passes the registered gates.
An internal loss from missing timestamps, missing completions or invalid
chronology leaves the affected comparison descriptive. Nonsequential
identifiers also leave it descriptive under the registered adjacency rule.
The verified disconnected comparison remains descriptive with no cross-session
blocks. Reconciled duplicates and a valid local receipt-order reversal can
preserve conditional eligibility. The conflicting identity is quarantined
in both source sessions. The remaining eligible observations can qualify for
the registered comparison when its selected windows remain uninterrupted.

The exact Windows workspace displayed the real frozen qualification as
descriptive only, with its independent measurement receipt and unknown
capture completeness. An isolated database comparison verified that the
original and disposable archive records were identical.
""",
        "HISTORICAL_RESEARCH_LIMITATIONS.md": """# Historical research limitations

- Capture completeness, provider identifier allocation and historical exchangeability remain unknown. Independently reconstructed measurements remain scoped to retained observations.
- The current historical windows cannot support the registered matched-block inference. New comparisons require independently defensible windows and existing qualification rules.
- The prior Bayesian, CUSUM and PELT results are preserved byte for byte. Detector alarms remain exploratory. The rejected zero-power Bayesian calibration and the alternative rank calibration remain outside production.
- The prospective cohorts remain sealed. Any detector revision requires its own preregistered independent calibration and evaluation with explicit false-positive, power and coverage targets.
- Observed statistical patterns do not establish the underlying server algorithm or future forecasting accuracy. Existing retrospective and betting-data requirements remain in force.
""",
        "CODEX_RESEARCH_ACCEPTANCE.md": f"""# Codex data-quality research acceptance

The exact V4.3 package reconstructed the previous approved historical archive
`{ai['historical_approved_session']}` offline. Its prior authenticated execution
receipt is preserved. V4.3 prepared a separate bounded quality-summary
workflow with explicit approval, Codex-only execution, one attempt and a fixed
statistical-assumptions tool. The existing runner and isolated profile were
preserved. The new request carries aggregate counts, timing summaries,
digests and declared limits. The broker starts with the one approved tool's
snapshot and rejects changed arguments. The existing desktop approval gate
stays locked until the user explicitly approves the preview.

The local acceptance mock used the exact packaged MCP process and persisted
its typed empty arguments and matching tool digests. The new quality archive
reopened with independently reconstructed archive evidence and an unverified
scientific interpretation. The prior authenticated archive was reopened from
a copy. V4.3 made zero external submissions. Real provider execution for the
new V4.3 summary remains untested and requires a newly approved exact preview.
""",
        "TEST_RESULTS.md": f"""# Regression and Windows acceptance

- Python. {tests} passed, retaining all 823 V4.2 identities and adding 12 focused qualification tests.
- JavaScript. All four extension tests passed.
- Native source and packaged desktop. {len(native['checks'])} packaged checks passed at {native['heartbeat_ms_p95']:.2f} ms p95. These cover qualification display, verified design scope, report export, the exact approval preview and archived knowledge status.
- Test environment. The initial full run passed 834 tests and could not import ReportLab in one PDF-export test. The locked ReportLab 5.1.2 overlay restored the test environment. The isolated PDF regression and the corrected full run passed. No application code or dependency lock changed for this correction.
- Packaged sustained workload. {bench['seconds']:.3f} seconds at {bench['gui_heartbeat_p95_ms']:.2f} ms GUI heartbeat p95 across {bench['gui_heartbeat_samples']:,} samples. It performed {bench['chart_interactions']:,} chart interactions, completed and exported all {bench['experiment_acceptance']['eligible']} eligible jobs, and independently verified {bench['ai_research_workload']['sessions_verified']} local AI fixture archives. Lease recovery and cancellation passed.
- Executable. {preserved['packaged_source_match_count']} project modules match source, {preserved['runtime_files_unchanged']} inherited runtime files retain their SHA-256 digests, and the four accepted rollback/candidate executables and prior backups were verified.
""",
    }


def assemble(run):
    prior = read_sealed_zip(BASELINE_ZIP, BASELINE_SHA, 38)
    package = package_evidence(run, prior)
    identity = package["v4_3"]
    continuity = verify_continuity(run)
    bench = json_file(run / "continuous-workload/benchmark.json")
    exit_receipt = json_file(run / "continuous-exit.json")
    loaded = json_file(run / "loaded-native-modules.json")
    assert bench["build"]["revision"] == identity["revision"] and not bench["window_closed_early"]
    assert bench["executable_sha256"] == loaded["executable_sha256"] == continuity["executable_sha256"] == identity["sha256"]
    assert {"_internal/Qt6Core.dll", "_internal/Qt6WebEngineCore.dll"} <= loaded["modules"].keys()
    assert bench["gui_heartbeat_p95_ms"] < 100 and bench["gui_heartbeat_samples"] > 25_000 and bench["chart_interactions"]
    assert not any(bench[key] for key in ("worker_errors", "experiment_failures", "application_errors"))
    assert exit_receipt["fixture_unchanged"] and exit_receipt["released_temporary_awake_request"]
    assert bench["recovery"]["job_completed"] and bench["recovery"]["lease_expired_events"] == 1
    assert bench["experiment_acceptance"]["eligible"] and not bench["experiment_acceptance"]["unfinished_eligible"]
    assert not bench["experiment_acceptance"]["unexported_eligible"]
    local_ai = bench["ai_research_workload"]
    assert local_ai["sessions_verified"] >= 6 and local_ai["network_requests"] == local_ai["archive_integrity"] == 0
    regime = json_file(run / "sustained-regime-receipt.json")
    assert regime["executable_sha256"] == identity["sha256"] and regime["cancelled_result"] is None
    assert regime["frozen_fixture_unchanged"] and regime["cancellation_events"][-2:] == ["cancelling", "cancelled"]
    regime_export = run / f"sustained-regime-export-{regime['verified_experiment'][:8]}.json"
    verified = json_file(regime_export)
    assert verified["result_sha256"] == regime["result_sha256"] and verified["verification"]["passed"]
    assert verified["verification"]["verification_sha256"] == regime["verification_sha256"]
    before = test_ids(prior["PYTHON_JUNIT.xml"])
    py = (run / "full-verified.xml").read_bytes()
    after = test_ids(py)
    assert len(before) == 823 and before <= after and len(after) == 835
    pdf = (run / "pdf-harness-recheck.xml").read_bytes()
    assert test_ids(pdf) == {("tests.test_v4_experiments", "test_archived_visuals_and_pdf_export")}
    assert b"No module named 'reportlab'" in (run / "full-enabled.log").read_bytes()
    js = (run / "javascript.log").read_bytes()
    assert b"pass 4" in js and b"fail 0" in js
    native = json_file(run / "packaged-native/native-regime-acceptance.json")
    source_native = json_file(run / "source-native/native-regime-acceptance.json")
    assert len(native["checks"]) == 28 and native["checks"] == source_native["checks"] and native["heartbeat_ms_p95"] < 100
    assert native["provider_attempts"] == source_native["provider_attempts"] == 0
    source = json_file(run / "historical-source-replay.json")
    report = json_file(run / "dataset-qualification.json")
    ai = json_file(run / "offline-quality-review-evidence.json")
    desktop = json_file(run / "real-desktop-review.json")
    controls = json_file(run / "synthetic-collection-controls.json")
    assert source["originals_unchanged"] and report["observations"]["scoped_source_records"] == 22101
    assert report["observations"]["valid_completed"] == 19390 and report["qualification"]["status"] == "descriptive_only"
    assert report["qualification"]["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
    assert report["coverage"]["capture_completeness"] == "unknown" and report["coverage"]["missing_round_count"] is None
    assert desktop["package_sha256"] == identity["sha256"] and desktop["qualification_sha256"] == report["qualification_sha256"]
    assert desktop["original_and_cloned_frozen_records_equal"] and desktop["new_external_attempts"] == 0
    assert ai["package_sha256"] == identity["sha256"] and ai["packaged_report_matches_source"]
    assert ai["new_external_attempts"] == 0 and ai["local_fixture_attempts"] == 1 and ai["scientific_classification"] == "unverified"
    assert ai["offline_tool_rejected_unapproved_arguments"] and ai["archive_reconstruction"]["status"] == "independently_reconstructed"
    approved_tool, = json_file(run / "offline-approved-tools.json")
    tool_receipt, = [json.loads(line) for line in (run / "offline-approved-tools.calls").read_text(encoding="utf-8").splitlines()]
    arguments = approved_tool["payload"]["request"]["arguments"]
    assert arguments == {} and tool_receipt["name"] == "statistical_assumptions"
    assert tool_receipt["input_sha256"] == tool_receipt["result_sha256"] == approved_tool["sha256"]
    assert ai["structured_report"]["tool_calls"] == [tool_receipt]
    assert len(controls) == 9 and all(item["snapshot_unchanged"] and item["verified_comparison"]["independent_comparison_receipt"]
                                      for item in controls.values())
    contents = {name: value.encode() for name, value in documents(source, report, ai, controls, bench, native, package, len(after)).items()}
    contents.update({"EXECUTABLE_VERIFICATION.json": encode(package), "FULL_SUSTAINED_BENCHMARK.json": encode(bench),
                     "WORKLOAD_CONTINUITY.json": encode(continuity), "WORKLOAD_EXIT.json": encode(exit_receipt),
                     "WORKLOAD_LOADED_MODULES.json": encode(loaded), "WORKLOAD_MONITOR.jsonl": (run / "continuous-monitor.jsonl").read_bytes(),
                     "SUSTAINED_REGIME_RECEIPT.json": encode(regime), "SUSTAINED_REGIME_EXPORT.json": regime_export.read_bytes(),
                     "DATASET_QUALIFICATION_REPORT.json": encode(report), "HISTORICAL_SOURCE_REPLAY.json": encode(source),
                     "PACKAGED_REAL_DATASET_REVIEW.json": encode(desktop),
                     "SYNTHETIC_COLLECTION_CONTROLS.json": encode(controls), "CODEX_OFFLINE_MCP_AND_ARCHIVE.json": encode(ai),
                     "CODEX_MCP_TYPED_RECEIPT.json": encode(dict(tool_receipt, arguments=arguments, origin="offline fixture")),
                     "PYTHON_JUNIT.xml": py, "JAVASCRIPT_TESTS.log": js, "PDF_SOURCE_HARNESS_RECHECK.xml": pdf,
                     "REGRESSION_IDENTITIES.json": encode({"previous": len(before), "current": len(after), "added": sorted(after - before)}),
                     "V4_3_PROGRESS.md": Path("V4_3_PROGRESS.md").read_bytes()})
    for name in ("SYNTHETIC_CONTROL_RESULTS.json", "prior/PREVIOUS_DETECTOR_RESULTS.json", "prior/PREVIOUS_BAYESIAN_NEGATIVE_CONTROL.json",
                 "prior/HISTORICAL_CODEX_APPROVED_MCP_RECEIPT.json"):
        contents[f"v4_2/{Path(name).name}"] = prior[name]
    for name in ("native-regime-acceptance.json", "dataset-qualification.png", "regime-dataset-qualification.png", "quality-approval-preview.json"):
        contents[f"native/{name}"] = (run / "packaged-native" / name).read_bytes()
    return write_archive(Path("N_CRASH_V4_3_DATA_INTEGRITY_AUDIT.zip"), contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    checksum, count = assemble(parser.parse_args().run)
    print(json.dumps({"sha256": checksum, "payload_files": count}))

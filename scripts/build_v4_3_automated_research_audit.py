"""Seal automated plan implementation and exact Windows acceptance evidence."""

import argparse
import json
from pathlib import Path
import subprocess

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_2_adaptive_research_audit import BACKUP
from scripts.build_v4_3_data_integrity_audit import encode
from scripts.verify_v4_workload_continuity import verify


BASELINE = Path("N_CRASH_V4_3_UNIFIED_RESEARCH_AUDIT.zip")
BASELINE_SHA256 = "0e25cf82e6ce3779d0cde543e32d8f8c787a18ef3fc0b99e3533b727fcf2bf89"
SOURCE_REVISION = "08849b4f8a0c813d22f3f820dd315880c61cd7fe"
EXECUTABLE_SHA256 = "cfe445ab5998af3e19eedc9549d4cadb32d5667a9d9ab7d0524952e2aece2461"


def executable_evidence(run, baseline):
    before = json.loads(baseline["EXECUTABLE_VERIFICATION.json"])
    package = json_file(run / "package-verification.json")
    current = Path(package["executable"])
    assert digest(current) == package["executable_sha256"] == EXECUTABLE_SHA256
    base = before["candidate"]
    candidates = dict(accepted_coordinator=base, **before["preserved_candidates"])
    for row in candidates.values():
        path = Path(row["file"])
        assert path != current and digest(path) == row["sha256"]
    for file, sha in before["preserved_backup_hashes"].items():
        assert digest(BACKUP / file) == sha
    original = Path(base["file"]).parent / "_internal"
    bundled = current.parent / "_internal"
    files = {path.relative_to(original) for path in original.rglob("*") if path.is_file()}
    assert files == {path.relative_to(bundled) for path in bundled.rglob("*") if path.is_file()}
    unchanged = files - {Path("build-identity.json")}
    assert len(unchanged) == 6322 and all(digest(original / path) == digest(bundled / path) for path in unchanged)
    identity = json_file(bundled / "build-identity.json")
    assert identity["revision"] == SOURCE_REVISION
    matches = {key for key, row in package["modules"].items() if row["status"] == "match"}
    assert len(matches) == 211 and {"n_crash.research_plans", "n_crash.studio.v4_research_plans"} <= matches
    assert not package["bundle_only_modules"] and not any(row["status"] == "different" for row in package["modules"].values())
    assert package["external_extension"] == before["external_extension_sha256"]
    assert digest(Path("requirements-studio-lock.txt")) == before["dependency_lock_sha256"]
    protected = ("requirements-studio-lock.txt", "chrome_extension", "mobile", "n_crash/storage.py", "n_crash/v4_store.py",
                 "n_crash/datasets.py", "n_crash/dataset_qualification.py", "n_crash/research_coordinator.py",
                 "n_crash/research_providers.py", "n_crash/research_mcp.py", "n_crash/historical_regimes.py", "n_crash/regime_references.py",
                 "n_crash/v4_math.py", "docs/STABILIZATION_RESEARCH_PROTOCOL.md")
    changes = subprocess.check_output(["git", "diff", "--name-only", base["source_revision"], SOURCE_REVISION, "--", *protected])
    assert not changes.strip()
    return {"candidate": {"file": str(current), "sha256": EXECUTABLE_SHA256, "source_revision": SOURCE_REVISION,
                          "build_sha256": identity["build_sha256"], "signed": False},
            "preserved_executables": candidates, "preserved_runtime_files": len(unchanged), "matching_modules": len(matches),
            "preserved_backup_hashes": before["preserved_backup_hashes"], "dependency_lock_sha256": before["dependency_lock_sha256"],
            "external_extension_sha256": before["external_extension_sha256"]}


def workload_evidence(run):
    terminal = json_file(run / "continuous-exit.json")
    bench = json_file(run / "continuous-workload/benchmark.json")
    continuity = verify(run)
    loaded = json_file(run / "loaded-native-modules.json")
    active = json_file(run / "sustained-plan-receipt.json")
    assert {receipt["executable_sha256"] for receipt in (terminal, bench, continuity, loaded)} == {EXECUTABLE_SHA256}
    assert terminal["fixture_unchanged"] and terminal["released_temporary_awake_request"] and terminal["exit"] == 0
    assert bench["build"]["revision"] == SOURCE_REVISION and not bench["window_closed_early"]
    assert 1800 <= bench["seconds"] and bench["gui_heartbeat_p95_ms"] < 100
    assert not any(bench[key] for key in ("application_errors", "worker_errors", "experiment_failures"))
    assert bench["chart_interactions"] and bench["loopback_browser_loaded"]
    completion = bench["experiment_acceptance"]
    assert completion["eligible"] and completion["unfinished_eligible"] == completion["unexported_eligible"] == 0
    recovery = bench["recovery"]
    assert recovery["job_completed"] and recovery["lease_expired_events"] == 1
    local = bench["ai_research_workload"]
    assert local["sessions_verified"] >= 6 and local["archive_integrity"] == local["network_requests"] == 0
    assert {"_internal/Qt6Core.dll", "_internal/Qt6WebEngineCore.dll"} <= loaded["modules"].keys()
    candidate = Path(json_file(run / "package-verification.json")["executable"])
    assert all(digest(candidate.parent / name) == sha for name, sha in loaded["modules"].items())
    samples = [json.loads(line) for line in (run / "continuous-monitor.jsonl").read_bytes().splitlines()]
    first_visible = next(index for index, row in enumerate(samples) if row["visible_windows"])
    assert samples[first_visible]["elapsed"] < 45 and all(row["visible_windows"] for row in samples[first_visible:])
    assert {row["pid"] for row in samples} == {active["pid"]}
    assert active["package_sha256"] == EXECUTABLE_SHA256 and active["frozen_fixture_unchanged"]
    exported = json_file(run / "sustained-plan-export.json")
    assert exported["sha256"] == active["plan_sha256"]
    assert [row["result_sha256"] for row in exported["studies"]] == active["result_digests"]
    assert [row["verification_sha256"] for row in exported["studies"]] == active["receipt_digests"]
    assert all(row["calculation_verified"] and row["resources"]["numerical_thread_ceiling"] == 1 for row in exported["studies"])
    return bench, continuity | {"pid": active["pid"], "first_observed_visible_seconds": samples[first_visible]["elapsed"]}


def reports(native, exact, bench, diagnostics, original_tests, current_tests):
    control_table = "\n".join(f"| {label} | {row['plan']['studies'][1]['finding']['inference'].replace('_', ' ')} |"
                               for label, row in exact["synthetic_controls"].items())
    checks = "\n".join(f"- {check}" for check in native["checks"])
    return {
        "RESEARCH_ORCHESTRATOR_ARCHITECTURE.md": """# Research orchestrator architecture

Research Coordinator adds a Research plans tab. It uses existing Experiment
Manager drafts, the isolated experiment worker and the independent verification
service. Plan specifications, membership and intent events are append-only
records in three additive tables. Plans use the existing research SQLite
transaction so membership checks and queue changes commit together. Collector,
hypothesis, AI research and mobile archives retain their existing schemas.

The worker advances one member at a time, first through calculation and then
independent replay. Its result and receipt remain in their original tables.
The plan summary reopens those artifacts and keeps its calculation checks and
empirical interpretation visible separately. Older standalone experiments retain
their existing controls and schedules.
""",
        "RESEARCH_PLAN_SPECIFICATION.md": """# Research plan specification

A plan registers two to six unqueued, due-now drafts on one immutable
development snapshot. It stores the cohort fingerprint, cutoff, qualification
receipt, objective, limitations, ordered methods, assumptions, full configurations,
phase budget and completion rule. Duplicate registered designs within a plan
are rejected even when their seeds differ. A draft belongs to one plan.

This queue supports Bayesian threshold rate, Distribution and inference, and
Historical regime comparison. Configure those drafts in Experiment Manager.
Plan completion accounts for all studies, including failed, cancelled and
unavailable outcomes. It places no requirement on significance.
""",
        "RESEARCH_QUEUE_VERIFICATION.md": """# Research queue verification

Native packaged Windows acceptance exercised plan creation, activation, pause,
resume, durable cancellation, receipt navigation, export and explicit AI
preview preparation. The active 30-minute desktop workload completed and
exported a live disposable two-study plan using the same isolated worker.

Focused controls interrupted a scheduled worker lease, restored the same job,
preserved its single verified result, cancelled the next job and confirmed there
was no partial result. Further tests rejected duplicate plans sharing an
active slot, exercised a phase time budget and blocked standalone control of
plan-owned jobs. Exact-code replay reproduced the timing where a lease expired
after the plan poll and before the queue claim. The corrected claim transaction
preserved three attempts and archived the limit outcome instead of starting
a fourth. Restart recovery reuses the existing durable job leases.
""",
        "HYPOTHESIS_ASSESSMENT_REPORT.md": """# Hypothesis assessment report

Use the existing hypothesis registry to bind a declared endpoint and
direction to an unqueued regime draft. A study keeps that binding when the plan
queues it. The independent receipt and existing Holm rule govern the archived
assessment.

The exact fixture's planted higher median rejected a registered lower direction.
The independent random control left insufficient evidence. Missing observations
and incompatible sessions left inference unavailable. Existing immutable versions
and rejected hypotheses remain accessible. Proposed AI explanations require a
new independent test of a measurable claim.
""",
        "CODEX_REVIEW_WORKFLOW.md": """# Codex review workflow

The AI Research Center prepares one exact preview from a closed plan with a
passing independent calculation. Its allowlist includes verified aggregate
fields, result and receipt digests, numerical availability, method assumptions
and cohort metadata. It describes absent findings as unavailable. Local free
text, raw observations, source files and sealed cohorts stay local.

The request asks for contradictions, unsupported assumptions, limitations and
testable hypotheses. The historical interpretation remains scientifically
unverified. The existing Codex adapter and pinned statistical_assumptions
tool retain their isolation and approval checks. The exact package reopened
three prior authenticated archives and validated the new workflow with one
offline case through the packaged MCP broker. External submissions in this
phase total zero.
""",
        "INDEPENDENT_VERIFICATION_REPORT.md": f"""# Independent verification report

The exact package recomputed each declared beta-binomial posterior mean
from an independently counted strict exceedance total. The plan recognizes
verified calculations only with matching immutable result and verification
digests, dataset and configuration identity, the cutoff and independent
reference checks. Focused tamper testing changed the numerical result while
preserving a valid file digest. Replay rejected the value and the AI allowlist
excluded its finding.

| Frozen control | Retrospective inference |
|---|---|
{control_table}

The existing independent descriptive and negative detector results accompany
this audit. These retained statistics do not establish capture completeness,
historical exchangeability, or a change in an underlying server algorithm.
""",
        "RESOURCE_USAGE_REPORT.md": f"""# Resource usage report

The queue admits one active or paused plan. Each phase uses one numerical
thread and the existing worker's Windows memory ceiling. The plan caps
draws at 399, permits up to three phase starts per study and applies a 15 to
120 second cooperative budget per phase. It archives completed results and
time-budget outcomes. Intervention can wait for an in-progress native
numerical call to return to a checkpoint.

The exact package sustained {bench['seconds']:.3f} seconds at
{bench['gui_heartbeat_p95_ms']:.2f} ms heartbeat p95 across
{bench['gui_heartbeat_samples']:,} samples. The raw workload shows
{bench['chart_interactions']:,} chart interactions and one recovered lease.
The exported plan records calculation duration, replay duration and CPU
thread allocation for both studies. Numerical diagnostics record
{diagnostics.count(b'ConvergenceWarning')} convergence warning(s).
""",
        "GUI_ACCEPTANCE.md": f"""# Windows desktop acceptance

The exact Windows candidate passed {len(native['checks'])} native checks at
{native['heartbeat_ms_p95']:.2f} ms heartbeat p95. The recorded controls used
disposable development fixtures and the existing Qt workspaces.

A manual reopening on the earlier claim-corrected package reconstructed the
offline plan review and retained the unverified label. It also exposed a
missed click when passive polling briefly inserted its progress message.
The final exact package verified a stationary review button during refresh.

{checks}
""",
        "TEST_RESULTS.md": f"""# Regression and release acceptance

- Python. {current_tests} passed, including all {original_tests} existing identities.
- JavaScript. Four passed.
- Exact Windows candidate. 211 matching project modules and 6,322 unchanged inherited runtime files.
- Sustained Windows workload. {bench['experiment_acceptance']['eligible']} eligible jobs completed and exported, and {bench['ai_research_workload']['sessions_verified']} local provider archives independently reopened.
- The automated plan completed and exported its two independently verified studies while the desktop workload remained active.
""",
        "REMAINING_LIMITATIONS.md": """# Remaining limitations

- Other registered methods remain available in their existing workspaces. Automatic plans currently use the three methods listed in the plan specification.
- Phase clocks are cooperative and native library calls can return after a deadline. The existing worker memory ceiling independently bounds process memory.
- Historical capture completeness remains unknown. Discontinuous or incompatible windows can yield verified descriptive calculations with unavailable inference.
- The plan fixes registered settings and the study order. Repeated plan selection and analyst visibility need separate scientific controls.
- The interface exports a JSON plan summary. Opening an individual study gives access to the existing export formats and diagnostic receipts.
- The operating acceptance used an offline plan-review fixture. A new external Codex request needs explicit approval of its exact preview.
- Finish or pause an active automated plan before starting the older rollback executable against the same workspace. Older packages retain the stored history and read their original tables.
""",
    }


def assemble(run):
    baseline = read_sealed_zip(BASELINE, BASELINE_SHA256, 38)
    executable = executable_evidence(run, baseline)
    bench, continuity = workload_evidence(run)
    exact = json_file(run / "exact-plan-evidence.json")
    assert exact["package_sha256"] == EXECUTABLE_SHA256 and len(exact["prior_archives"]) == 3
    assert exact["offline_codex"]["external_attempts"] == 0 and exact["offline_codex"]["approval_mismatch_and_reuse_rejected"]
    assert exact["atomic_attempt_limit"]["claims"] == 3 and not exact["atomic_attempt_limit"]["result_archived"]
    assert exact["synthetic_controls"]["shift"]["hypothesis_assessment"]["status"] == "rejected"
    reopened = json_file(run / "manual-plan-reopen.json")
    layout = json_file(run / "superseded-layout-run.json")
    assert reopened["package_sha256"] == layout["sha256"] != EXECUTABLE_SHA256
    assert reopened["archived_plan_matches_original"] and reopened["new_provider_attempts"] == 0
    native = json_file(run / "packaged-native/native-regime-acceptance.json")
    assert len(native["checks"]) == 54 and native["provider_attempts"] == 0 and native["heartbeat_ms_p95"] < 100
    assert native["checks"] == json_file(run / "source-native/native-regime-acceptance.json")["checks"]
    assert all((run / name).read_text().strip() == "0" for name in ("source-native-exit.txt", "packaged-native-exit.txt", "full-exit.txt"))
    regression = (run / "full.xml").read_bytes()
    old, new = test_ids(baseline["PYTHON_JUNIT.xml"]), test_ids(regression)
    assert len(old) == 841 and old < new and len(new) == 850
    js = (run / "javascript.log").read_bytes()
    assert b"pass 4" in js and b"fail 0" in js
    diagnostics = (run / "continuous.err.log").read_bytes()
    archive = {name: value.encode() for name, value in reports(native, exact, bench, diagnostics, len(old), len(new)).items()}
    archive.update({"EXECUTABLE_VERIFICATION.json": encode(executable), "FULL_SUSTAINED_BENCHMARK.json": encode(bench),
                    "WORKLOAD_CONTINUITY.json": encode(continuity), "EXACT_PLAN_EVIDENCE.json": encode(exact),
                    "WORKLOAD_DIAGNOSTICS.log": diagnostics, "PYTHON_JUNIT.xml": regression, "JAVASCRIPT_TESTS.log": js,
                    "REGRESSION_IDENTITIES.json": encode({"baseline": len(old), "current": len(new), "added": sorted(new - old)}),
                    "SUPERSEDED_LEASE_BUILD.json": (run / "superseded-lease-run.json").read_bytes(),
                    "SUPERSEDED_LAYOUT_BUILD.json": (run / "superseded-layout-run.json").read_bytes(),
                    "MANUAL_PLAN_ARCHIVE_REOPEN.json": (run / "manual-plan-reopen.json").read_bytes(),
                    "V4_3_PROGRESS.md": Path("V4_3_PROGRESS.md").read_bytes()})
    for name in ("package-verification.json", "continuous-monitor.jsonl", "continuous-exit.json", "loaded-native-modules.json",
                 "sustained-plan-receipt.json", "sustained-plan-export.json"):
        archive["packaged/" + name] = (run / name).read_bytes()
    for name in ("native-regime-acceptance.json", "research-plan-completed.png", "research-plan-preview.json", "research-plan-summary.json"):
        archive["native/" + name] = (run / "packaged-native" / name).read_bytes()
    for name, data in baseline.items():
        if name.startswith("prior/") or name == "PACKAGED_REAL_COORDINATOR_REVIEW.json":
            archive["previous/" + Path(name).name] = data
    return write_archive(Path("N_CRASH_V4_3_AUTOMATED_RESEARCH_AUDIT.zip"), archive)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    checksum, count = assemble(parser.parse_args().run)
    print(json.dumps({"sha256": checksum, "payload_files": count}))

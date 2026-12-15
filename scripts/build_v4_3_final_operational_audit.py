"""Seal the evidence from the accepted, unchanged V4.3 Windows package."""

import argparse
import json
from pathlib import Path

from scripts.accept_v4_3_operational_plan import PREVIEW, PROMPT, RESULT, SOURCE, TOOL
from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.build_v4_2_adaptive_research_audit import BACKUP
from scripts.build_v4_3_automated_research_audit import EXECUTABLE_SHA256, SOURCE_REVISION
from scripts.build_v4_3_data_integrity_audit import encode


GUIDE = """# Automated retrospective research

1. Open the accepted Windows executable in its package folder. Its window
   still carries the V4.2 label. If you need a saved development snapshot,
   open **Data Intelligence → Dataset versions** and inspect its qualification
   and exclusive cutoff.
2. In **Research Coordinator → Qualification and methods**, select the frozen
   dataset and a registered method, then click **Configure selected method**.
   In **Experiment Manager**, set the threshold, seed, draws and any required
   chronological window boundaries. Click **Review draft → Save reviewed
   draft** to leave the study available for a plan.
3. Open **Research Coordinator → Research plans → New plan…**. Enter the
   objective and limitations. Select two to six unused drafts due now on the
   same snapshot and set the time budget for each calculation or verification
   phase. Save the plan to freeze its settings before execution.
4. Select the plan and click **Start**. Use **Pause**, **Resume** or
   **Cancel** to manage pending work. A pause during a native calculation
   takes effect at its next checkpoint. Completed calculations and receipts
   stay in the archive. Use **Export summary…** to save a JSON copy.
5. Select a study and click **Verification receipt**. In **Scientific
   Verification**, click **Read archived receipt** to inspect the result digest,
   independent checks and any failure. **Open study** leads to the calculation
   and individual result exports in Experiment Manager.
6. Open **Review with Codex…** for a finished plan with at least one passing
   independent calculation. Click **Prepare research** to see exactly what the
   selected provider would receive. Review it, approve that specific preview,
   then click **Start approved preview** once. The plan review uses the
   statistical-assumptions tool and a single Codex attempt.
7. Choose the saved session from **Research archive** and click **Open research
   session**. **Verify archived claims** reconstructs the archive and confirms
   its receipts. The **Codex archive** tab in Research Coordinator shows reports
   and provider usage for the selected cohort. AI hypotheses remain unverified
   until an independent test supports them.
8. Set the local worker resource profile in **System Health → Save policies**.
   The plan uses one numerical thread per phase. Review the applied Windows
   worker memory limit on the plan. The AI Research Center has a separate
   provider memory limit and request timeout.

![Qualification and registered method selection](screenshots/qualification.png)

![Plan controls and verified disposable study results](screenshots/plan.png)

![Independent numerical verification in the accepted desktop](screenshots/verification.png)

![The completed historical plan selected in AI Research Center](screenshots/historical-codex-controls.jpg)

The screens were captured from the exact accepted executable on isolated
acceptance workspaces. The historical cohort's three-study JSON export is
included alongside the guide. A passing calculation receipt establishes
reproducibility under recorded settings. It leaves the historical completeness,
exchangeability and inference assumptions open. Capture gaps can make a
comparison descriptive only even when the numerical checks pass.
"""

BASELINE = Path("N_CRASH_V4_3_AUTOMATED_RESEARCH_AUDIT.zip")
BASELINE_SHA256 = "ac5eeb59e8ac6493967f047eaf01a294d36797be75e886faef4aebd67d7b74c6"


def acceptance(run, baseline):
    result = json_file(run / "HISTORICAL_PLAN_ACCEPTANCE.json")
    plan = result["plan"]
    assert result["package_sha256"] == EXECUTABLE_SHA256 and result["original_archive_unchanged"]
    assert digest(SOURCE) == result["source_dataset_sha256"] and plan == json_file(run / "historical-plan-export.json")
    assert plan["state"] == "finished" and len(plan["studies"]) == 3
    assert all(row["calculation_verified"] for row in plan["studies"])
    assert [row["method"] for row in plan["studies"]] == ["bayesian", "distribution", "historical-regime-comparison"]
    native = json_file(run / "native-control/native-regime-acceptance.json")
    assert (run / "native-control-exit.txt").read_text().strip() == "0" and len(native["checks"]) == 54
    assert native["checks"] == json.loads(baseline["native/native-regime-acceptance.json"])["checks"]
    assert native["provider_attempts"] == 0 and any("durable cancelled outcomes" in line for line in native["checks"])
    assert result["qualification"]["qualification"]["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
    result["desktop_export"] = {"matched_plan": True, "sha256": digest(run / "historical-plan-export.json")}
    result["native_disposable_control"] = {"checks": len(native["checks"]), "cancellation": "durable cancelled outcomes"}
    return result, native


def package(baseline):
    identity = json.loads(baseline["EXECUTABLE_VERIFICATION.json"])
    candidate = identity["candidate"]
    assert candidate["source_revision"] == SOURCE_REVISION
    assert digest(Path(candidate["file"])) == candidate["sha256"] == EXECUTABLE_SHA256
    for row in identity["preserved_executables"].values():
        assert digest(Path(row["file"])) == row["sha256"]
    for name, expected in identity["preserved_backup_hashes"].items():
        assert digest(BACKUP / name) == expected
    assert digest(Path("requirements-studio-lock.txt")) == identity["dependency_lock_sha256"]
    assert len(test_ids(baseline["PYTHON_JUNIT.xml"])) == 850 and b"pass 4" in baseline["JAVASCRIPT_TESTS.log"]
    return identity | {"operational_acceptance_retained_executable": True, "regression_baseline_verified": 850,
                       "javascript_baseline_verified": 4, "original_sustained_workload": json.loads(baseline["WORKLOAD_CONTINUITY.json"])}


def reports(accepted, review, archived):
    bayesian, distribution, regime = accepted["plan"]["studies"]
    verification = f"""# Independent verification report

The accepted packaged worker completed all three calculations and independent
replays on the existing immutable 19,390-observation development cohort.
The exclusive cutoff was 28 November 2026 at 00:00 Istanbul time.
The registration checksum survived a complete desktop restart before the
new worker resumed the paused plan. The native disposable control separately
confirmed cancellation and the historical desktop export matched the archived plan.

| Calculation | Independently checked observation |
|---|---|
| Bayesian threshold rate | {bayesian['finding']['hits']:,} observations strictly above 3×. Beta(1,1) posterior mean {bayesian['finding']['posterior_mean']:.8f} under conditional exchangeability. |
| Distribution and inference | Median {distribution['finding']['median']:.2f}× and median absolute deviation {distribution['finding']['median_absolute_deviation']:.2f}×. |
| Historical regime comparison | {regime['finding']['window_counts'][0]} by {regime['finding']['window_counts'][1]} retained observations. Zero matched blocks at the registered lengths. The result remains descriptive. |

The original data archive retained its checksum. The plan preserves the
historical capture limitations and the numerical verification receipts
without relaxing its eligibility or matched-block requirements.
"""
    status = f"""# Final project status

The accepted V4.3 Windows package remains the operational candidate. Its
prior acceptance retained 850 Python tests, four JavaScript tests, 211
matching modules and 6,322 inherited runtime files. Its accepted sustained
workload was 1,800.012 seconds at 21.04 ms GUI heartbeat p95. This phase
preserved that executable and all verified rollback packages.

One real retrospective plan completed with three independently checked
calculations. Plan registration, pause, restart and resume used the same
configuration identity. The desktop export matched its saved plan. The
disposable control reran 54 native checks, including cancellation.

Authenticated Codex acceptance status is **{review['status'].replace('_', ' ')}**.
The archive records {len(review.get('attempts', []))} provider attempts and
{archived.get('report_count', 0)} reopened reports. The retrospective scientific
conclusions depend on their independent evidence and original assumptions.
"""
    if review.get("prelaunch_continuation"):
        status += """
The first local setup stopped before launching the research process. Its
archive remains intact. The approved preview and session were restored in a
separate operational archive for the single external submission.
"""
    if reports := review.get("archive", {}).get("reports", []):
        entry, = reports
        usage = entry.get("usage", {})
        memory = entry.get("provider_memory", {})
        status += f"""
The accepted response used {usage.get('input_tokens', 'unreported')} input
tokens, including {usage.get('cached_input_tokens', 'unreported')} cached
tokens, and {usage.get('output_tokens', 'unreported')} output tokens.
The CLI elapsed time was {entry['elapsed_seconds']:.3f} seconds. Peak
process-tree committed memory was {memory.get('peak_bytes', 'unreported')}
bytes against the approved 1,536 MiB limit.
"""
    limitations = """# Remaining limitations

- The accepted package retains its V4.2 window label and is unsigned.
- The plan queue supports three registered methods and checks phase time at
  cooperative checkpoints. Native library calls may return after a deadline.
- Capture completeness and the missingness mechanism remain unknown.
  The historical window comparison had zero matched blocks and supplies
  descriptive evidence only. The underlying server algorithm remains unknown.
- The threshold posterior and distribution describe retained development
  observations. Future forecasting skill remains unestablished.
- Tool calls, response validation and archive reopening establish engineering
  evidence. AI explanations and proposed hypotheses need independent tests.
"""
    return verification, status, limitations


def assemble(run, pending=False):
    sealed = read_sealed_zip(BASELINE, BASELINE_SHA256, 41)
    accepted, native = acceptance(run, sealed)
    identity = package(sealed)
    preview = json_file(run / PREVIEW)
    assert preview["package_sha256"] == EXECUTABLE_SHA256 and preview["plan_sha256"] == accepted["plan"]["sha256"]
    assert (run / PROMPT).read_bytes() == preview["prompt"].encode()
    if pending:
        assert not (run / "approved-attempt-consumed.json").exists()
        review = {"status": "awaiting_explicit_approval", "preview_sha256": digest(run / PREVIEW),
                  "session": preview["session"], "authentication": preview["authentication"], "attempts": []}
        tool = {"tool": TOOL, "typed_arguments": {}, "status": "not_invoked", "provider": [], "broker": []}
        reopened = {"status": "unexecuted_preview", "report_count": 0, "plan_export_matches": True, "session": preview["session"]}
    else:
        review, tool, reopened = (json_file(run / name) for name in (RESULT, "MCP_TOOL_RECEIPTS.json", "ARCHIVE_REOPEN_VERIFICATION.json"))
        assert review["session"] == reopened["session"] == preview["session"] and review["preview_sha256"] == digest(run / PREVIEW)
        assert review["attempts"] == [[1, "codex"]] and reopened["plan_export_matches"] and reopened["report_matches"]
        if review["status"] == "passed":
            assert tool["verified_match"] and len(tool["provider"]) == 1 and reopened["scientific_status"] == "unverified"
            assert reopened["separate_process"] and reopened["sqlite_integrity"] == "ok" and not reopened["foreign_key_violations"]
            assert digest(run / reopened["archive_relative_path"]) == reopened["archive_sha256"]
    verification, status, limitations = reports(accepted, review, reopened)
    files = {"HISTORICAL_PLAN_ACCEPTANCE.json": encode(accepted), RESULT: encode(review),
             "MCP_TOOL_RECEIPTS.json": encode(tool), "ARCHIVE_REOPEN_VERIFICATION.json": encode(reopened),
             "EXECUTABLE_VERIFICATION.json": encode(identity), "INDEPENDENT_VERIFICATION_REPORT.md": verification.encode(),
             "FINAL_PROJECT_STATUS.md": status.encode(), "REMAINING_LIMITATIONS.md": limitations.encode(), "USER_GUIDE.md": GUIDE.encode(),
             "V4_3_PROGRESS.md": Path("V4_3_PROGRESS.md").read_bytes(), "NATIVE_CONTROL.json": encode(native)}
    for name in (PREVIEW, PROMPT, "historical-plan-export.json"):
        files[name] = (run / name).read_bytes()
    if review.get("prelaunch_continuation"):
        abort = json_file(run / "PRELAUNCH_FAILURE.json")
        recovery = json_file(run / "PRELAUNCH_RECOVERY.json")
        assert not abort["external_research_process_launched"] and recovery["original_external_research_launches"] == 0
        assert recovery["source_archive_preserved"] and recovery["exact_request_and_session_preserved"]
        assert recovery["session"] == review["session"] and recovery["preview_sha256"] == review["preview_sha256"]
        for name in ("PRELAUNCH_FAILURE.json", "PRELAUNCH_RECOVERY.json", "approved-external-continuation-consumed.json"):
            files[name] = (run / name).read_bytes()
    if entries := review.get("archive", {}).get("reports", []):
        entry, = entries
        files["STRUCTURED_PROVIDER_REPORT.json"] = encode(entry["report"])
        files["PROVIDER_RESOURCE_USAGE.json"] = encode({"session": review["session"], "reported_usage": entry.get("usage"),
                "elapsed_seconds": entry["elapsed_seconds"], "memory": entry.get("provider_memory"), "cli_observation": review["diagnostics"]})
    for archived, name in (("qualification.png", "coordinator-qualification.png"), ("plan.png", "research-plan-completed.png"),
                           ("verification.png", "regime-verification.png")):
        files["screenshots/" + archived] = (run / "native-control" / name).read_bytes()
    for name in ("historical-plan.png", "historical-codex-archive.png"):
        if (run / name).is_file():
            files["screenshots/" + name] = (run / name).read_bytes()
    controls = (run / "historical-codex-controls.jpg").read_bytes()
    assert controls.startswith(b"\xff\xd8") and controls.endswith(b"\xff\xd9")
    files["screenshots/historical-codex-controls.jpg"] = controls
    markers = (b'"access_token":', b'"refresh_token":', b'"authorization": "bearer ', b'sk-proj-', b'-----begin private key-----')
    assert not any(marker in body.lower() for body in files.values() for marker in markers)
    return write_archive(Path("N_CRASH_V4_3_PARTIAL_OPERATIONAL_EVIDENCE.zip" if pending else
                              "N_CRASH_V4_3_FINAL_OPERATIONAL_AUDIT.zip"), files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--pending", action="store_true")
    args = parser.parse_args()
    result, count = assemble(args.run, args.pending)
    print(json.dumps({"sha256": result, "payload_files": count, "awaiting_approval": args.pending}))

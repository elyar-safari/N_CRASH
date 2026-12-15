"""Seal the one authenticated attempt, numerical evidence and exact desktop restart."""

import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_codex_event_audit import markdown, payload
from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip
from scripts.verify_v4_1_authenticated_codex_attempt import verify_observed_math
from scripts.verify_v4_1_codex_event_candidate import FAILED_DB, PRIOR_AUDIT, serialize


APPROVAL = "373c1b6190863de962b4bbfd225eb31ea85f3666c6a0d862d017f9f42f6ff717"
EXE = "be4293be8e53bd1080b738717f36b68ac5e4613f8efdca9288a965d4bdf75975"
LOCAL_AUDIT = "11e6c24799ed1287941b2f71b520c0424d6bd0972523d610c2825d4bfbdf1a02"
TOOL_DIGEST = "0e6175e62adf89c6e5319693de77fa2dadea2f27afc24c3f7d8438b0541af8fb"


def inspect_database(path, session):
    before = digest(path)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as database:
        assert database.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not database.execute("PRAGMA foreign_key_check").fetchall()
        row = database.execute("SELECT state,revision FROM sessions WHERE id=?", (session,)).fetchone()
        attempts = database.execute("SELECT sequence,provider FROM attempts WHERE session=?", (session,)).fetchall()
        reports = database.execute("SELECT COUNT(*) FROM reports WHERE session=?", (session,)).fetchone()[0]
        diagnostic = [json.loads(detail.removeprefix("Provider evidence ")) for (detail,) in database.execute(
            "SELECT detail FROM events WHERE session=? AND detail LIKE 'Provider evidence %' ORDER BY sequence",
            (session,))]
        assert database.execute("SELECT COUNT(*) FROM sessions").fetchone() == (1,)
    assert digest(path) == before
    return {"session": session, "state": row[0], "revision": row[1], "attempts": [list(item) for item in attempts],
            "report_count": reports, "diagnostics": diagnostic, "database_sha256": before,
            "integrity_check": "ok", "foreign_key_check": "ok"}


def reopen_and_control(executable, archive, identifier, entry, journal, report, usage):
    frozen = FrozenProject(executable)
    sys.meta_path.insert(0, frozen)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(frozen.directory)):
            from n_crash import ai_research, research_providers as providers

            assert ai_research.read(archive, identifier)["state"] == "failed"
            reopened = ai_research.verify_archive(archive, identifier)
            assert reopened["status"] == "no_report"
            arguments = {"input_sha256": TOOL_DIGEST, "arguments": {"fixture": "linear"}}
            tool = {"id": "mcp-0", "type": "mcp_tool_call", "server": "ncrash_research",
                    "tool": journal[0]["name"], "arguments": arguments}
            events = [{"type": "thread.started", "thread_id": "synthetic"},
                      {"type": "turn.started"},
                      {"type": "item.started", "item": {**tool, "status": "in_progress"}},
                      {"type": "item.completed", "item": {**tool, "status": "completed",
                       "result": {"structured_content": entry}}},
                      {"type": "item.completed", "item": {"id": "answer", "type": "agent_message",
                       "text": json.dumps(report)}},
                      {"type": "turn.completed", "usage": usage}]
            options = {"approved_tools": {journal[0]["name"]: entry}, "calls": tuple(journal), "require_tool_call": True}
            accepted = providers.decode_response("codex", serialize(events, "\n"), 0, **options)
            assert accepted.report == report
            interim = {"type": "item.completed", "item": {"id": "interim", "type": "agent_message",
                       "text": "I will examine the approved fixture."}}
            mixed = [*events[:2], interim, *events[2:]]
            try:
                providers.decode_response("codex", serialize(mixed, "\n"), 0, **options)
            except providers.ProviderError as error:
                synthetic_error = error.evidence
            else:
                raise AssertionError("The packaged final-message gate accepted two unmarked messages.")
            assert synthetic_error["category"] == "response_schema" and synthetic_error["turn_completed"]
            assert synthetic_error["records"] == 7 and len(synthetic_error["corroborated_calls"]) == 1
            return reopened, {"official_authenticated_raw_event_bytes_available": False, "external_requests": 0,
                              "single_report_control_passed": True, "synthetic_two_unmarked_messages": synthetic_error,
                              "scope": "Representative local control. Exact authenticated frame shapes were not retained."}
    finally:
        sys.meta_path.remove(frozen)


def compare_usage(previous, current):
    comparison = {}
    keys = ("input_tokens", "cached_input_tokens", "output_tokens")
    for key in keys:
        left, right = previous[key], current[key]
        comparison[key] = {"previous": left, "current": right, "delta": right - left,
                           "relative_change_pct": (right - left) * 100 / left}
    left = previous["input_tokens"] - previous["cached_input_tokens"]
    right = current["input_tokens"] - current["cached_input_tokens"]
    comparison["input_minus_cached"] = {"previous": left, "current": right, "delta": right - left,
                                        "relative_change_pct": (right - left) * 100 / left}
    return comparison


def assemble(root, run):
    current = run / "candidate-codex-acceptance"
    desktop = run / "final-desktop-restart"
    preview = current / "EXACT_CODEX_APPROVAL_PREVIEW.json"
    package = json_file(run / "package-verification.json")
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"] == EXE and digest(preview) == APPROVAL
    sealed = read_sealed_zip(root / "N_CRASH_V4_1_CODEX_EVENT_DECODER_FIX_AUDIT.zip", LOCAL_AUDIT, 35)
    previous = read_sealed_zip(root / "N_CRASH_V4_1_AUTHENTICATED_CODEX_ACCEPTANCE_AUDIT.zip", PRIOR_AUDIT, 24)
    before = json.loads(previous["evidence/attempt.json"])
    old_db = root / "build/v4-1-codex-mcp-memory-20261207/candidate-codex-acceptance/provider-acceptance.sqlite3"
    assert digest(old_db) == FAILED_DB
    earlier_db = inspect_database(old_db, before["archive"]["id"])
    assert earlier_db["state"] == "failed" and earlier_db["report_count"] == 0
    attempt = json_file(current / "authenticated-codex-result.json")
    observed = attempt["cli_observation"]
    assert attempt["candidate"] == package and attempt["isolated_authentication"] == "authenticated"
    assert attempt["attempts"] == [[1, "codex"]] and attempt["failure_category"] == "structured_response"
    assert observed["cli_process_created"] and observed["cli_exit_code"] == 0 and observed["turn_completed"]
    assert not observed["turn_failed"] and not observed["local_broker_journal_invalid"]
    assert digest(current / "exact-outbound-prompt.json") == observed["exact_prompt_sha256"]
    approved = json_file(preview)
    identifier = attempt["archive"]["id"]
    assert identifier == approved["session_id"]
    assert attempt["approval_sha256"] == approved["application_approval_fingerprint"]
    expected_arguments = {"input_sha256": TOOL_DIGEST, "arguments": {"fixture": "linear"}}
    assert observed["observed_mcp_events"] == [{"approved_tool": True, "typed_arguments_printed": True,
             "typed_arguments_match": True, "typed_arguments": expected_arguments}]
    journal = observed["local_broker_journal"]
    assert journal == [{"name": "mathematical_specification", "input_sha256": TOOL_DIGEST, "result_sha256": TOOL_DIGEST}]
    report = observed["structured_cli_response"]
    assert report and not observed["structured_cli_response_invalid"]
    mathematics = verify_observed_math(attempt["archive"]["evidence"], report)
    assert attempt["independent_mathematical_reference"]["status"] == "verified"
    actual_db = inspect_database(current / "provider-acceptance.sqlite3", identifier)
    clone = desktop / "research-v4/ai-research.sqlite3"
    assert inspect_database(clone, identifier) == actual_db
    assert actual_db["state"] == "failed" and actual_db["report_count"] == 0
    assert actual_db["attempts"] == [[1, "codex"]]
    (diagnostic,) = actual_db["diagnostics"]
    assert diagnostic["turn_completed"] and diagnostic["category"] == "response_schema"
    assert diagnostic["corroborated_calls"] == [{**journal[0], "arguments": {"fixture": "linear"}}]
    first, second = (json_file(desktop / label) for label in ("first-launch.json", "second-launch.json"))
    assert first["pid"] == second["prior_pid"] and second["prior_pid_exited"] and first["pid"] != second["pid"]
    assert datetime.fromisoformat(first["started_utc"]) < datetime.fromisoformat(second["started_utc"])
    assert first["executable_sha256"] == second["executable_sha256"] == EXE
    assert actual_db["database_sha256"] == first["archive_sha256"] == second["archive_sha256"]
    ui = json_file(desktop / "desktop-restart-ui.json")
    assert ui["state_displayed"] == "failed" and ui["open_status"] == "Archived research and independent references opened."
    assert ui["verification_status"] == "No report."
    reopened, control = reopen_and_control(executable, clone, identifier, attempt["approved_typed_tool_result"],
                                            journal, report, observed["provider_usage"])
    assert inspect_database(clone, identifier) == actual_db and digest(executable) == EXE
    comparisons = compare_usage(before["cli_observation"]["provider_usage"], observed["provider_usage"])
    memory = attempt["job_memory"]
    samples = attempt["job_memory_samples"]
    assert memory["limit_mib"] == 1536 and memory["peak_bytes"] == max(sample["peak_bytes"] or 0 for sample in samples)
    peak = memory["peak_bytes"] / (2 ** 20)
    input_tokens = comparisons["input_tokens"]
    intermediate = comparisons["input_minus_cached"]
    executions = {
        "approval_sha256": APPROVAL, "corrected_executable_sha256": EXE, "source_revision": package["revision"],
        "cli_version": attempt["official_codex_version"], "authentication": attempt["isolated_authentication"],
        "accepted_attempts": 1, "provider_turn_completed": True, "cli_exit": 0,
        "duration_seconds": observed["runner_duration_seconds"], "application_state": actual_db["state"],
        "application_report_rows": actual_db["report_count"], "application_correlated_diagnostic_calls": 1,
        "provider_acceptance_status": "incomplete", "reason": "response_schema",
        "retry_performed": False, "previous_failed_database_sha256": FAILED_DB,
    }
    restart = {"first": first, "second": second, "observed_desktop_controls": ui,
               "stored": actual_db, "prior_failed_record": earlier_db, "fresh_process_verification": reopened}
    contents = {
        "AUTHENTICATED_CODEX_ACCEPTANCE.md": markdown("Authenticated Codex acceptance",
            "The application executed exactly one explicitly approved synthetic Codex turn using the corrected embedded "
            "adapter and exact packaged MCP broker. The isolated profile was authenticated. Codex exited with code 0 "
            "after 21.5 seconds and emitted a successful terminal turn.",
            "The application accepted and corroborated the typed MCP call, then rejected the response at its final-message "
            "schema gate. The independent observer recovered a valid structured report. The application archive contains "
            "zero report rows and preserves the matching tool receipt as sanitized failure diagnostic evidence.",
            "The authenticated end-to-end gate remains incomplete. The one approval was consumed and the request was never retried."),
        "ACTUAL_MCP_TOOL_JOURNAL.json": payload({"provider_events": observed["observed_mcp_events"],
            "broker_journal": journal, "archive_failure_diagnostics": diagnostic["corroborated_calls"],
            "verified_report_receipts": []}),
        "STRUCTURED_PROVIDER_RESULT.json": payload({"classification": "independently recovered diagnostic evidence",
            "application_report_persisted": False, "report": report}),
        "INDEPENDENT_MATHEMATICAL_VERIFICATION.md": markdown("Independent mathematical verification",
            "Exact affine reconstruction derived slope 2 and intercept 3. The polynomial `2*x + 3` has degree one "
            "and an ordinary all-real domain. The four evaluations at −2, 0, 2 and 5 are −1, 3, 7 and 13. "
            "All four residuals are zero."),
        "PROVIDER_USAGE_REPORT.md": markdown("Provider token usage",
            f"Input increased from {input_tokens['previous']:,} to {input_tokens['current']:,} tokens, up "
            f"{input_tokens['delta']:,} or {input_tokens['relative_change_pct']:.2f}%. Cached input increased "
            f"from {comparisons['cached_input_tokens']['previous']:,} to {comparisons['cached_input_tokens']['current']:,}. "
            f"Output decreased from {comparisons['output_tokens']['previous']:,} to {comparisons['output_tokens']['current']:,}.",
            f"Input minus reported cached input increased from {intermediate['previous']:,} to {intermediate['current']:,}. "
            "Two individual runs do not isolate the effect of the shorter application prompt or establish billing."),
        "PROVIDER_MEMORY_TELEMETRY.json": payload({"current": memory, "samples": samples, "peak_mib": peak,
            "previous_peak_mib": before["job_memory"]["peak_bytes"] / (2 ** 20)}),
        "RESEARCH_ARCHIVE_VERIFICATION.md": markdown("Research archive restart",
            "The packaged Windows desktop closed and restarted as a new process against a byte-identical disposable "
            "copy of the actual archive. Research Center listed the terminal failure, reopened the selected session and "
            "returned No report when asked to verify archived claims. The original live-result archive and the copy "
            "retained one attempt, zero report rows and the same digest.",
            "The previous failed session also retained its original digest, terminal state and zero reports."),
        "RESPONSE_SCHEMA_FAILURE_ANALYSIS.md": markdown("Remaining response acceptance defect",
            "The packaged decoder consumed seven JSON records, recognized terminal completion and matched the real tool "
            "result before raising response_schema. The sanitized observer kept the valid final report. The original "
            "per-message shapes were unavailable. The evidence establishes the rejecting code path without identifying "
            "which final-message predicate triggered it.",
            "A separate local control passed with only the recovered final message. A synthetic extra unmarked agent "
            "message produced the same error category and record count. This is a representative reproduction. "
            "The authenticated stream was not replayed and no further paid request was sent."),
        "EXECUTABLE_VERIFICATION.md": markdown("Executable preservation",
            f"Exact executable SHA-256 `{EXE}` and embedded revision `{package['revision']}`. The executable "
            "matched before the authenticated acceptance and after native restart. The package was neither rebuilt "
            "nor promoted. The local acceptance ZIP and prior authenticated audit retained their sealed hashes."),
        "V4_1_PROGRESS.md": (root / "V4_1_PROGRESS.md").read_bytes(),
        "evidence/actual-authenticated-attempt.json": payload(attempt),
        "evidence/execution-summary.json": payload(executions),
        "evidence/actual-token-comparison.json": payload(comparisons),
        "evidence/independent-affine-verification.json": payload(mathematics),
        "evidence/restart-verification.json": payload(restart),
        "evidence/frozen-final-message-offline-control.json": payload(control),
        "evidence/approved-preview.json": preview.read_bytes(),
        "evidence/exact-outbound-prompt.json": (current / "exact-outbound-prompt.json").read_bytes(),
        "evidence/exact-provider-response-schema.json": (current / "exact-provider-response-schema.json").read_bytes(),
        "evidence/package-verification.json": payload(package),
        "evidence/local-acceptance-benchmark.json": sealed["FRESH_30_MINUTE_BENCHMARK.json"],
        "evidence/provider-usage-before-correction.json": payload(before["cli_observation"]["provider_usage"]),
        "evidence/desktop-reopened-archive.jpg": (desktop / "desktop-reopened-archive.jpg").read_bytes(),
        "evidence/desktop-verified-archive.jpg": (desktop / "desktop-verified-archive.jpg").read_bytes(),
    }
    return write_archive(root / "N_CRASH_V4_1_CODEX_FINAL_END_TO_END_ACCEPTANCE_AUDIT.zip", contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checksum, entries = assemble(Path.cwd(), args.run.resolve())
    print(json.dumps({"audit_sha256": checksum, "payload_entries": entries}))

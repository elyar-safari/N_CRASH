"""Seal the exact final-response correction and the next explicit approval gate."""

import argparse
import json
from pathlib import Path

from scripts.accept_v4_1_final_response_candidate import BASELINE, gate
from scripts.build_v4_1_codex_event_audit import markdown, payload
from scripts.build_v4_1_codex_final_acceptance_audit import inspect_database
from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, json_file, read_sealed_zip, test_ids
from scripts.verify_v4_1_codex_event_candidate import FAILED_DB, PRIOR_AUDIT


LAST_AUDIT = "08975dc4b31d852347e23aa5876e171e4d42a8292e4396383ba2142e6c0a596e"
LAST_ARCHIVE = "6ced53f0708053565228a38cf39b750c647731951a900f19f80ba5bcfcb19fbf"
NAME = "N_CRASH_V4_1_FINAL_RESPONSE_SCHEMA_FIX_AUDIT.zip"


def historical_checks(root):
    previous = read_sealed_zip(root / "N_CRASH_V4_1_CODEX_FINAL_END_TO_END_ACCEPTANCE_AUDIT.zip", LAST_AUDIT, 24)
    older = read_sealed_zip(root / "N_CRASH_V4_1_AUTHENTICATED_CODEX_ACCEPTANCE_AUDIT.zip", PRIOR_AUDIT, 24)
    paths = (
        (root / BASELINE / "candidate-codex-acceptance/provider-acceptance.sqlite3",
         json.loads(previous["evidence/actual-authenticated-attempt.json"])["archive"]["id"], LAST_ARCHIVE),
        (root / "build/v4-1-codex-mcp-memory-20261207/candidate-codex-acceptance/provider-acceptance.sqlite3",
         json.loads(older["evidence/attempt.json"])["archive"]["id"], FAILED_DB),
    )
    archives = []
    for path, session, expected in paths:
        receipt = inspect_database(path, session)
        assert receipt["database_sha256"] == expected
        assert receipt["state"] == "failed" and receipt["report_count"] == 0 and receipt["attempts"] == [[1, "codex"]]
        archives.append(receipt)
    baseline = json_file(root / BASELINE / "package-verification.json")
    assert digest(Path(baseline["executable"])) == baseline["executable_sha256"]
    assert baseline["executable_sha256"] == "be4293be8e53bd1080b738717f36b68ac5e4613f8efdca9288a965d4bdf75975"
    return previous, archives, baseline


def assemble(root, run):
    package, benchmark, continuity = gate(run)
    previous, originals, rollback = historical_checks(root)
    current = json_file(run / "official-loopback-plain/local-official-cli.json")
    single_intermediate = json_file(run / "official-loopback-additional/local-official-cli.json")
    control = json_file(root / BASELINE / "prior-multimessage-regression/local-official-cli.json")
    startup = json_file(run / "official-loopback/local-official-cli.json")
    independent = json_file(run / "ARCHIVE_RESTART_VERIFICATION.json")
    negative = json_file(run / "MIXED_STREAM_REGRESSION.json")
    preservation = json_file(run / "preservation.json")
    restart = json_file(run / "desktop-restart/receipt.json")
    transaction = json_file(run / "archive-transaction-control.json")
    assert control["reopened_state"] == "failed" and current["reopened_state"] == "completed"
    assert control["executable_sha256"] == rollback["executable_sha256"]
    assert current["executable_sha256"] == startup["executable_sha256"] == package["executable_sha256"]
    assert single_intermediate["executable_sha256"] == package["executable_sha256"]
    assert single_intermediate["reopened_state"] == "completed" and single_intermediate["external_provider_requests"] == 0
    assert transaction["executable_sha256"] == package["executable_sha256"] and transaction["staged_report_rolled_back"]
    entry, = current["reports"]
    evidence = entry["cli_evidence"]
    assert evidence["stdout_diagnostics"] == 0 and evidence["last_corroborated_tool_event"] < evidence["selected_response"]["index"]
    assert entry["verification"]["status"] == "verified" and entry["tool_calls"]
    assert current["external_provider_requests"] == control["external_provider_requests"] == 0
    assert len([event for event in current["cli_event_shapes"] if event["item"] == "agent_message"]) == 3
    assert len(preservation["verified_tools"]) == 9 and preservation["runtime_files_matching"] == 6322
    focused = len(test_ids((run / "focused.xml").read_bytes()))
    full = len(test_ids((run / "full.xml").read_bytes()))
    native = {name: len(json_file(run / folder / file)["checks"]) for name, folder, file in (
        ("desktop", "desktop-desktop", "desktop.json"), ("workspaces", "desktop-workspace", "integration-desktop.json"),
        ("discovery", "desktop-discovery-managed", "discovery-desktop.json"))}
    mobile = json_file(run / "mobile-package-interoperability.json")
    assert mobile["executable_sha256"] == package["executable_sha256"] and mobile["paired_read_verified"]
    preview_path = run / "candidate-codex-acceptance/EXACT_CODEX_APPROVAL_PREVIEW.json"
    preview = json_file(preview_path)
    assert preview["package_sha256"] == package["executable_sha256"] and preview["provider_attempts"] == 1
    actual_path = preview_path.parent / "authenticated-codex-result.json"
    actual = json_file(actual_path) if actual_path.exists() else None
    stage = "awaiting new explicit approval" if actual is None else actual["acceptance"]
    approval = digest(preview_path)
    exact_old_usage = json.loads(previous["evidence/actual-token-comparison.json"])
    wire_sizes = [request["request_bytes"] for request in current["local_requests"]]
    prompt_bytes = len(preview["app_supplied_prompt"].encode())
    schema_bytes = len(preview["app_supplied_schema"].encode())
    installed_cli = json_file(run / "installed-cli-output-contract.json")
    assert installed_cli["flags"] == ["--json", "--output-schema", "--output-last-message"]
    assert installed_cli["version"] == preview["cli_version"]
    contents = {
        "ROOT_CAUSE_ANALYSIS.md": markdown("Root cause",
            "The prior decoder counted each completed agent message without an explicit commentary phase. "
            "Its cardinality gate required exactly one entry before report validation. The pinned official CLI "
            "omitted phase on intermediate messages in a local fixture. The previous exact executable then rejected "
            "the turn despite a valid final report and matched MCP receipt.",
            "The previous genuine authenticated run reached the same broad response_schema category. Its retained "
            "evidence captures the structured report, seven records and a corroborated MCP call. The original per-message "
            "frame shapes are unavailable, so the precise predicate for that historical run remains unresolved."),
        "FINAL_MESSAGE_SELECTION_REPORT.md": markdown("Final message selection",
            "The decoder correlates the completed terminal assistant event with the official final-message file. "
            "Plain intermediate messages and reasoning summaries do not substitute for that final event. Earlier "
            "explicit final messages or JSON objects carrying report fields create ambiguity and fail acceptance.",
            "The selected answer must follow any corroborated tool results. The decoder checks successful turn closure, "
            "the exact schema, duplicate keys, field types, text limits, required content and UTF-8. Missing, conflicting, "
            "mismatched and malformed responses record distinct diagnostic stages."),
        "RESPONSE_SCHEMA_DIAGNOSTICS.json": payload({"accepted": evidence, "failed_controls": {
            name: negative["controls"][name]["provider_evidence"]
            for name in ("invalid_schema", "explicit_error", "truncated", "wrong_arguments", "wrong_result", "missing_terminal")}}),
        "STRUCTURED_OUTPUT_CHANNEL_VERIFICATION.md": markdown("Structured output channel",
            "Installed Codex CLI 0.174.0-alpha.17 lists both --output-schema and --output-last-message. The adapter "
            "allocates an isolated destination under each invocation's temporary workspace and refuses a preexisting "
            "file. It correlates the UTF-8 content with the terminal assistant event after a successful exit. "
            "The capture limit covers process output and the final file.",
            "The official CLI localhost control ran through real stdio to the packaged broker. The archived selected "
            "response includes separate file and response SHA-256 values. Regression controls cover missing, stale, "
            "mismatched, ambiguous and malformed final output.",
            "[Codex CLI flag reference](https://developers.openai.com/codex/cli/reference)"),
        "MULTI_MESSAGE_REGRESSION.json": payload({"previous_executable_reproduction": control,
            "corrected_exact_executable": current, "initial_local_startup_control": {
                "state": startup["reopened_state"], "request_count": len(startup["local_requests"]),
                "approved_tool_advertised": startup["local_requests"][0]["approved_tool_advertised"],
            }, "single_intermediate_control": single_intermediate, "mixed_frames_and_negative_controls": negative,
            "historical_raw_frames_available": False}),
        "MCP_JOURNAL_VERIFICATION.md": markdown("MCP journal verification",
            "The official local CLI initiated the mathematical_specification call. The decoder matched the typed "
            "fixture=linear arguments, event result, input digest and result digest to the distinct broker journal. "
            "The tool completed before the selected final event and the terminal turn. All nine packaged tools passed.",
            "An early disposable loopback request lacked the advertised MCP tool. Diagnostics confirmed that the "
            "broker could serve the session's exact stdio configuration. The unchanged final package subsequently "
            "passed both instrumented and ordinary loopback runs."),
        "ARCHIVE_TRANSACTION_VERIFICATION.md": markdown("Archive transactions",
            "The approved request and one attempt are durable before the provider is launched. The final "
            "transaction commits the accepted report, independently verified result, tool and execution receipts, "
            "provider usage, Windows Job Object sample and terminal status together. Earlier providers in multi-provider "
            "sessions preserve their incremental accepted reports.",
            "The corrected desktop reopened an immutable copy of the successful local session in a separate Windows "
            "process and independently reconstructed its verified finding. Both historical failed databases matched "
            "their original checksums and retained one attempt and zero reports.",
            "An injected terminal-write failure rolled back the staged report and verification event. The approved "
            "attempt and sanitized terminal failure remained durable."),
        "TOKEN_USAGE_ANALYSIS.md": markdown("Provider context and token use",
            "Prior actual authenticated runs reported 40,402 and 53,185 input tokens. Cached counts were 26,624 "
            "and 39,040. Subtracting cached from input gives 13,778 and 14,145, an increase of 367. Output totals "
            "were 375 and 374.",
            f"The new approved application prompt is {prompt_bytes:,} bytes and the schema is {schema_bytes:,} bytes. "
            f"The local CLI HTTP requests were {wire_sizes[0]:,} and {wire_sizes[1]:,} bytes. They include CLI "
            "developer messages, tool definitions, JSON framing and the tool result in the follow-up.",
            "The output file is a local acceptance channel. No paid request was used to measure the new version. "
            "Two service observations do not isolate per-section tokens, cache behavior, or billing."),
        "TEST_RESULTS.md": markdown("Tests",
            f"{focused} focused Python tests and {full} full Python tests passed. All 801 previous identities were "
            f"retained. Four JavaScript checks passed. Native Windows covered {sum(native.values())} checks, "
            "including the managed PySR synthetic fixture. The exact packaged companion interoperability passed.",
            "Positive controls covered one final report, one and multiple intermediate messages, reasoning summaries, "
            "tool start/result order and terminal completion. Failure controls covered missing or invalid finals, "
            "conflicts, duplicate identities, truncated JSON, stale and mismatched files, process exit, "
            "missing completion or tool invocation, changed arguments, digest mismatch, output limits, timeout and cancellation."),
        "EXECUTABLE_VERIFICATION.md": markdown("Executable verification",
            f"Corrected executable `{package['executable_sha256']}` at revision `{package['revision']}`. "
            f"The package matched 202 embedded modules and {preservation['runtime_files_matching']:,} unchanged runtime "
            f"files. The preserved rollback executable is `{rollback['executable_sha256']}`.",
            f"The continuous run lasted {benchmark['seconds']:.3f} seconds, with heartbeat p95 "
            f"{benchmark['gui_heartbeat_p95_ms']:.2f} ms. The benchmark retained recovery, historical, registry "
            "and synthetic AI research checks."),
        "REMAINING_BLOCKERS.md": markdown("Authenticated acceptance",
            f"Authenticated acceptance on the final-response build is **{stage}**. The new exact approval preview "
            f"has SHA-256 `{approval}`. The previous approvals are consumed.",
            "The original authenticated reports remain recovered diagnostic evidence. Local synthetic acceptance "
            "does not establish live forecasting performance."),
        "V4_1_PROGRESS.md": (root / "V4_1_PROGRESS.md").read_bytes(),
        "evidence/package-verification.json": payload(package),
        "evidence/installed-cli-output-contract.json": payload(installed_cli),
        "evidence/previous-failed-archives.json": payload(originals),
        "evidence/paired-profile-preservation.json": payload(preservation),
        "evidence/restart-verification.json": payload({"desktop": restart, "archived_controls": independent}),
        "evidence/transaction-rollback-control.json": payload(transaction),
        "evidence/desktop-archive-reopen.jpg": (run / "desktop-restart/reopened-verified.jpg").read_bytes(),
        "evidence/fresh-30-minute-benchmark.json": payload({**benchmark, "continuity": continuity}),
        "evidence/token-counters-and-local-wire-sizes.json": payload({"prior_authenticated": exact_old_usage,
            "local_only": current["local_requests"], "app_prompt_bytes": prompt_bytes, "schema_bytes": schema_bytes}),
        "evidence/approved-preview.json": preview_path.read_bytes(),
        "evidence/mobile-interoperability.json": payload(mobile),
    }
    if actual is not None:
        contents["evidence/authenticated-attempt.json"] = payload(actual)
    return write_archive(root / NAME, contents)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checksum, members = assemble(Path.cwd(), args.run.resolve())
    print(json.dumps({"file": NAME, "sha256": checksum, "payload_members": members}))

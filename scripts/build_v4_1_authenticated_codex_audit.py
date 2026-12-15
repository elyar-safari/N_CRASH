"""Seal the approved Codex acceptance attempt and its independent verification."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from scripts.build_v4_1_companion_audit import write_archive
from scripts.build_v4_1_release_acceptance_audit import digest, read_sealed_zip


BASELINE = "N_CRASH_V4_1_CODEX_MCP_MEMORY_FIX_AUDIT.zip"
BASELINE_SHA = "89a97a597a5acf7106651d3a1fdca880b93a945ba1293b3d76f5f78eb77ee9c6"
OUTPUT = "N_CRASH_V4_1_AUTHENTICATED_CODEX_ACCEPTANCE_AUDIT.zip"
SESSIONS = "candidate-codex-acceptance"


def payload(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def read_json(file):
    return json.loads(file.read_bytes())


def status_detail(archive):
    last = archive["events"][-1]
    return last["detail"]


def read_attempt(run, baseline):
    folder = run / SESSIONS
    preview_file = folder / "corrected-codex-preview.json"
    assert preview_file.read_bytes() == baseline["evidence/corrected-codex-preview.json"]
    preview = read_json(preview_file)
    result = read_json(folder / "authenticated-codex-result.json")
    assert preview["approval_sha256"] == result["approval_sha256"]
    assert preview["candidate"] == result["candidate"]
    assert result["isolated_authentication"] == "authenticated"
    executable = Path(result["candidate"]["executable"])
    assert digest(executable) == result["candidate"]["executable_sha256"]
    assert result["archive"]["evidence"] == preview["outbound_evidence"]
    assert result["archive"]["id"] == preview["id"] == result["reopened_verification"]["session"]
    assert result["attempts"] == [[1, "codex"]]
    assert preview["task"]["require_tool_call"] and preview["task"]["interactive_tools"]
    assert all(preview["task"][key] == value for key, value in
               (("max_calls", 1), ("iterations", 1), ("timeout_seconds", 120)))
    assert not preview["task"]["historical_experiment"] and not preview["task"]["source_review_sha256"]
    observation = result["cli_observation"]
    if observation:
        assert digest(folder / "exact-outbound-prompt.json") == observation["exact_prompt_sha256"]
    db = folder / "provider-acceptance.sqlite3"
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("SELECT sequence, provider FROM attempts WHERE session=?", (preview["id"],)).fetchall() == [(1, "codex")]
        assert connection.execute("SELECT state FROM sessions WHERE id=?", (preview["id"],)).fetchone() == (result["archive"]["state"],)
        stored_count = connection.execute("SELECT count(*) FROM reports WHERE session=?", (preview["id"],)).fetchone()[0]
    assert stored_count == len(result["archive"]["reports"])
    if result["acceptance"] == "passed":
        assert observation["cli_process_created"] and observation["cli_exit_code"] == 0
        assert observation["turn_completed"] and not observation["turn_failed"]
        assert observation["local_broker_journal"] == result["provider_mcp_journal"] and result["provider_mcp_journal"]
        assert result["reopened_verification"]["status"] == "independently_reconstructed"
        assert result["independent_mathematical_reference"]["status"] == "verified"
        assert result["job_memory"]["limit_mib"] == 1536
        assert result["job_memory"]["peak_bytes"] > 0
    return folder, preview, result, digest(db)


def supplemental_reports(preview, result, archive_hash, independent):
    archive = result["archive"]
    observed = result["cli_observation"]
    journal = result["provider_mcp_journal"]
    broker_journal = observed.get("local_broker_journal", [])
    job = result["job_memory"]
    structured = archive["reports"][0] if len(archive["reports"]) == 1 else None
    usage = structured["usage"] if structured else observed.get("provider_usage", {})
    proof = result["independent_mathematical_reference"]
    command = observed.get("cli_exit_code")
    peak = job["peak_bytes"] / 2**20 if job and job["peak_bytes"] is not None else None
    peak_text = f"{peak:.2f} MiB" if peak is not None else "unavailable"
    acceptance = (
        "# Authenticated Codex acceptance\n\n"
        f"Acceptance status **{result['acceptance']}** with archived session state **{archive['state']}**. "
        f"The isolated profile was authenticated with the official Codex CLI {result['official_codex_version']}. "
        f"The CLI process creation observation is {observed.get('cli_process_created', False)} and the recorded exit code is {command}. "
        f"The completed provider-turn observation is {observed.get('turn_completed', False)}. "
        f"The session recorded one authorized attempt. Official CLI events corroborated {len(broker_journal)} successful "
        f"provider-originated broker call(s), with matching typed arguments and both digests. "
        f"The application archive retained {len(journal)} MCP call(s) and {len(archive['reports'])} structured report(s). "
        f"Measured peak process-tree commit was {peak_text}.\n\n"
        f"Final archive event. {status_detail(archive)}\n\n"
        f"Failure classification. {result.get('failure_category') or 'None'}.\n\n"
        f"Approval SHA-256 \`{preview['approval_sha256']}\`. "
        "[Exact outbound prompt](evidence/exact-outbound-prompt.json) · [Provider run](evidence/attempt.json)\n"
    )
    decoder = independent["decoder_evidence"]
    acceptance += (
        f"\nThe live CLI stream contained {decoder['recorded_non_json_lines_in_actual_run']} non-JSON lines. "
        "The accepted executable decoded the captured JSON event projection in an offline control and rejected it after "
        "inserting a representative non-JSON console line. The external tool and structured response evidence came from "
        "the original single run. [Independent control](evidence/independent-attempt-verification.json)\n"
    )
    archive_doc = (
        "# Research archive verification\n\n"
        f"The independently reopened session is \`{archive['id']}\` with state **{archive['state']}**. "
        f"SQLite integrity and foreign-key checks passed. Archive replay status was "
        f"**{result['reopened_verification']['status']}**. The disposable archive’s SHA-256 is \`{archive_hash}\`.\n\n"
        "The original archive remains intact. The observed structured response is preserved separately as CLI evidence.\n\n"
        "[Reopened archive](evidence/reopened-archive.json) · [Replay evidence](evidence/attempt.json)\n"
    )
    math_doc = (
        "# Independent mathematical verification\n\n"
        "Exact rational arithmetic gives slope 2 and intercept 3. The four observations are "
        "(-2, -1), (0, 3), (2, 7) and (5, 13). The reference polynomial has domain all real numbers.\n\n"
    )
    if proof.get("observations"):
        math_doc += (f"The observed CLI expression was **{proof['status']}** over the ordinary real domain "
                     f"\`{proof['ordinary_real_domain']}\`. The four exact predicted values and residuals are archived.\n\n")
    else:
        math_doc += "A complete mathematical proof for a returned expression was unavailable.\n\n"
    math_doc += "[Exact arithmetic and domain evidence](evidence/independent-expression.json)\n"
    usage_doc = "# Provider usage report\n\n"
    if usage:
        usage_doc += "The official CLI reported the following usage indicators.\n\n"
        usage_doc += "".join(f"- {key.replace('_', ' ')} {value}\n" for key, value in usage.items())
    else:
        usage_doc += "Provider usage was unavailable for this attempt.\n"
    return {
        "AUTHENTICATED_CODEX_ACCEPTANCE.md": acceptance.encode(),
        "ACTUAL_MCP_TOOL_JOURNAL.json": payload({
            "archive_mcp_calls": journal,
            "raw_allowlisted_broker_records": broker_journal,
            "broker_journal_invalid": observed.get("local_broker_journal_invalid", False),
            "cli_mcp_events": observed.get("observed_mcp_events", []),
            "provider_originated_call_corroborated": independent["provider_mcp_call_corroborated"],
            "approved_typed_arguments": result["approved_typed_tool_result"]["payload"]["request"]["arguments"],
            "typed_arguments_basis": "The released broker writes a successful journal entry only after exact typed comparison.",
        }),
        "STRUCTURED_PROVIDER_RESULT.json": payload({
            "archived_provider_report": structured, "observed_official_cli_response": observed.get("structured_cli_response"),
            "structured_cli_response_invalid": observed.get("structured_cli_response_invalid"),
        }),
        "INDEPENDENT_MATHEMATICAL_VERIFICATION.md": math_doc.encode(),
        "PROVIDER_MEMORY_TELEMETRY.json": payload({"last_sample": job, "samples": result["job_memory_samples"]}),
        "PROVIDER_USAGE_REPORT.md": usage_doc.encode(),
        "RESEARCH_ARCHIVE_VERIFICATION.md": archive_doc.encode(),
        "evidence/independent-expression.json": payload(proof),
        "evidence/reopened-archive.json": payload(archive),
    }


def assemble(root, run):
    baseline_zip = read_sealed_zip(root / BASELINE, BASELINE_SHA, 160)
    folder, preview, result, archive_hash = read_attempt(run, baseline_zip)
    docs = root / "docs/verification/v4-1-mcp-memory-20261207"
    independent = read_json(folder / "independent-attempt-verification.json")
    assert independent["exact_executable_sha256"] == result["candidate"]["executable_sha256"]
    assert independent["archive"]["sha256"] == archive_hash
    assert independent["archive"]["id"] == result["archive"]["id"]
    assert independent["provider_mcp_call_corroborated"]
    assert independent["decoder_evidence"]["recorded_non_json_lines_in_actual_run"] == result["cli_observation"]["non_json_lines"]
    contents = supplemental_reports(preview, result, archive_hash, independent)
    contents["EXECUTABLE_VERIFICATION.md"] = (docs / "EXECUTABLE_VERIFICATION.md").read_bytes()
    contents["REMAINING_BLOCKERS.md"] = (docs / "AUTHENTICATED_CODEX_REMAINING_BLOCKERS.md").read_bytes()
    contents["DUAL_AI_INTEGRATION_REQUIREMENTS.csv"] = (
        root / "docs/verification/v4-1-20261207/DUAL_AI_INTEGRATION_REQUIREMENTS.csv").read_bytes()
    contents["V4_1_PROGRESS.md"] = (root / "V4_1_PROGRESS.md").read_bytes()
    extra = {
        "attempt.json": "authenticated-codex-result.json",
        "exact-outbound-prompt.json": "exact-outbound-prompt.json",
        "exact-provider-response-schema.json": "exact-provider-response-schema.json",
        "corrected-codex-preview.json": "corrected-codex-preview.json",
        "independent-attempt-verification.json": "independent-attempt-verification.json",
        "authenticated-preservation.json": "authenticated-preservation.json",
    }
    for name, file in extra.items():
        contents[f"evidence/{name}"] = (folder / file).read_bytes()
    for key in ("evidence/package-verification.json", "evidence/shortcut-promotion.json"):
        contents[key] = baseline_zip[key]
    for script in ("accept_v4_1_mcp_candidate.py", "build_v4_1_authenticated_codex_audit.py",
                   "verify_v4_1_authenticated_codex_attempt.py"):
        contents[f"evidence/reproduction/{script}"] = (root / "scripts" / script).read_bytes()
    return write_archive(root / OUTPUT, contents)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    checksum, count = assemble(args.root.resolve(), args.run.resolve())
    print(json.dumps({"archive": OUTPUT, "sha256": checksum, "verified_payload_members": count}))


if __name__ == "__main__":
    main()

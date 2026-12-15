"""Prepare or execute one explicitly approved quality review on the accepted V4.3 runtime."""

import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from unittest.mock import patch

from scripts.accept_v4_1_codex_event_candidate import profile_inputs
from scripts.accept_v4_1_mcp_candidate import cli_failure_category, safe_broker_journal
from scripts.accept_v4_2_historical_aggregate import COHORT, DATASET, KNOWN, inputs, save
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


BASE = Path("build/v4-3-data-integrity-20261208")
SOURCE = Path("build/v4-2-adaptive-validation-20261208/historical-codex-verified-harness/permitted-development-research.sqlite3")
PACKAGE = "eeb60b9222465a141ac7806a08c900c67a2089b83acfc20d8b183a17440ac0e1"
REVISION = "7a103e3ef75d8de15d42599c038e79f4ca418aa0"
PREVIEW = "EXACT_CODEX_QUALITY_APPROVAL_PREVIEW.json"
PROMPT = "EXACT_OUTBOUND_PROMPT.json"
RESEARCH = "frozen-development.sqlite3"
ARCHIVE = "historical-quality-review.sqlite3"
RESULT = "authenticated-quality-result.json"
TOOL = "statistical_assumptions"


@contextmanager
def runtime():
    identity = json_file(BASE / "package-verification.json")
    exe = Path(identity["executable"]).resolve()
    assert digest(exe) == identity["executable_sha256"] == PACKAGE
    assert json_file(exe.parent / "_internal/build-identity.json")["revision"] == REVISION
    loader = FrozenProject(exe)
    sys.meta_path.insert(0, loader)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(exe), _MEIPASS=str(loader.directory)):
            yield
    finally:
        sys.meta_path.remove(loader)


def profile_identity(known, status):
    return {"cli_sha256": digest(Path(known["executable"])), "cli_version": status.version,
            "authentication": status.authentication, "profile_configuration_sha256": profile_inputs(known)}


def validate_scope(evidence):
    summary = evidence["historical_summary"]
    assert summary["cohort_sha256"] == COHORT and summary["eligible_completed"] == 19_390
    assert summary["scope_records"] == 22_101 and summary["capture_completeness"] == "unknown"
    assert summary["qualification"] == "descriptive_only"
    tool, = evidence["tool_results"]
    assert tool["payload"]["request"] == {"tool": TOOL, "arguments": {}}
    assert "fixture" not in evidence and "approved_source_review" not in evidence
    assert len(json.dumps(evidence).encode()) < 8_192 and "feed-" not in json.dumps(evidence)
    return tool


def prepare(folder, known):
    from n_crash import ai_research, research_providers
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB

    root = Path(known["profile"]).parent
    status = research_providers.CliProvider("codex", root, executable=known["executable"]).probe(Event())
    if status.authentication != "authenticated":
        raise ValueError("The isolated Codex profile is unavailable or requires authentication.")
    folder.mkdir(parents=True)
    original = digest(SOURCE)
    with closing(sqlite3.connect(SOURCE.resolve().as_uri() + "?mode=ro", uri=True)) as source, closing(
            sqlite3.connect(folder / RESEARCH)) as copy:
        source.backup(copy)
    task = ai_research.Task("V4.3 historical evidence quality review", "codex", "linear", max_calls=1,
                            iterations=1, timeout_seconds=120, quality_dataset=DATASET, interactive_tools=True,
                            require_tool_call=True, tool_requests=({"tool": TOOL, "arguments": {}},))
    session = ai_research.create(folder / ARCHIVE, task, research_path=folder / RESEARCH)
    archived = ai_research.read(folder / ARCHIVE, session)
    assert archived["revision"] == REVISION and archived["state"] == "awaiting_approval" and digest(SOURCE) == original
    validate_scope(archived["evidence"])
    exact = inputs(ai_research.Task(**archived["task"]), session, archived["evidence"])
    preview = {"package_sha256": PACKAGE, "runtime_revision": REVISION, "session": session, "provider": "codex",
               "attempts": 1, "iterations": 1, "timeout_seconds": 120, "memory_mib": DEFAULT_MEMORY_MIB,
               "source_dataset_sha256": original, "disposable_research_sha256": digest(folder / RESEARCH),
               **profile_identity(known, status), **exact}
    save(folder / PREVIEW, preview)
    (folder / PROMPT).write_bytes(exact["prompt"].encode("utf-8"))
    print(json.dumps({"status": "awaiting_explicit_approval", "preview_sha256": digest(folder / PREVIEW),
                      "outbound_sha256": digest(folder / PROMPT), "bytes": (folder / PROMPT).stat().st_size,
                      "session": session, "authentication": status.authentication}))


def execute(folder, known, approved):
    from n_crash import ai_research, research_providers
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB

    if not approved or digest(folder / PREVIEW) != approved or (folder / "approved-attempt-consumed.json").exists():
        raise ValueError("The exact preview needs a fresh, unused explicit approval.")
    preview = json_file(folder / PREVIEW)
    assert preview["package_sha256"] == PACKAGE and preview["runtime_revision"] == REVISION
    store, research = folder / ARCHIVE, folder / RESEARCH
    assert preview["source_dataset_sha256"] == digest(SOURCE)
    assert preview["disposable_research_sha256"] == digest(research)
    session, cancel = preview["session"], Event()
    archive = ai_research.read(store, session)
    assert archive["state"] == "awaiting_approval" and archive["revision"] == REVISION
    task = ai_research.Task(**archive["task"])
    assert task.schedule == ("codex",) and task.timeout_seconds == 120 and task.max_calls == 1
    assert task.quality_dataset == DATASET and task.require_tool_call and not task.historical_experiment
    tool = validate_scope(archive["evidence"])
    exact = inputs(task, session, archive["evidence"])
    assert all(preview[key] == value for key, value in exact.items())
    prompt = (folder / PROMPT).read_bytes()
    assert prompt == exact["prompt"].encode("utf-8")
    profile = Path(known["profile"]).parent
    status = research_providers.CliProvider("codex", profile, executable=known["executable"]).probe(cancel)
    assert status.authentication == "authenticated"
    assert all(preview[key] == value for key, value in profile_identity(known, status).items())
    original_runner = research_providers.run_cli
    diagnostics = {}

    def observed_runner(argv, workspace, env, message, timeout, token, **limits):
        assert not diagnostics and message.encode("utf-8") == prompt
        assert json_file(workspace / "schema.json") == exact["schema"]
        assert 0 < timeout <= 120 and limits["memory_mib"] == preview["memory_mib"] == DEFAULT_MEMORY_MIB
        diagnostics["runner_entered"] = True
        code, output, duration = None, "", None
        try:
            code, output, duration = original_runner(argv, workspace, env, message, timeout, token, **limits)
            return code, output, duration
        finally:
            journal, invalid = safe_broker_journal(workspace / "approved-tools.calls", tool["sha256"], tool_name=TOOL)
            diagnostics.update({"exit_status": code, "duration_seconds": duration, "broker_receipts": journal,
                                "invalid_broker_journal": invalid,
                                "failure_category": cli_failure_category(output + "\n" + getattr(output, "stderr", ""), code)})

    def provider(name, root, *, model):
        assert name == "codex" and root == profile
        return research_providers.CliProvider(name, root, model=model, executable=known["executable"],
                                             runner=observed_runner, memory_mib=DEFAULT_MEMORY_MIB)

    with (folder / "approved-attempt-consumed.json").open("x", encoding="utf-8") as latch:
        json.dump({"preview_sha256": approved, "session": session, "attempts_authorized": 1}, latch)
    with patch.object(research_providers, "run_cli", observed_runner):
        ai_research.start(store, session, exact["application_approval_fingerprint"], cancel, profile,
                          provider_factory=provider, research_path=research)
    archived = ai_research.read(store, session)
    verification = ai_research.verify_archive(store, session, research_path=research)
    with closing(sqlite3.connect(store.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        attempts = [list(row) for row in db.execute("SELECT sequence,provider FROM attempts WHERE session=?", (session,))]
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    reports = archived["reports"]
    called = [call for entry in reports for call in entry.get("tool_calls", ())]
    corroboration = reports[0].get("cli_evidence", {}) if reports else {}
    expected = {"name": TOOL, "input_sha256": tool["sha256"], "result_sha256": tool["sha256"]}
    passed = (attempts == [[1, "codex"]] and diagnostics.get("exit_status") == 0 and not diagnostics.get("invalid_broker_journal")
              and called == diagnostics.get("broker_receipts") == [expected] and len(reports) == 1
              and reports[0]["execution"] == "provider CLI" and corroboration.get("turn_completed") is True
              and corroboration.get("corroborated_calls") == [dict(expected, arguments={})]
              and archived["state"] == "no_supported_relationship" and archived["scientific_status"] == "unverified"
              and reports[0]["verification"]["status"] == "unverified" and verification["status"] == "independently_reconstructed")
    assert preview["source_dataset_sha256"] == digest(SOURCE) and preview["disposable_research_sha256"] == digest(research)
    save(folder / RESULT, {"status": "passed" if passed else "incomplete", "preview_sha256": approved,
         "package_sha256": PACKAGE, "session": session, "authentication": status.authentication,
         "attempts": attempts, "typed_tool_receipts": corroboration.get("corroborated_calls", []),
         "diagnostics": diagnostics, "archive": archived, "verification": verification})
    print(json.dumps({"status": "passed" if passed else "incomplete", "reports": len(reports), "attempts": len(attempts),
                      "verified_tool_receipts": len(called), "archive_state": archived["state"], "cli_exit_status": diagnostics.get("exit_status")}))


def reopen(folder):
    from n_crash import ai_research

    result = json_file(folder / RESULT)
    archive = ai_research.read(folder / ARCHIVE, result["session"])
    verification = ai_research.verify_archive(folder / ARCHIVE, result["session"], research_path=folder / RESEARCH)
    assert archive == result["archive"] and verification == result["verification"]
    save(folder / "reopened-quality-archive.json", {"session": result["session"], "report_count": len(archive["reports"]),
         "package_sha256": PACKAGE, "scientific_status": archive["scientific_status"], "verification": verification})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--approval")
    mode.add_argument("--reopen", action="store_true")
    args = parser.parse_args()
    with runtime():
        known = json_file(KNOWN)["providers"]["codex"]
        if args.reopen:
            reopen(args.folder)
        elif args.approval:
            execute(args.folder, known, args.approval)
        else:
            prepare(args.folder, known)

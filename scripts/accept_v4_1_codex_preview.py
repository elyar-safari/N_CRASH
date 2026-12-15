"""Run one approved operational Codex preview and verify its saved result."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from unittest.mock import patch

from scripts.audit_v4_1_operational_local import json_file, write_receipt
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import BUILD, EXE, RELEASE, digest


def open_attempts(database, identifier):
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        check = db.execute("PRAGMA integrity_check").fetchone()[0]
        assert check == "ok"
        return db.execute(
            "SELECT sequence, provider FROM attempts WHERE session=? ORDER BY sequence", (identifier,)
        ).fetchall()


def run(run_folder, output, approval):
    identity = json_file(run_folder / "package-verification.json")
    executable = Path(identity["executable"]).resolve()
    assert digest(executable) == EXE and identity["revision"] == RELEASE and identity["build_sha256"] == BUILD
    frozen = FrozenProject(executable)
    sys.meta_path.insert(0, frozen)

    from n_crash import ai_research
    from n_crash.model_provenance import state_digest
    from n_crash.research_providers import CliProvider

    receipts = run_folder / "operational-receipts"
    preview = json_file(receipts / "codex-outbound-preview.json")
    assert len(approval) == 64 and approval == preview["approval_sha256"] and preview["provider_order"] == ["codex"]
    database = receipts / "provider-previews.sqlite3"
    assert database.is_file()
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        (identifier,) = [identifier for identifier, task in db.execute("SELECT id, task FROM sessions")
                         if json.loads(task) == preview["task"]]
    original = ai_research.read(database, identifier)
    task = ai_research.Task(**original["task"])
    assert task.schedule == ("codex",) and task.max_calls == task.iterations == 1 and task.timeout_seconds == 120
    assert task.interactive_tools and not task.historical_experiment and not task.source_review_sha256
    assert original["state"] == "awaiting_approval" and not original["reports"] and not open_attempts(database, identifier)
    assert original["evidence"] == preview["outbound_evidence"]
    assert ai_research.approval_fingerprint(task, original["evidence"]) == approval
    assert state_digest(ai_research.outbound_evidence(task)) == state_digest(original["evidence"])

    known = json_file(run_folder / "external-acceptance.json")["providers"]["codex"]
    profile = Path(known["profile"]).parent
    codex_path = known["executable"]
    cancel = Event()
    probe = CliProvider("codex", profile, executable=codex_path).probe(cancel)
    assert probe.authentication == "authenticated"

    def configured_adapter(provider, profile_root, *, model):
        assert provider == "codex" and profile_root == profile
        return CliProvider(provider, profile_root, model=model, executable=codex_path)

    # Use the archived release adapter and its real runner with the accepted executable as the stdio broker.
    with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(frozen.directory)):
        ai_research.start(database, identifier, approval, cancel, profile, provider_factory=configured_adapter)

    archived = ai_research.read(database, identifier)
    verification = ai_research.verify_archive(database, identifier)
    attempts = open_attempts(database, identifier)
    assert attempts == [(1, "codex")]
    assert archived["evidence"] == original["evidence"]
    (tool,) = original["evidence"]["tool_results"]
    call_digest = state_digest(tool["payload"])
    assert call_digest == tool["sha256"]
    expected_call = {"name": "mathematical_specification", "input_sha256": call_digest, "result_sha256": call_digest}
    calls = [call for report in archived["reports"] for call in report.get("tool_calls", [])]
    passed = (
        archived["state"] == "completed" and len(archived["reports"]) == 1 and bool(calls)
        and all(call == expected_call for call in calls)
        and verification["status"] == "independently_reconstructed"
        and verification["evidence_digest"] == approval
        and all(report["execution"] == "provider CLI" and report["verification"]["status"] == "verified"
                for report in archived["reports"])
    )
    receipt = {
        "acceptance": "passed" if passed else "incomplete",
        "attempts": attempts,
        "provider": {"name": "codex", "version": probe.version, "authenticated": True},
        "executable_sha256": EXE,
        "release": RELEASE,
        "build_sha256": BUILD,
        "approval_sha256": approval,
        "broker_executable": executable.name,
        "archive": archived,
        "reopened_verification": verification,
        "approved_tool": tool,
        "successful_mcp_calls": len(calls),
    }
    write_receipt(output, receipt)
    print(json.dumps({"state": archived["state"], "acceptance": receipt["acceptance"],
                      "successful_mcp_calls": len(calls), "reports": len(archived["reports"])}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--approval", required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose an unused acceptance receipt path.")
    run(args.run_folder.resolve(), args.output.resolve(), args.approval)


if __name__ == "__main__":
    main()

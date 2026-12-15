"""Inject a terminal-write failure in the frozen coordinator's disposable archive."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from threading import Event
from unittest.mock import patch

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, json_file


def control(run):
    from n_crash import ai_research
    from n_crash.research_providers import ProviderError, Response

    accepted = json_file(run / "official-loopback-plain/local-official-cli.json")["reports"][0]
    target = run / "archive-transaction-control.sqlite3"
    assert not target.exists()
    task = ai_research.Task("Disposable terminal-write control", "codex", "linear", max_calls=1,
                            require_tool_call=True, interactive_tools=True, tool_requests=(
                                {"tool": "mathematical_specification", "arguments": {"fixture": "linear"}},))
    identifier = ai_research.create(target, task)
    saved = ai_research.read(target, identifier)
    approval = ai_research.approval_fingerprint(task, saved["evidence"])
    executions = []

    class LocalAcceptedResponse:
        def submit(self, prompt, timeout, cancel):
            executions.append(True)
            return Response(accepted["report"], accepted["usage"], accepted["elapsed_seconds"],
                            tool_calls=tuple(accepted["tool_calls"]), cli_evidence=accepted["cli_evidence"],
                            memory=accepted["provider_memory"])

    event = ai_research._event
    interrupted = []

    def interrupt_last_transition(database, identifier, state, detail):
        if state == "completed":
            staged = database.execute("SELECT COUNT(*) FROM reports WHERE session=?", (identifier,)).fetchone()[0]
            assert staged == 1
            interrupted.append(True)
            raise ProviderError("failed", "Disposable terminal write fault.",
                                evidence={"category": "test_terminal_transaction"})
        return event(database, identifier, state, detail)

    with patch.object(ai_research, "_event", interrupt_last_transition):
        outcome = ai_research.start(target, identifier, approval, Event(), run,
                                    provider_factory=lambda *_args, **_kwargs: LocalAcceptedResponse())
    assert executions == interrupted == [True]
    assert outcome["state"] == "failed" and outcome["reports"] == []
    assert all(item["state"] != "verifying" for item in outcome["events"])
    assert ai_research.read(target, identifier) == outcome
    assert ai_research.verify_archive(target, identifier)["status"] == "no_report"
    with sqlite3.connect(target.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as archive:
        assert archive.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert archive.execute("SELECT COUNT(*) FROM reports").fetchone() == (0,)
        assert archive.execute("SELECT sequence,provider FROM attempts").fetchall() == [(1, "codex")]
    return {"terminal_write_fault_injected": True, "staged_report_rolled_back": True,
            "verification_event_rolled_back": True, "preserved_attempts": 1, "reopened_state": outcome["state"],
            "external_requests": 0, "archive_sha256": digest(target), "sanitized_events": outcome["events"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    package = json_file(run / "package-verification.json")
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"]
    frozen = FrozenProject(executable)
    sys.meta_path.insert(0, frozen)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(frozen.directory)):
            result = control(run)
    finally:
        sys.meta_path.remove(frozen)
    result["executable_sha256"] = package["executable_sha256"]
    (run / "archive-transaction-control.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("reopened_state", "staged_report_rolled_back", "preserved_attempts")}))


if __name__ == "__main__":
    main()

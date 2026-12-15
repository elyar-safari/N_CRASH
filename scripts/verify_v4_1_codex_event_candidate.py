"""Exercise the exact packaged decoder and real packaged broker without a provider request."""

import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from threading import Event
from unittest.mock import patch

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest, read_sealed_zip
from scripts.verify_v4_1_authenticated_codex_attempt import verify_observed_math


PRIOR_AUDIT = "8580e9c2c0e61c914f2a53d526d03c5d4e4993ad59c736eb4fc1ed74eb2a51f8"
FAILED_DB = "d39580b824ecd32d69dcfe5eaa6cc1a14e3d5775c49cfabe3ea3baeb0a9db2c3"


def serialize(events, newline):
    return newline.join(event if isinstance(event, str) else json.dumps(event, ensure_ascii=False) for event in events)


def offline_checks(run, package, prior):
    from n_crash import ai_research, research_providers as providers
    from n_crash.model_provenance import state_digest

    target = run / "decoder-offline"
    target.mkdir()
    executable = target / "codex.exe"
    executable.touch()
    cli_projection = prior["cli_observation"]
    old_evidence = prior["archive"]["evidence"]
    report = cli_projection["structured_cli_response"]
    math = verify_observed_math(old_evidence, report)
    (observed_event,) = cli_projection["observed_mcp_events"]
    (observed_receipt,) = cli_projection["local_broker_journal"]
    tool = observed_receipt["name"]
    task = ai_research.Task("Packaged offline decoder", "codex", "linear", max_calls=1, require_tool_call=True,
                            interactive_tools=True, tool_requests=({"tool": tool, "arguments": {"fixture": "linear"}},))
    warning = sorted(providers.CODEX_APPROVAL_WARNING, key=lambda line: (line.startswith("-"), line))
    control_results = {}
    cases = ("json_only", "mixed_before", "mixed_between", "mixed_after", "explicit_error", "truncated",
             "malformed", "unknown_console", "wrong_arguments", "wrong_result", "invalid_schema",
             "missing_terminal", "missing_required_tool", "nonzero_exit", "duplicate_terminal")
    for case in cases:
        archive = target / (case + ".sqlite3")
        identifier = ai_research.create(archive, task)
        saved = ai_research.read(archive, identifier)
        entry = saved["evidence"]["tool_results"][0]
        assert entry == prior["approved_typed_tool_result"]
        approval = ai_research.approval_fingerprint(task, saved["evidence"])
        invocations = []

        def run_local(argv, directory, environment, prompt, timeout, cancel):
            assert argv[0] == str(executable) and json.loads(prompt)["evidence"] == saved["evidence"]
            assert not invocations
            invocations.append(True)
            arguments = deepcopy(observed_event["typed_arguments"])
            item = {"id": "item-0", "type": "mcp_tool_call", "server": "ncrash_research", "tool": tool,
                    "arguments": arguments}
            events = [{"type": "thread.started", "thread_id": "local-sanitized-projection"},
                      {"type": "turn.started"}]
            if case != "missing_required_tool":
                requests = [{"method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                            {"method": "tools/call", "params": {"name": tool, "arguments": arguments}}]
                messages = [{"jsonrpc": "2.0", "id": index, **request}
                            for index, request in enumerate(requests, 1)]
                child = subprocess.run([package["executable"], "--research-mcp", str(directory / "approved-tools.json"),
                                        state_digest([entry])],
                                       input=serialize(messages, "\n") + "\n", capture_output=True, text=True,
                                       encoding="utf-8", timeout=20, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
                response = json.loads(child.stdout.splitlines()[-1])["result"]["structuredContent"]
                receipt = json.loads((directory / "approved-tools.calls").read_text(encoding="utf-8"))
                assert response == entry and receipt == observed_receipt
                events.extend([{"type": "item.started", "item": {**item, "status": "in_progress"}},
                               {"type": "item.completed", "item": {**item, "status": "completed",
                                "result": {"structured_content": response}}}])
            events.extend([{"type": "item.completed", "item": {"id": "item-1", "type": "agent_message",
                            "text": json.dumps(report, ensure_ascii=False)}},
                           {"type": "turn.completed", "usage": cli_projection["provider_usage"]}])
            if case.startswith("mixed_"):
                index = {"mixed_before": 0, "mixed_between": 3, "mixed_after": len(events)}[case]
                events[index:index] = ["", *warning, " "]
            elif case == "explicit_error":
                events.insert(2, {"type": "error", "message": "private controlled error"})
            elif case == "truncated":
                events[-1] = '{"type":"turn.completed"'
            elif case == "malformed":
                events[-1] = "{broken}"
            elif case == "unknown_console":
                events.insert(2, 'random console prefix {"type":"turn.completed"}')
            elif case == "wrong_arguments":
                events[3]["item"]["arguments"] = {**arguments, "arguments": {"fixture": "constant"}}
            elif case == "wrong_result":
                events[3]["item"]["result"]["structured_content"] = {**entry, "sha256": "0" * 64}
            elif case == "invalid_schema":
                events[-2]["item"]["text"] = "{}"
            elif case == "missing_terminal":
                events.pop()
            elif case == "duplicate_terminal":
                events.append(deepcopy(events[-1]))
            if hasattr(providers, "FINAL_OUTPUT"):
                answers = [event["item"]["text"] for event in events if isinstance(event, dict)
                           and event.get("item", {}).get("type") == "agent_message"]
                if answers:
                    (directory / providers.FINAL_OUTPUT).write_text(answers[-1], encoding="utf-8")
            output = providers.CliOutput(serialize(events, "\r\n"), "deliberate stderr-only console text")
            return (13 if case == "nonzero_exit" else 0, output, cli_projection["runner_duration_seconds"])

        def factory(name, profile, model):
            return providers.CliProvider(name, profile, model=model, executable=str(executable), runner=run_local)

        result = ai_research.start(archive, identifier, approval, Event(), target, provider_factory=factory)
        reopened = ai_research.read(archive, identifier)
        verified = ai_research.verify_archive(archive, identifier)
        assert result == reopened and reopened["revision"] == package["revision"]
        try:
            ai_research.start(archive, identifier, approval, Event(), target, provider_factory=factory)
        except ValueError as error:
            assert "Approve the exact" in str(error)
        assert invocations == [True]
        with sqlite3.connect(archive) as database:
            assert database.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert database.execute("PRAGMA foreign_key_check").fetchall() == []
        if case in ("json_only", "mixed_before", "mixed_between", "mixed_after"):
            assert result["state"] == "completed" and verified["status"] == "independently_reconstructed"
            (accepted,) = reopened["reports"]
            assert accepted["report"] == report and accepted["tool_calls"] == [observed_receipt]
            assert accepted["execution"] == "local fixture"
            assert accepted["verification"]["status"] == "verified"
            detail = accepted["cli_evidence"]
            assert detail["stdout_diagnostics"] == (4 if case.startswith("mixed_") else 0)
        else:
            assert result["state"] == "failed" and verified["status"] == "no_report" and not reopened["reports"]
            detail = json.loads(reopened["events"][-2]["detail"].removeprefix("Provider evidence "))
            if case == "invalid_schema":
                assert detail["corroborated_calls"][0]["result_sha256"] == observed_receipt["result_sha256"]
        assert "private controlled error" not in json.dumps(reopened)
        assert "deliberate stderr-only console text" not in json.dumps(reopened)
        control_results[case] = {"state": result["state"], "archive_reopened": True, "verification": verified["status"],
                                 "disposable_archive_sha256": digest(archive), "report_count": len(reopened["reports"]),
                                 "provider_evidence": detail}
    return {"executable_sha256": package["executable_sha256"], "embedded_release": package["revision"],
            "cli_event_origin": "offline projection of the prior sanitized report, typed arguments and usage",
            "console_origin": "recognized warning lines reproduced by a separate offline CLI preflight",
            "tool_result_origin": "actual packaged local broker over redirected stdio with disposable snapshot",
            "raw_prior_transcript_available": False, "external_provider_requests": 0, "controls": control_results,
            "independent_math": math}


def reopen_checks(run, package):
    from n_crash import ai_research

    earlier = json.loads((run / "MIXED_STREAM_REGRESSION.json").read_bytes())
    assert earlier["executable_sha256"] == package["executable_sha256"]
    checked = {}
    for case, expected in earlier["controls"].items():
        archive = run / "decoder-offline" / (case + ".sqlite3")
        assert digest(archive) == expected["disposable_archive_sha256"]
        with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as database:
            (identifier,) = database.execute("SELECT id FROM sessions").fetchone()
            assert database.execute("SELECT COUNT(*) FROM attempts").fetchone() == (1,)
        with patch.object(subprocess, "Popen", side_effect=AssertionError("Reopening started a process")):
            saved = ai_research.read(archive, identifier)
            verification = ai_research.verify_archive(archive, identifier)
        assert saved["state"] == expected["state"] and len(saved["reports"]) == expected["report_count"]
        assert verification["status"] == expected["verification"]
        assert digest(archive) == expected["disposable_archive_sha256"]
        checked[case] = {"archive": identifier, "state": saved["state"], "archive_sha256": digest(archive),
                         "verification": verification["status"], "attempts": 1}
    return {"executable_sha256": package["executable_sha256"], "archives": checked,
            "external_provider_requests": 0, "databases_unchanged": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--reopen", action="store_true")
    args = parser.parse_args()
    package = json.loads((args.run / "package-verification.json").read_bytes())
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"]
    root = Path.cwd()
    sealed = read_sealed_zip(root / "N_CRASH_V4_1_AUTHENTICATED_CODEX_ACCEPTANCE_AUDIT.zip", PRIOR_AUDIT, 24)
    prior = json.loads(sealed["evidence/attempt.json"])
    failed_db = root / "build/v4-1-codex-mcp-memory-20261207/candidate-codex-acceptance/provider-acceptance.sqlite3"
    assert digest(failed_db) == FAILED_DB
    frozen = FrozenProject(executable)
    sys.meta_path.insert(0, frozen)
    try:
        with (patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(frozen.directory)),
              patch.object(socket.socket, "connect", side_effect=AssertionError("Offline verification opened a socket"))):
            if args.reopen:
                result = reopen_checks(args.run.resolve(), package)
            else:
                result = offline_checks(args.run.resolve(), package, prior)
    finally:
        sys.meta_path.remove(frozen)
    result["exact_modules_loaded"] = sorted(frozen.loaded)
    result["prior_failed_archive_unchanged"] = digest(failed_db) == FAILED_DB
    assert result["prior_failed_archive_unchanged"] and digest(executable) == package["executable_sha256"]
    name = "ARCHIVE_RESTART_VERIFICATION.json" if args.reopen else "MIXED_STREAM_REGRESSION.json"
    (args.run / name).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"controls": len(result["archives"] if args.reopen else result["controls"]),
                      "sha256": package["executable_sha256"],
                      "external_provider_requests": 0, "prior_record_untouched": True}))


if __name__ == "__main__":
    main()

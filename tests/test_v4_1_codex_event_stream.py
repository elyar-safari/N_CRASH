import json
import os
import sqlite3
import sys
from threading import Event, Timer

import pytest

from n_crash import ai_research, research_providers as providers


def frames(events, newline="\n"):
    return newline.join(event if isinstance(event, str) else json.dumps(event, ensure_ascii=False) for event in events)


@pytest.fixture
def wire():
    task = ai_research.Task("Local decoder regression", "codex", "linear", max_calls=1, interactive_tools=True,
                            require_tool_call=True,
                            tool_requests=({"tool": "mathematical_specification", "arguments": {"fixture": "linear"}},))
    evidence = ai_research.outbound_evidence(task)
    entry = evidence["tool_results"][0]
    receipt = {"name": "mathematical_specification", "input_sha256": entry["sha256"], "result_sha256": entry["sha256"]}
    report = dict.fromkeys(providers.REPLY_FIELDS, "Exact observations include −2.")
    report["expression"] = "2*x+3"
    tool = {"id": "tool", "type": "mcp_tool_call", "server": "ncrash_research", "tool": receipt["name"],
            "arguments": {"input_sha256": entry["sha256"], "arguments": {"fixture": "linear"}}}
    events = [
        {"type": "thread.started", "thread_id": "disposable"},
        {"type": "turn.started"},
        {"type": "item.started", "item": {**tool, "status": "in_progress"}},
        {"type": "item.completed", "item": {**tool, "status": "completed", "result": {"structured_content": entry}}},
        {"type": "item.completed", "item": {"id": "answer", "type": "agent_message", "text": json.dumps(report, ensure_ascii=False)}},
        {"type": "turn.completed", "usage": {"input_tokens": 40402, "cached_input_tokens": 26624, "output_tokens": 375}},
    ]
    return task, events, {receipt["name"]: entry}, (receipt,), report


@pytest.mark.parametrize("warning_location,newline", [(None, "\n"), (0, "\n"), (3, "\r\n"), (6, "\r\n")])
def test_strict_frames_accept_supported_diagnostics(wire, warning_location, newline):
    _, events, tools, receipts, report = wire
    if warning_location is not None:
        events[warning_location:warning_location] = ["", *sorted(providers.CODEX_APPROVAL_WARNING), " "]
    output = providers.CliOutput("\ufeff" + frames(events, newline), "arbitrary stderr diagnostics {ignored}\n")
    reply = providers.decode_response("codex", output, 1, approved_tools=tools, calls=receipts, require_tool_call=True)
    assert reply.report == report and reply.tool_calls == receipts
    assert reply.usage["input_tokens"] == 40402
    assert reply.cli_evidence["stderr_bytes"] and reply.cli_evidence["turn_completed"]
    assert reply.cli_evidence["stdout_diagnostics"] == (4 if warning_location is not None else 0)


def test_codex_allows_only_the_observed_structured_preflight_warning(wire):
    _, events, tools, receipts, _ = wire
    warning = {"type": "item.completed", "item": {"type": "error", "id": "warning",
               "message": "Model metadata for `gpt-6.2` not found. Defaulting to fallback metadata; "
                          "this can degrade performance and cause issues."}}
    events.insert(1, warning)
    reply = providers.decode_response("codex", frames(events), 1, approved_tools=tools, calls=receipts)
    assert reply.cli_evidence["startup_warnings"] == 1
    events.insert(3, events.pop(1))
    with pytest.raises(providers.ProviderError) as error:
        providers.decode_response("codex", frames(events), 1, approved_tools=tools, calls=receipts)
    assert error.value.evidence["category"] == "provider_error"


@pytest.mark.parametrize("case,category", [
    ("truncated", "malformed_event"), ("malformed", "malformed_event"), ("duplicate_key", "malformed_event"),
    ("missing_terminal", "missing_completion"), ("duplicate_terminal", "event_order"),
    ("explicit_error", "provider_error"), ("failed_turn", "provider_error"),
    ("unknown_event", "unsupported_event"), ("unauthorized_item", "unsupported_item"),
    ("conflicting_answer", "response_schema"), ("invalid_schema", "response_schema"),
    ("bad_unicode", "stream_encoding"), ("missing_tool", "missing_tool"),
    ("unauthorized_tool", "unauthorized_tool"), ("bad_arguments", "tool_arguments"),
    ("wrong_result", "tool_result"), ("bad_receipt", "tool_result"), ("unmatched_receipt", "tool_journal"),
    ("unknown_console", "unrecognized_console"), ("too_many_diagnostics", "console_limit"),
    ("output_budget", "output_limit"),
])
def test_stream_rejects_invalid_inputs(wire, case, category):
    _, events, tools, receipts, _ = wire
    if case in {"truncated", "missing_terminal"}:
        events.pop()
        if case == "truncated":
            events.append('{"type":"turn.completed"')
    elif case in {"malformed", "duplicate_key", "explicit_error", "failed_turn", "unknown_event", "unauthorized_item",
                  "bad_unicode", "unknown_console", "output_budget"}:
        events.insert(2, {
            "malformed": "{bogus", "duplicate_key": '{"type":"item.started","type":"turn.completed"}',
            "explicit_error": {"type": "error", "message": "private detail"},
            "failed_turn": {"type": "turn.failed"}, "unknown_event": {"type": "unrecognized"},
            "unauthorized_item": {"type": "item.started", "item": {"id": "bad", "type": "command_execution"}},
            "bad_unicode": "\udcff", "unknown_console": 'notice {"type":"turn.completed"}',
            "output_budget": "x" * providers.MAX_OUTPUT_BYTES,
        }[case])
    elif case == "duplicate_terminal":
        events.append(events[-1])
    elif case == "conflicting_answer":
        events.insert(-1, {"type": "item.completed", "item": {"id": "other", "type": "agent_message", "text": "{}"}})
    elif case == "invalid_schema":
        events[-2]["item"]["text"] = '{"expression":22}'
    elif case in {"missing_tool", "unmatched_receipt"}:
        del events[2:4]
        if case == "missing_tool":
            receipts = ()
    elif case == "unauthorized_tool":
        events[2]["item"]["tool"] = "other"
    elif case == "bad_arguments":
        events[3]["item"]["arguments"] = {"input_sha256": receipts[0]["input_sha256"], "arguments": {"fixture": "constant"}}
    elif case == "wrong_result":
        events[3]["item"]["result"] = {"structured_content": {"sha256": receipts[0]["input_sha256"], "payload": "changed"}}
    elif case == "bad_receipt":
        receipts = ({**receipts[0], "result_sha256": "0" * 64},)
    else:
        events[:0] = [min(providers.CODEX_APPROVAL_WARNING)] * (providers.MAX_CODEX_DIAGNOSTICS + 1)
    with pytest.raises(providers.ProviderError) as err:
        providers.decode_response("codex", frames(events), 1, approved_tools=tools, calls=receipts, require_tool_call=True)
    assert err.value.evidence["category"] == category
    assert "private detail" not in json.dumps(err.value.evidence)


@pytest.mark.parametrize("outcome", ["accepted", "response_schema", "nonzero", "tool_journal"])
def test_archive_terminal_state_and_no_second_execution(tmp_path, wire, outcome):
    task, events, _, receipts, _ = wire
    executable = tmp_path / "codex.exe"
    executable.touch()
    archive = tmp_path / "archive.sqlite3"
    identifier = ai_research.create(archive, task)
    approval = ai_research.approval_fingerprint(task, ai_research.read(archive, identifier)["evidence"])
    executions = []

    def runner(argv, directory, env, prompt, timeout, cancel):
        executions.append(prompt)
        if outcome == "response_schema":
            events[-2]["item"]["text"] = "{}"
        (directory / providers.FINAL_OUTPUT).write_text(events[-2]["item"]["text"], encoding="utf-8")
        data = receipts[0] if outcome != "tool_journal" else {**receipts[0], "result_sha256": "0" * 64}
        (directory / "approved-tools.calls").write_text(json.dumps(data) + "\n", encoding="utf-8")
        return (1 if outcome == "nonzero" else 0, providers.CliOutput(frames(events), "private: " + "x"*100), .01)

    def factory(provider, profile, model):
        return providers.CliProvider(provider, profile, model=model, executable=str(executable), runner=runner)

    result = ai_research.start(archive, identifier, approval, Event(), tmp_path, provider_factory=factory)
    reopened = ai_research.read(archive, identifier)
    assert result == reopened
    with pytest.raises(ValueError, match="Approve the exact"):
        ai_research.start(archive, identifier, approval, Event(), tmp_path, provider_factory=factory)
    assert len(executions) == 1
    assert "private: " not in json.dumps(reopened)
    if outcome == "accepted":
        assert reopened["state"] == "completed"
        assert reopened["reports"][0]["cli_evidence"]["corroborated_calls"][0]["arguments"] == {"fixture": "linear"}
        assert ai_research.verify_archive(archive, identifier)["status"] == "independently_reconstructed"
        with sqlite3.connect(archive) as database, pytest.raises(sqlite3.IntegrityError, match="immutable"):
            database.execute("INSERT OR REPLACE INTO reports SELECT * FROM reports")
    else:
        assert reopened["state"] == "failed" and not reopened["reports"]
        stored = json.loads(reopened["events"][-2]["detail"].removeprefix("Provider evidence "))
        assert stored["category"] == ("process_exit" if outcome == "nonzero" else outcome)
        if outcome == "response_schema":
            assert len(stored["corroborated_calls"]) == 1
        assert ai_research.verify_archive(archive, identifier)["status"] == "no_report"


@pytest.mark.skipif(os.name != "nt", reason="Exercises Windows process boundaries")
@pytest.mark.parametrize("operation", ["partial_reads", "limit", "cancel", "timeout"])
def test_windows_runner_bounds_both_channels(tmp_path, wire, operation):
    _, events, tools, receipts, _ = wire
    output = frames(events).encode("utf-8")
    midpoint = output.index("−".encode("utf-8")) + 1
    scripts = {
        "partial_reads": (f"sys.stdout.buffer.write({output[:midpoint]!r});sys.stdout.flush();time.sleep(.08);"
                          f"sys.stdout.buffer.write({output[midpoint:]!r});"
                          "sys.stderr.write('deliberate stderr only')"),
        "limit": "sys.stdout.write('x'*300000);sys.stderr.write('y'*300000)",
        "cancel": "time.sleep(10)", "timeout": "time.sleep(10)",
    }
    argv = [sys.executable, "-I", "-S", "-B", "-c", "import sys,time;" + scripts[operation]]
    cancel = Event()
    if operation == "partial_reads":
        code, result, duration = providers.run_cli(argv, tmp_path, os.environ.copy(), "", 8, cancel)
        assert code == 0 and result.stderr == "deliberate stderr only"
        assert providers.decode_response("codex", result, duration, approved_tools=tools, calls=receipts).tool_calls == receipts
        return
    timer = Timer(.25, cancel.set)
    if operation == "cancel":
        timer.start()
    try:
        with pytest.raises(providers.ProviderError) as err:
            providers.run_cli(argv, tmp_path, os.environ.copy(), "", .4 if operation == "timeout" else 8, cancel)
    finally:
        timer.cancel()
    assert err.value.status == {"limit": "failed", "cancel": "cancelled", "timeout": "timed_out"}[operation]


@pytest.mark.parametrize("expression,status", [
    ("2*x+3", "verified"), ("3+x+x", "verified"), ("3*x+3", "rejected"),
    ("2*x+4", "rejected"), ("(2*x+3)*(x-1)/(x-1)", "rejected"), ("__import__('sys')", "rejected"),
])
def test_independent_linear_controls(expression, status):
    assert ai_research.independent_check("linear", expression)["status"] == status


@pytest.mark.parametrize("case,issue", [
    ("plain", None), ("multiple", None), ("reasoning", None), ("missing_message", "missing_message"),
    ("bad_fields", "report_fields"), ("duplicate_json_key", "duplicate_json_key"),
    ("conflicting", "ambiguous_final"), ("mismatch", "channel_mismatch"),
    ("missing_file", "missing_file"), ("truncated", "invalid_json"),
    ("earlier_report", "ambiguous_final"), ("duplicate_item", None), ("before_tool", "report_before_tool_result"),
])
def test_final_file_correlates_with_terminal_message(wire, case, issue):
    _, events, tools, receipts, report = wire
    answer = events[-2]["item"]
    commentary = {"id": "item_830", "type": "agent_message", "text": "private progress text"}
    if case in ("plain", "multiple", "reasoning"):
        events.insert(2, {"type": "item.completed", "item": commentary})
    if case == "multiple":
        events.insert(3, {"type": "item.completed", "item": {**commentary, "id": "item_831"}})
    if case == "reasoning":
        events.insert(2, {"type": "item.completed", "item": {"id": "item_832", "type": "reasoning",
                       "text": "private reasoning summary"}})
    if case == "missing_message":
        events.pop(-2)
    if case == "bad_fields":
        answer["text"] = json.dumps({**report, "finding": 17, "private field": "private value"})
    if case == "duplicate_json_key":
        answer["text"] = '{ "expression": "2*x+3", "expression": "3*x+3" }'
    if case == "truncated":
        answer["text"] = '{"expression":"2*x+3"'
    if case in ("conflicting", "earlier_report"):
        other = {**answer, "id": "item_833", "text": json.dumps({**report, "expression": "3*x+3"})}
        if case == "conflicting":
            other["phase"] = "final_answer"
        events.insert(-2, {"type": "item.completed", "item": other})
    if case == "duplicate_item":
        events.insert(-2, {"type": "item.completed", "item": dict(answer)})
    if case == "before_tool":
        events.insert(2, events.pop(-2))
    file_text = "stale payload" if case == "mismatch" else answer["text"]
    options = dict(approved_tools=tools, calls=receipts, require_tool_call=True,
                   final_output=None if case == "missing_file" else file_text.encode(), require_final_file=True)
    if issue or case == "duplicate_item":
        with pytest.raises(providers.ProviderError) as err:
            providers.decode_response("codex", frames(events), 1, **options)
        evidence = err.value.evidence
        assert evidence["issue"] == issue if issue else evidence["category"] == "event_order"
        assert "private" not in json.dumps(evidence)
        if case == "bad_fields":
            assert evidence["invalid_fields"] == {"finding": "string_required"}
            assert evidence["unexpected_field_count"] == 1
    else:
        result = providers.decode_response("codex", frames(events), 1, **options)
        diagnostic = result.cli_evidence
        assert result.report == report and diagnostic["stage"] == "validated"
        assert diagnostic["final_channel"] == "codex_last_message_file_and_event"
        assert diagnostic["selected_response"]["message_type"] == "agent_message"
        assert "private" not in json.dumps(diagnostic)


def test_stale_output_path_blocks_process_creation(tmp_path, monkeypatch):
    executable = tmp_path / "codex.exe"
    executable.touch()
    adapter = providers.CliProvider("codex", tmp_path, executable=str(executable))
    command = adapter._command

    def preexisting(exe, workspace, broker):
        (workspace / providers.FINAL_OUTPUT).write_text("stale", encoding="utf-8")
        return command(exe, workspace, broker)

    monkeypatch.setattr(adapter, "_command", preexisting)
    monkeypatch.setattr(adapter, "_invoke", lambda *_args, **_kwargs: pytest.fail("started despite stale output"))
    with pytest.raises(providers.ProviderError) as error:
        adapter.submit("{}", 1, Event())
    assert error.value.evidence["issue"] == "stale_file"

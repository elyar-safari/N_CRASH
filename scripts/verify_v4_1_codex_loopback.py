"""Drive the official CLI through the frozen adapter against a local Responses fixture."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Event, Thread
from unittest.mock import patch
from zipfile import ZipFile

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest


class ResponsesFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        if self.path.split("?")[0] != "/v1/responses" or not 0 < length < 1_000_000:
            self.send_error(400)
            return
        body = json.loads(self.rfile.read(length))
        fixture = self.server
        index = len(fixture.requests)
        tool = "mathematical_specification"
        namespace = "mcp__ncrash_research"
        definition = next((item for item in body["tools"] if item.get("name") == namespace), {})
        advertised = any(item.get("name") == tool for item in definition.get("tools", []))
        result = next((item for item in body["input"] if item.get("type") == "function_call_output"
                       and item.get("call_id") == "local-call"), None)
        result_in_followup = result is not None and fixture.entry["sha256"] in json.dumps(result)
        roles = [item.get("role") for item in body["input"] if item.get("role")]
        fixture.requests.append({"phase": index + 1, "approved_tool_advertised": advertised,
                                 "broker_result_in_followup": result_in_followup,
                                 "tool_names": [row.get("name") for row in body.get("tools", [])],
                                 "input_roles": roles, "instructions_chars": len(body.get("instructions") or ""),
                                 "tool_contract_chars": len(json.dumps(body.get("tools", []), ensure_ascii=False)),
                                 "input_chars": len(json.dumps(body.get("input", []), ensure_ascii=False)),
                                 "schema_chars": len(json.dumps(body.get("text", {}), ensure_ascii=False)),
                                 "request_bytes": length})
        if index == 0 and advertised:
            item = {"type": "function_call", "name": tool, "namespace": namespace, "call_id": "local-call",
                    "id": "local-fc", "status": "completed", "arguments": json.dumps(fixture.arguments)}
        elif index == 1 and result_in_followup:
            item = {"type": "message", "role": "assistant", "id": "local-answer", "status": "completed",
                    "phase": "final_answer", "content": [{"type": "output_text",
                    "text": json.dumps(fixture.report, ensure_ascii=False)}]}
        else:
            self.send_error(400, "Local fixture received an unexpected phase")
            return
        usage = {"input_tokens": 23, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 7,
                 "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 30}
        response = {"id": f"local-{index}", "usage": usage}
        events = [{"type": "response.created", "response": {"id": response["id"]}},
                  {"type": "response.output_item.done", "item": item},
                  {"type": "response.completed", "response": response}]
        if index == 0 and fixture.intermediate:
            commentary = [{"type": "message", "role": "assistant", "id": f"interim-{n}", "status": "completed",
                           "content": [{"type": "output_text", "text": "Checking the approved synthetic fixture."}]}
                          for n in range(fixture.intermediate)]
            commentary.insert(1, {"type": "reasoning", "id": "local-reasoning",
                                  "summary": [{"type": "summary_text", "text": "Local reasoning fixture."}]})
            events[1:1] = [{"type": "response.output_item.done", "item": message} for message in commentary]
        stream = "".join("data: " + json.dumps(event, ensure_ascii=False) + "\n\n" for event in events).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(stream)))
        self.end_headers()
        self.wfile.write(stream)


def run_loopback(work, known, package, report, *, intermediate=0, expected_state="completed", inspect_broker=False):
    from n_crash import ai_research, research_providers, provider_resources
    from n_crash.ai_assistant import redact

    archive = work / "loopback.sqlite3"
    task = ai_research.Task("Local official CLI acceptance", "codex", "linear", max_calls=1, interactive_tools=True,
                            require_tool_call=True, tool_requests=(
                                {"tool": "mathematical_specification", "arguments": {"fixture": "linear"}},))
    identifier = ai_research.create(archive, task)
    saved = ai_research.read(archive, identifier)
    approval = ai_research.approval_fingerprint(task, saved["evidence"])
    samples = []
    event_shapes = []
    monitor = provider_resources.ProviderMemoryMonitor()

    def observe(sample):
        samples.append(sample)
        monitor.record(sample)

    original_runner = research_providers.run_cli

    def observed_runner(*args, **kwargs):
        if inspect_broker:
            import subprocess
            import tomllib

            argv, workspace, env = args[:3]
            spec = next(value for value in argv if value.startswith("mcp_servers="))
            # CLI inline tables are TOML, except for the JSON-escaped key values.
            broker = tomllib.loads(spec)["mcp_servers"]["ncrash_research"]
            init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18"}}
            sent = "\n".join(map(json.dumps, [init, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])) + "\n"
            check = subprocess.run([broker["command"], *broker["args"]], input=sent, cwd=workspace, env=env,
                                   text=True, encoding="utf-8", capture_output=True, timeout=6,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
            (work / "direct-broker-with-same-environment.json").write_text(json.dumps({
                "exit": check.returncode, "reply_count": len(check.stdout.splitlines()),
                "stderr": redact(check.stderr)[:1500], "command_matches_package": broker["command"] == package["executable"],
            }, indent=2), encoding="utf-8")
            env["RUST_LOG"] = "codex_core=debug,codex_rmcp_client=debug,codex_mcp=debug"
        code, stdout, elapsed = original_runner(*args, **kwargs)
        if inspect_broker:
            diagnostics = [redact(line)[:1000] for line in stdout.stderr.splitlines()
                           if any(pattern in line.casefold() for pattern in ("mcp", "handshake", "failed", "error"))]
            (work / "local-mcp-startup-diagnostics.json").write_text(json.dumps(diagnostics[:35]), encoding="utf-8")
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                event_shapes.append({"type": "console", "bytes": len(line.encode("utf-8", "replace"))})
                continue
            item = event.get("item") or {}
            result = item.get("result") or {}
            event_shapes.append({"type": event.get("type"), "keys": sorted(event), "item": item.get("type"),
                                 "item_keys": sorted(item), "status": item.get("status"),
                                 "phase": item.get("phase"), "result_keys": sorted(result),
                                 "local_warning": redact(item.get("message", ""))[:300] if item.get("type") == "error" else None,
                                 "terminal_error": redact(event.get("message", ""))[:300]
                                 if event.get("type") == "error" else None})
        return code, stdout, elapsed

    profile_root = work / "disposable-profile"
    adapter = research_providers.CliProvider("codex", profile_root, executable=known["codex"]["executable"],
                                             memory_mib=1536, on_memory=observe, runner=observed_runner)
    adapter.profile_directory.mkdir(parents=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), ResponsesFixture) as local:
        local.requests = []
        local.report = report
        local.intermediate = intermediate
        (local.entry,) = saved["evidence"]["tool_results"]
        local.arguments = {"input_sha256": local.entry["sha256"], "arguments": {"fixture": "linear"}}
        base = f"http://127.0.0.1:{local.server_port}/v1"
        (adapter.profile_directory / "config.toml").write_text(
            f'model_provider="local_probe"\nmodel="gpt-6.2"\nopenai_base_url="{base}"\n'
            f'[model_providers.local_probe]\nname="N_CRASH disposable local fixture"\nbase_url="{base}"\n'
            'wire_api="responses"\nrequires_openai_auth=false\nrequest_max_retries=0\nstream_max_retries=0\n',
            encoding="utf-8")
        thread = Thread(target=local.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(research_providers, "run_cli", observed_runner):
                reopened = ai_research.start(archive, identifier, approval, Event(), profile_root,
                                             provider_factory=lambda *_args, **_kwargs: adapter)
        finally:
            local.shutdown()
            thread.join()
    verification = ai_research.verify_archive(archive, identifier)
    assert ai_research.read(archive, identifier) == reopened
    result = {"executable_sha256": package["executable_sha256"], "host": "127.0.0.1",
              "external_provider_requests": 0, "fixture_usage_only": True, "local_requests": local.requests,
              "reopened_state": reopened["state"], "archive_sha256": digest(archive), "reports": reopened["reports"],
              "reopened_verification": verification, "events": reopened["events"],
              "cli_event_shapes": event_shapes,
              "peak_mib": max((sample.peak_bytes or 0 for sample in samples), default=0) / (2 ** 20)}
    (work / "local-official-cli.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert len(local.requests) == 2 and local.requests[1]["broker_result_in_followup"], result
    assert reopened["state"] == expected_state, result
    if expected_state == "failed":
        assert verification["status"] == "no_report" and not reopened["reports"]
        assert "response_schema" in reopened["events"][-2]["detail"]
        print(json.dumps({"archive": reopened["state"], "loopback_requests": len(local.requests),
                          "external_provider_requests": 0}))
        return
    assert verification["status"] == "independently_reconstructed", result
    (accepted,) = reopened["reports"]
    (corroborated,) = accepted["cli_evidence"]["corroborated_calls"]
    assert corroborated["arguments"] == local.arguments["arguments"]
    assert result["peak_mib"] < 1536
    print(json.dumps({"archive": reopened["state"], "loopback_requests": len(local.requests),
                      "outer_provider_requests": 0, "peak_mib": result["peak_mib"]}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("--output", default="official-loopback")
    parser.add_argument("--intermediate", type=int, choices=(0, 1, 2), default=0)
    parser.add_argument("--expected-state", choices=("completed", "failed"), default="completed")
    parser.add_argument("--inspect-broker", action="store_true")
    args = parser.parse_args()
    package = json.loads((args.run / "package-verification.json").read_bytes())
    executable = Path(package["executable"])
    assert digest(executable) == package["executable_sha256"]
    known = json.loads((args.previous / "external-acceptance.json").read_bytes())["providers"]
    with ZipFile("N_CRASH_V4_1_CODEX_FINAL_END_TO_END_ACCEPTANCE_AUDIT.zip") as source:
        report = json.loads(source.read("STRUCTURED_PROVIDER_RESULT.json"))["report"]
    target = (args.run / args.output).resolve()
    target.mkdir()
    frozen = FrozenProject(executable)
    sys.meta_path.insert(0, frozen)
    try:
        with patch.multiple(sys, create=True, frozen=True, executable=str(executable), _MEIPASS=str(frozen.directory)):
            run_loopback(target, known, package, report, intermediate=args.intermediate,
                         expected_state=args.expected_state, inspect_broker=args.inspect_broker)
    finally:
        sys.meta_path.remove(frozen)


if __name__ == "__main__":
    main()

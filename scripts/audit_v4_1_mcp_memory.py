"""Exercise the original and corrected Windows broker without an external model request."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import Event, Thread
from time import monotonic, sleep

import psutil

from n_crash.model_provenance import state_digest
from n_crash.provider_resources import DEFAULT_MEMORY_MIB
from n_crash.research_providers import CliProvider, ProviderError, _resume, run_cli
from n_crash.windows_job import MIB, WorkerMemory


class Loopback(BaseHTTPRequestHandler):
    @staticmethod
    def advertised_tools(entries):
        for item in entries:
            yield item.get("name", "")
            yield from Loopback.advertised_tools(item.get("tools", ()))

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        if not 0 < length < 1_000_000:
            self.send_error(400)
            return
        request = json.loads(self.rfile.read(length))
        names = list(self.advertised_tools(request.get("tools", [])))
        self.server.receipts.append({"path": self.path.split("?")[0], "tool_names": names})
        self.send_error(503, "Local diagnostic intentionally returns no model result")

    def log_message(self, *_):
        pass


def pipe_control(executable, cap, snapshot, entry, folder):
    expected = {"input_sha256": entry["sha256"], "arguments": {"fixture": "linear"}}
    calls = (
        ("initialize", {"protocolVersion": "2025-06-18"}),
        ("tools/list", {}),
        ("tools/call", {"name": "mathematical_specification", "arguments": expected}),
        ("tools/call", {"name": "mathematical_specification",
                        "arguments": {**expected, "arguments": {"fixture": "quadratic"}}}),
    )
    wire = b"".join(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}).encode()
                    + b"\n" for number, (method, params) in enumerate(calls, 1))
    folder.mkdir()
    packet = folder / "approved-tools.json"
    packet.write_text(json.dumps(snapshot), encoding="utf-8")
    job = WorkerMemory()
    started = monotonic()
    argv = [str(executable), "--research-mcp", str(packet), state_digest(snapshot)]
    with subprocess.Popen(argv, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW | 0x00000004) as process:
        try:
            job.configure(cap, child_pid=process.pid)
            _resume(process.pid)
            try:
                stdout, stderr = process.communicate(wire, timeout=12)
            except subprocess.TimeoutExpired:
                job.drain_children()
                stdout, stderr = process.communicate(timeout=5)
            peak = job.peak_commit()
        finally:
            job.drain_children()
            job.close()
    journal_path = packet.with_suffix(".calls")
    journal = [json.loads(line) for line in journal_path.read_text().splitlines()] if journal_path.is_file() else []
    replies = [json.loads(line) for line in stdout.splitlines() if line.startswith(b"{")]
    return {"memory_mib": cap, "peak_mib": peak / MIB if peak is not None else None,
            "elapsed_seconds": monotonic() - started, "exit": process.returncode,
            "memory_error": b"MemoryError" in stderr, "replies": replies, "journal": journal}


def codex_loopback(executable, known, cap, fixture, folder, server):
    folder.mkdir()
    provider = CliProvider("codex", folder / "profile", executable=known["codex"]["executable"], memory_mib=cap)
    env = provider._environment()
    base = f"http://127.0.0.1:{server.server_port}/v1"
    (provider.profile_directory / "config.toml").write_text(
        f'model_provider="local_probe"\nmodel="gpt-6.2"\nopenai_base_url="{base}"\n'
        f'[model_providers.local_probe]\nname="N_CRASH local diagnostic"\nbase_url="{base}"\n'
        'wire_api="responses"\nrequires_openai_auth=false\nrequest_max_retries=0\nstream_max_retries=0\n',
        encoding="utf-8",
    )
    packet = folder / "approved-tools.json"
    packet.write_text(json.dumps(fixture), encoding="utf-8")
    broker = {"command": str(executable), "args": ["--research-mcp", str(packet), state_digest(fixture)],
              "names": ["mathematical_specification"]}
    sample = []
    offset = len(server.receipts)
    code, output, elapsed = run_cli(provider._command(provider.executable(), folder, broker), folder,
                                    env, "Local startup diagnostic only.", 35, Event(),
                                    memory_mib=cap, on_memory=sample.append)
    assert code and re.search(r"unexpected status 503", output)
    observed = server.receipts[offset:]
    assert len(observed) == 1 and observed[0]["path"] == "/v1/responses"
    assert any("mathematical_specification" in name for name in observed[0]["tool_names"]), observed
    assert any(item.committed_bytes is not None and item.committed_bytes > 0 for item in sample)
    return {"limit_mib": cap, "local_http_requests": observed, "seconds": elapsed,
            "peak_mib": max(item.peak_bytes or 0 for item in sample) / MIB,
            "maximum_sampled_current_mib": max(item.committed_bytes or 0 for item in sample) / MIB,
            "response": "intentional loopback 503 without a model result"}


def resource_controls(folder):
    folder.mkdir()
    env = CliProvider("codex", folder / "offline")._environment()
    code = (
        "import ctypes,os; k=ctypes.WinDLL('kernel32',use_last_error=True); "
        "k.VirtualAlloc.argtypes=(ctypes.c_void_p,ctypes.c_size_t,ctypes.c_ulong,ctypes.c_ulong); "
        "k.VirtualAlloc.restype=ctypes.c_void_p; p=k.VirtualAlloc(None,1100*2**20,0x3000,4); "
        "print('over-budget allocation refused' if p is None else 'allocation unexpectedly succeeded')"
    )
    result = run_cli([sys.executable, "-S", "-c", code], folder, env, "", 8, Event(), memory_mib=1024)
    assert result[0] == 0 and "over-budget allocation refused" in result[1]
    states = {}
    for mode in ("cancelled", "timed_out"):
        pid_file = folder / (mode + ".pid")
        spawn = (
            "import pathlib,subprocess,sys,time; "
            "child=subprocess.Popen([sys.executable,'-S','-c','import time;time.sleep(30)']); "
            "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); time.sleep(30)"
        )
        cancel = Event()

        def wait_for_child():
            for _ in range(100):
                if pid_file.is_file() and pid_file.stat().st_size:
                    cancel.set()
                    return
                sleep(.025)

        watcher = Thread(target=wait_for_child, daemon=True)
        if mode == "cancelled":
            watcher.start()
        try:
            run_cli([sys.executable, "-S", "-c", spawn, str(pid_file)], folder, env, "",
                    4 if mode == "cancelled" else 1.5, cancel, memory_mib=1024)
        except ProviderError as error:
            assert error.status == mode
        else:
            raise AssertionError(f"Expected {mode}")
        descendant = int(pid_file.read_text())
        try:
            psutil.Process(descendant).wait(timeout=4)
        except psutil.NoSuchProcess:
            pass
        states[mode] = {"descendant_gone": True}
    return {"over_budget_allocation_refused": True, "outcomes": states}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("--output", default="local-mcp-controls")
    args = parser.parse_args()
    run, prior = args.run.resolve(), args.previous.resolve()
    folder = run / args.output
    folder.mkdir()
    old = Path(json.loads((run / "frozen-candidate.json").read_bytes())["shortcuts"]["target"])
    new = Path(json.loads((run / "package-verification.json").read_bytes())["executable"])
    fixture = json.loads((prior / "operational-receipts/codex-outbound-preview.json").read_bytes())["outbound_evidence"]["tool_results"]
    (entry,) = fixture
    failed = pipe_control(old, 768, fixture, entry, folder / "prior-768")
    assert failed["memory_error"] and not failed["journal"]
    corrected = {str(cap): pipe_control(new, cap, fixture, entry, folder / f"corrected-{cap}")
                 for cap in (768, 1024, DEFAULT_MEMORY_MIB)}
    for result in corrected.values():
        assert result["exit"] == 0 and len(result["replies"]) == 4 and result["peak_mib"] < 768
        assert result["replies"][2]["result"]["structuredContent"] == entry
        assert result["replies"][3]["result"]["isError"]
        assert result["journal"] == [{"name": "mathematical_specification", "input_sha256": entry["sha256"],
                                     "result_sha256": entry["sha256"]}]
    known = json.loads((prior / "external-acceptance.json").read_bytes())["providers"]
    with ThreadingHTTPServer(("127.0.0.1", 0), Loopback) as server:
        server.receipts = []
        server_thread = Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        try:
            codex = [codex_loopback(new, known, cap, fixture, folder / f"local-codex-{cap}", server)
                     for cap in (1024, DEFAULT_MEMORY_MIB)]
        finally:
            server.shutdown()
            server_thread.join()
    claude = CliProvider("claude", folder / "claude-disposable", executable=known["claude"]["executable"])
    status = claude.probe(Event())
    assert status.version and status.authentication == "Claude Console API key required"
    resources = resource_controls(folder / "resources")
    receipt = {"prior_768": failed, "corrected": corrected, "codex_local": codex, "windows_resource_controls": resources,
               "claude_local": {"version": status.version, "authentication": status.authentication},
               "external_provider_attempts": 0}
    (folder / "local-mcp-results.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps({"prior_peak_mib": failed["peak_mib"],
                      "corrected_peak_mib": {cap: row["peak_mib"] for cap, row in corrected.items()},
                      "codex_local": codex, "windows_resource_controls": resources}))


if __name__ == "__main__":
    main()

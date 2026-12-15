"""Session-scoped MCP server for already approved mathematical tool results."""

from contextlib import ExitStack
import io
import json
from pathlib import Path
import sys

from .model_provenance import state_digest


NAME = "ncrash_research"
VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
LIMIT = 12
MAX_LINE = 131_072
MAX_MESSAGES = 160


def catalog(results):
    from .research_tools import TOOL_LABELS, preview

    if not isinstance(results, list) or not 1 <= len(results) <= len(TOOL_LABELS):
        raise ValueError("Choose one or more approved mathematical tools.")
    tools = {}
    for item in results:
        request = item["payload"]["request"]
        rebuilt = preview(request)
        if rebuilt["sha256"] != item["sha256"] or state_digest(rebuilt) != state_digest(item) or request["tool"] in tools:
            raise ValueError("The approved tool results failed independent reconstruction.")
        tools[request["tool"]] = item
    return tools


def permissions(results):
    from .research_tools import TOOL_LABELS

    return [{"name": item["payload"]["request"]["tool"],
             "description": TOOL_LABELS[item["payload"]["request"]["tool"]],
             "inputSchema": {"type": "object", "required": ["input_sha256", "arguments"], "additionalProperties": False,
                             "properties": {"input_sha256": {"type": "string", "const": item["sha256"]},
                                            "arguments": {"type": "object", "additionalProperties": False,
                                                          "required": list(item["payload"]["request"]["arguments"]),
                                                          "properties": {name: {"type": "string", "const": value}
                                                                         for name, value in item["payload"]["request"]["arguments"].items()}}}},
             "outputSchema": {"type": "object", "required": ["payload", "sha256"], "additionalProperties": False,
                              "properties": {"payload": {"type": "object", "required": ["version", "request", "result", "data_scope"]},
                                             "sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}}},
             "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}
            for item in results]


def usage_valid(usage, evidence):
    configured = evidence.get("interactive_tools")
    if not configured:
        return usage in (None, [])
    if not isinstance(usage, list) or len(usage) > configured["maximum_successful_calls"]:
        return False
    approved = {entry["name"]: entry["inputSchema"]["properties"]["input_sha256"]["const"]
                for entry in configured["tools"]}
    return all(isinstance(item, dict) and item.keys() == {"name", "input_sha256", "result_sha256"}
               and approved.get(item["name"]) == item["input_sha256"] == item["result_sha256"]
               for item in usage)


def corroboration_valid(report, evidence):
    """Reopen current CLI evidence while preserving older report contracts."""
    if "cli_evidence" not in report:
        return True
    diagnostic = report["cli_evidence"]
    if (not isinstance(diagnostic, dict) or diagnostic.get("provider") != report["provider"]
            or diagnostic.get("exit_code") != 0 or diagnostic.get("turn_completed") is not True):
        return False
    unmatched = list(report.get("tool_calls", []))
    corroborated = diagnostic.get("corroborated_calls")
    if not isinstance(corroborated, list) or len(corroborated) != len(unmatched):
        return False
    approved = {item["payload"]["request"]["tool"]: item["payload"]["request"]["arguments"]
                for item in evidence.get("tool_results", [])}
    for item in corroborated:
        if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
                or item["name"] not in approved or item.get("arguments") != approved[item["name"]]):
            return False
        receipt = {key: value for key, value in item.items() if key != "arguments"}
        if receipt not in unmatched:
            return False
        unmatched.remove(receipt)
    return True


def serve(source, target, snapshot, usage_log, *, limit=LIMIT):
    tools = catalog(snapshot)
    registered = permissions(snapshot)
    calls = 0
    initialized = False

    def respond(request, **outcome):
        target.write(json.dumps({"jsonrpc": "2.0", "id": request, **outcome}, ensure_ascii=False,
                                allow_nan=False, separators=(",", ":")) + "\n")
        target.flush()

    for _ in range(MAX_MESSAGES):
        wire = source.readline(MAX_LINE+1)
        if not wire or len(wire) > MAX_LINE:
            return
        try:
            request = json.loads(wire)
            method = request["method"]
            params = request.get("params", {})
            if (request.get("jsonrpc") != "2.0" or not isinstance(method, str) or not isinstance(params, dict)
                    or ("id" in request and type(request["id"]) not in (str, int))):
                raise ValueError("Invalid request")
        except (KeyError, ValueError, TypeError):
            respond(None, error={"code": -32600, "message": "Invalid request."})
            continue
        if "id" not in request:
            continue
        identifier = request["id"]
        if method == "initialize":
            version = params.get("protocolVersion")
            initialized = True
            respond(identifier, result={"protocolVersion": version if version in VERSIONS else VERSIONS[-1],
                                        "capabilities": {"tools": {"listChanged": False}},
                                        "serverInfo": {"name": NAME, "version": "1"}})
        elif not initialized:
            respond(identifier, error={"code": -32002, "message": "Initialize the approved research server first."})
        elif method == "ping":
            respond(identifier, result={})
        elif method == "tools/list":
            respond(identifier, result={"tools": registered})
        elif method == "tools/call":
            calls += 1
            name, supplied = params.get("name"), params.get("arguments")
            entry = tools.get(name) if isinstance(name, str) else None
            expected = ({"input_sha256": entry["sha256"], "arguments": entry["payload"]["request"]["arguments"]}
                        if entry else None)
            if calls > limit or entry is None or supplied != expected:
                respond(identifier, result={"content": [{"type": "text", "text": "Tool request exceeds the approved permissions or call budget."}],
                                            "isError": True})
                continue
            record = {"name": name, "input_sha256": entry["sha256"], "result_sha256": state_digest(entry["payload"])}
            usage_log.write(json.dumps(record, ensure_ascii=False) + "\n")
            usage_log.flush()
            respond(identifier, result={"content": [{"type": "text", "text": json.dumps(entry, ensure_ascii=False)}],
                                        "structuredContent": entry})
        else:
            respond(identifier, error={"code": -32601, "message": "Method unavailable."})


def _windows_pipe(descriptor):
    import ctypes
    from ctypes import wintypes
    import msvcrt
    import os

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel.GetStdHandle.restype = wintypes.HANDLE
    handle = kernel.GetStdHandle(descriptor)
    if not handle or handle == ctypes.c_void_p(-1).value:
        raise OSError("The approved MCP transport has no redirected stream.")
    return io.open(msvcrt.open_osfhandle(handle, os.O_BINARY), "r" if descriptor == -10 else "w",
                   encoding="utf-8", newline="\n")


def main(snapshot_name, digest):
    path = Path(snapshot_name)
    if path.stat().st_size > MAX_LINE:
        raise ValueError("The approved tool attachment is too large.")
    snapshot = json.loads(path.read_bytes())
    if digest != state_digest(snapshot):
        raise ValueError("The approved tool attachment fingerprint differs.")
    with ExitStack() as stack:
        source = sys.stdin or stack.enter_context(_windows_pipe(-10))
        target = sys.stdout or stack.enter_context(_windows_pipe(-11))
        journal = stack.enter_context(path.with_suffix(".calls").open("a", encoding="utf-8"))
        serve(source, target, snapshot, journal)

"""Official, opt-in CLI adapters for bounded offline research prompts."""

from dataclasses import asdict, dataclass, replace
import ctypes
from ctypes import wintypes
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from .ai_assistant import load_key
from .provider_resources import DEFAULT_MEMORY_MIB, MemorySample, require_available, validate_memory
from .storage import ROOT
from .windows_job import WorkerMemory


PROVIDERS = {"codex": "OpenAI Codex", "claude": "Claude Code"}
MAX_OUTPUT_BYTES = 524_288
MAX_CODEX_RECORDS = 1024
MAX_CODEX_DIAGNOSTICS = 16
FINAL_OUTPUT = "final-response.json"
ITEM_ID = re.compile(r"item_[0-9]{1,8}")
MESSAGE_PHASES = ("commentary", "final_answer")
CODEX_APPROVAL_WARNING = frozenset({
    'WARNING: This thread is configured to ask a human for approval. `codex exec` runs non-interactively and immediately rejects approval requests it receives.',
    '- To review requests yourself, run this turn from the TUI.',
    '- To change the thread\'s saved reviewer, pass `--config \'approvals_reviewer="auto_review"\'` to `codex exec resume`.',
    '- To disable approval prompts for this and future turns, pass `--config \'approval_policy="never"\'` to `codex exec resume`.',
})
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,119}")
CODEX_MODEL_WARNING = re.compile(
    r"Model metadata for `" + MODEL.pattern + r"` not found\. Defaulting to fallback metadata; "
    r"this can degrade performance and cause issues\."
)
VERSION = re.compile(r"\b\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.]+)?\b")
REPLY_FIELDS = ("mathematical_specification", "assumptions", "methodology", "finding",
                "expression", "numerical_precision", "limitations", "unresolved_questions")
REPLY_SCHEMA = {"type": "object", "additionalProperties": False, "required": list(REPLY_FIELDS),
                "properties": {key: {"type": "string"} for key in REPLY_FIELDS}}


class ProviderError(ValueError):
    def __init__(self, status, message, *, evidence=None):
        super().__init__(message)
        self.status = status
        self.evidence = evidence


class CliOutput(str):
    def __new__(cls, stdout, stderr):
        output = super().__new__(cls, stdout)
        output.stderr = stderr
        return output


@dataclass(frozen=True)
class Status:
    provider: str
    executable: str | None
    version: str | None
    authentication: str
    profile_directory: str | None = None
    diagnostic: str | None = None


@dataclass(frozen=True)
class Response:
    report: dict
    usage: dict
    elapsed_seconds: float
    execution: str = 'local fixture'
    tool_calls: tuple = ()
    cli_evidence: dict | None = None
    memory: dict | None = None


def claude_credential_target(profile_root):
    location = str(profile_root.resolve()).casefold().encode("utf-8")
    return "N_CRASH:V4.1:ClaudeCode:" + sha256(location).hexdigest()


def find_executable(provider):
    if provider not in PROVIDERS:
        raise ValueError("Select a registered research provider.")
    name = provider + ".exe"
    found = shutil.which(name)
    candidates = [ROOT / "runtime" / "providers" / name]
    if found:
        candidates.append(Path(found))
    candidates.append(Path.home() / ".local" / "bin" / name)
    return next((str(path.resolve()) for path in candidates if path.is_file()), None)


def codex_login_command(profile_root, executable=None):
    """Show the official interactive login command without starting it."""
    def quote(value):
        return "'" + str(value).replace("'", "''") + "'"

    profile = quote((profile_root / "codex").resolve())
    command = f"& {quote(executable)}" if executable else "codex"
    return f"$env:CODEX_HOME = {profile}; {command} login"


def _resume(pid):
    """Start the primary thread after Windows has assigned the process to its job."""
    import psutil

    try:
        threads = psutil.Process(pid).threads()
    except psutil.Error as exc:
        raise OSError("The suspended provider process could not be inspected.") from exc
    if len(threads) != 1:
        raise OSError("The suspended process did not expose a single primary thread.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenThread.restype = wintypes.HANDLE
    kernel.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel.ResumeThread.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenThread(0x0002, False, threads[0].id)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.ResumeThread(handle) != 1:
            raise OSError("Windows could not resume the research process safely.")
    finally:
        kernel.CloseHandle(handle)


def run_cli(argv, workspace, env, payload, timeout, cancel, *, memory_mib=DEFAULT_MEMORY_MIB, on_memory=None):
    if os.name != "nt":
        raise ProviderError("failed", "The research CLI process limit requires Windows.")
    if cancel.is_set():
        raise ProviderError("cancelled", "Research was cancelled.")
    if timeout <= 0:
        raise ProviderError("timed_out", "The research execution deadline elapsed.")
    try:
        available = require_available(memory_mib)
    except ValueError as error:
        raise ProviderError("failed", str(error)) from None
    start = monotonic()
    job = WorkerMemory()
    final = workspace / FINAL_OUTPUT if "--output-last-message" in argv else None

    def sample():
        if on_memory is not None:
            on_memory(MemorySample(memory_mib, available, job.committed_memory(), job.peak_commit()))

    with ((workspace / "prompt.txt").open("wb+") as prompt,
          (workspace / "stdout").open("wb+") as output, (workspace / "stderr").open("wb+") as diagnostics):
        prompt.write(payload.encode("utf-8"))
        prompt.seek(0)
        process = None
        try:
            process = subprocess.Popen(argv, cwd=workspace, env=env, stdin=prompt, stdout=output,
                                       stderr=diagnostics, creationflags=subprocess.CREATE_NO_WINDOW | 0x00000004)
            job.configure(memory_mib, child_pid=process.pid)
            _resume(process.pid)
            next_sample = start
            while process.poll() is None:
                now = monotonic()
                if now >= next_sample:
                    sample()
                    next_sample = now + .25
                if cancel.is_set():
                    raise ProviderError("cancelled", "Research was cancelled.")
                if monotonic() - start >= timeout:
                    raise ProviderError("timed_out", "The research execution deadline elapsed.")
                file_size = final.stat().st_size if final and final.exists() else 0
                if file_size + sum(os.fstat(channel.fileno()).st_size for channel in (output, diagnostics)) > MAX_OUTPUT_BYTES:
                    raise ProviderError("failed", "The provider exceeded the local output limit.",
                                        evidence={"category": "output_limit"})
                cancel.wait(.05)
            if cancel.is_set():
                raise ProviderError("cancelled", "Research was cancelled.")
            if monotonic() - start >= timeout:
                raise ProviderError("timed_out", "The research execution deadline elapsed.")
            job.drain_children()
            output.seek(0)
            diagnostics.seek(0)
            data = output.read(MAX_OUTPUT_BYTES + 1)
            notes = diagnostics.read(max(0, MAX_OUTPUT_BYTES + 1 - len(data)))
            if len(data) + len(notes) > MAX_OUTPUT_BYTES:
                raise ProviderError("failed", "The provider exceeded the local output limit.",
                                    evidence={"category": "output_limit", "exit_code": process.returncode})
            return (process.returncode, CliOutput(data.decode("utf-8-sig", "surrogateescape"),
                                                  notes.decode("utf-8", "replace")), monotonic() - start)
        except OSError as exc:
            raise ProviderError("failed", "The research provider could not start under the Windows process limit.") from exc
        finally:
            if job.handle:
                job.drain_children()
                sample()
            job.close()
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)


def usage_counts(usage):
    return {name: usage[name] for name in ("input_tokens", "output_tokens", "cached_input_tokens",
                                           "cache_read_input_tokens", "cache_creation_input_tokens")
            if name in usage and type(usage[name]) is int and usage[name] >= 0}


class DuplicateJSONKey(ValueError):
    pass


def _unique_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise DuplicateJSONKey("Duplicate JSON key")
    return value


def _reject_constant(_value):
    raise ValueError("Non-finite JSON value")


def _strict_json(text):
    return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def _report_details(text, diagnostic, fail):
    from .ai_research import MAX_TEXT, validate_report

    if not isinstance(text, str):
        fail("response_schema", "The Codex final response has no text.", stage="selection", issue="missing_text")
    try:
        diagnostic["response_sha256"] = sha256(text.encode("utf-8")).hexdigest()
        value = _strict_json(text)
    except json.JSONDecodeError as exc:
        fail("response_schema", "Codex returned invalid or truncated final JSON.", stage="json",
             issue="invalid_json", line=exc.lineno, column=exc.colno)
    except (ValueError, RecursionError) as exc:
        issue = "duplicate_json_key" if isinstance(exc, DuplicateJSONKey) else "invalid_json_value"
        fail("response_schema", "Codex returned an invalid final JSON value.", stage="json", issue=issue)
    if not isinstance(value, dict):
        fail("response_schema", "The Codex final response must be a JSON object.", stage="schema", issue="object_required")
    missing = [name for name in REPLY_FIELDS if name not in value]
    invalid = {name: "string_required" if not isinstance(value[name], str) else "size_limit"
               for name in REPLY_FIELDS if name in value
               and (not isinstance(value[name], str) or len(value[name]) > MAX_TEXT)}
    for name in REPLY_FIELDS:
        if name in value and isinstance(value[name], str):
            if name in ("mathematical_specification", "finding", "limitations") and not value[name].strip():
                invalid[name] = "required_text"
            if re.search(r"[\ud800-\udfff]", value[name]):
                invalid[name] = "invalid_unicode"
    extra = len(value.keys() - set(REPLY_FIELDS))
    if missing or invalid or extra:
        fail("response_schema", "The Codex final response fields do not match the approved schema.", stage="schema",
             issue="report_fields", missing_fields=missing, invalid_fields=invalid, unexpected_field_count=extra)
    return validate_report(value)


def _report_candidate(text):
    if not isinstance(text, str) or not text.lstrip().startswith("{"):
        return False
    try:
        value = _strict_json(text)
    except (ValueError, RecursionError):
        return True
    return isinstance(value, dict) and bool(value.keys() & set(REPLY_FIELDS))


def _codex_response(stdout, duration, approved_tools, calls, require_tool_call, final_output, require_final_file):
    from .research_mcp import LIMIT, NAME

    stderr = getattr(stdout, "stderr", "")
    diagnostic = {"provider": "codex", "exit_code": 0, "stdout_diagnostics": 0,
                  "startup_warnings": 0, "stderr_bytes": len(stderr.encode("utf-8", "replace")), "records": 0,
                  "turn_completed": False, "corroborated_calls": [], "events": []}

    def fail(category, message, **detail):
        raise ProviderError("failed", message, evidence={**diagnostic, "category": category, **detail})

    try:
        output_size = len(stdout.encode("utf-8")) + diagnostic["stderr_bytes"] + len(final_output or b"")
    except UnicodeError:
        fail("stream_encoding", "The Codex event stream contains invalid UTF-8.")
    if output_size > MAX_OUTPUT_BYTES:
        fail("output_limit", "The provider exceeded the local output limit.")
    from .model_provenance import state_digest

    messages, pending, unmatched_receipts = [], {}, list(calls)
    finished_ids = set()
    thread_started = turn_started = False
    usage = {}
    for line in stdout.removeprefix("\ufeff").split("\n"):
        line = line.strip(" \t\r")
        if not line:
            continue
        if line in CODEX_APPROVAL_WARNING:
            diagnostic["stdout_diagnostics"] += 1
            if diagnostic["stdout_diagnostics"] > MAX_CODEX_DIAGNOSTICS:
                fail("console_limit", "Codex emitted too many startup diagnostic lines.")
            continue
        if not line.startswith("{"):
            fail("unrecognized_console", "Codex returned unrecognized text in the JSON event stream.")
        diagnostic["records"] += 1
        if diagnostic["records"] > MAX_CODEX_RECORDS:
            fail("record_limit", "Codex exceeded the local JSON event count limit.")
        try:
            event = _strict_json(line)
        except (ValueError, RecursionError):
            fail("malformed_event", "A Codex JSON event was malformed or cut off.", event_index=diagnostic["records"])
        kind = event.get("type")
        item = event.get("item")
        metadata = {"index": diagnostic["records"],
                    "event": kind if kind in ("thread.started", "turn.started", "turn.completed", "turn.failed",
                                               "item.started", "item.updated", "item.completed", "error") else "unknown"}
        if isinstance(item, dict):
            item_kind, identity, phase, status = (item.get(key) for key in ("type", "id", "phase", "status"))
            metadata["message_type"] = item_kind if item_kind in ("agent_message", "reasoning", "mcp_tool_call", "error") else "other"
            if isinstance(identity, str):
                metadata["id"] = (identity if ITEM_ID.fullmatch(identity) else
                                  sha256(identity.encode("utf-8", "surrogatepass")).hexdigest())
            if phase in MESSAGE_PHASES:
                metadata["phase"] = phase
            if status in ("in_progress", "completed", "failed"):
                metadata["status"] = status
        if len(diagnostic["events"]) == 32:
            diagnostic["events"].pop(0)
        diagnostic["events"].append(metadata)
        if kind in ("error", "turn.failed"):
            fail("provider_error", "The Codex event stream reported a failed turn.")
        if diagnostic["turn_completed"]:
            fail("event_order", "Codex returned an event after terminal turn completion.")
        if kind == "thread.started" and diagnostic["records"] == 1 and isinstance(event.get("thread_id"), str):
            thread_started = True
            continue
        if kind == "turn.started" and thread_started and not turn_started:
            turn_started = True
            continue
        if (thread_started and not turn_started and kind == "item.completed" and isinstance(item, dict)
                and item.get("type") == "error" and isinstance(item.get("message"), str)
                and CODEX_MODEL_WARNING.fullmatch(item["message"])):
            diagnostic["startup_warnings"] += 1
            if diagnostic["startup_warnings"] > MAX_CODEX_DIAGNOSTICS:
                fail("console_limit", "Codex emitted too many startup diagnostic items.")
            continue
        if isinstance(item, dict) and item.get("type") == "error":
            fail("provider_error", "The Codex event stream reported a provider error.")
        if not turn_started:
            fail("event_order", "The Codex stream did not start a thread and turn in sequence.")
        if kind == "turn.completed":
            if pending or not isinstance(event.get("usage"), dict):
                fail("event_order", "The Codex turn completed without closing its tools or recording usage metadata.")
            usage = usage_counts(event["usage"])
            diagnostic["turn_completed"] = True
            diagnostic["usage"] = usage
            continue
        if kind not in ("item.started", "item.updated", "item.completed"):
            fail("unsupported_event", "Codex returned an unsupported event type.")
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            fail("malformed_event", "A Codex item is missing its identity.")
        identifier = item["id"]
        if identifier in finished_ids:
            fail("event_order", "Codex returned a duplicate or late event for a completed item.")
        item_type = item.get("type")
        if item_type == "mcp_tool_call":
            name = item.get("tool")
            entry = approved_tools.get(name) if isinstance(name, str) else None
            if not entry or item.get("server") != NAME:
                fail("unauthorized_tool", "Codex used a tool outside the approved research permissions.")
            expected = {"input_sha256": entry["sha256"], "arguments": entry["payload"]["request"]["arguments"]}
            arguments = item.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = _strict_json(arguments)
                except (ValueError, RecursionError):
                    fail("tool_arguments", "Codex returned malformed typed tool arguments.")
            if arguments != expected or pending.get(identifier, name) != name:
                fail("tool_arguments", "Codex tool arguments differ from the approved typed inputs.")
            if kind == "item.started" and item.get("status") == "in_progress" and identifier not in pending:
                pending[identifier] = name
            elif kind == "item.updated" and item.get("status") == "in_progress" and identifier in pending:
                continue
            elif kind == "item.completed" and item.get("status") == "completed" and not item.get("error"):
                pending.pop(identifier, None)
                result = item.get("result")
                receipt = {"name": name, "input_sha256": entry["sha256"], "result_sha256": entry["sha256"]}
                content = result.get("structured_content") if isinstance(result, dict) else None
                if (not isinstance(content, dict) or content != entry
                        or state_digest(content["payload"]) != receipt["result_sha256"]
                        or len(diagnostic["corroborated_calls"]) >= LIMIT or receipt not in unmatched_receipts):
                    fail("tool_result", "The Codex tool result and approved broker receipt do not match.")
                unmatched_receipts.remove(receipt)
                diagnostic["corroborated_calls"].append({**receipt, "arguments": expected["arguments"]})
                diagnostic["last_corroborated_tool_event"] = metadata["index"]
                metadata["corroborated"] = True
            else:
                fail("tool_event", "Codex did not complete an approved tool call successfully.")
        elif item_type == "agent_message":
            if kind == "item.completed":
                messages.append((metadata, item.get("text")))
        elif item_type != "reasoning":
            fail("unsupported_item", "Codex returned an item outside the approved research workflow.")
        if kind == "item.completed":
            finished_ids.add(identifier)
    if not diagnostic["turn_completed"]:
        fail("missing_completion", "The Codex stream ended before terminal turn completion.")
    if unmatched_receipts:
        fail("tool_journal", "A broker receipt has no matching Codex tool event.")
    if require_tool_call and not calls:
        fail("missing_tool", "The provider returned a report without calling an approved MCP tool.")
    if not messages:
        fail("response_schema", "Codex did not emit a final assistant message.", stage="selection", issue="missing_message")
    selected, text = messages[-1]
    diagnostic["selected_response"] = selected
    if selected["index"] < diagnostic.get("last_corroborated_tool_event", 0):
        fail("response_schema", "The Codex final response preceded a corroborated tool result.",
             stage="selection", issue="report_before_tool_result")
    if selected.get("phase") == "commentary":
        fail("response_schema", "Codex ended on a commentary message.", stage="selection", issue="commentary_at_end")
    conflicts = [item["index"] for item, body in messages[:-1]
                 if item.get("phase") == "final_answer" or _report_candidate(body)]
    if conflicts:
        fail("response_schema", "Codex emitted conflicting final report candidates.", stage="selection",
             issue="ambiguous_final", conflicting_events=conflicts[:16])
    if require_final_file:
        if final_output is None:
            fail("response_schema", "Codex did not write its final-message file.", stage="output_file", issue="missing_file")
        try:
            from_file = final_output.decode("utf-8-sig").strip()
        except UnicodeError:
            fail("response_schema", "The Codex final-message file contains invalid UTF-8.",
                 stage="output_file", issue="invalid_encoding")
        if not isinstance(text, str) or from_file != text.strip():
            fail("response_schema", "The Codex final-message file differs from the terminal assistant event.",
                 stage="output_file", issue="channel_mismatch",
                 file_sha256=sha256(final_output).hexdigest())
        diagnostic["final_file_sha256"] = sha256(final_output).hexdigest()
        diagnostic["final_channel"] = "codex_last_message_file_and_event"
        text = from_file
    report = _report_details(text, diagnostic, fail)
    diagnostic["stage"] = "validated"
    return Response(report, usage, duration, tool_calls=calls, cli_evidence=diagnostic)


def decode_response(provider, stdout, duration, *, approved_tools=None, calls=(), require_tool_call=False,
                    final_output=None, require_final_file=False):
    if provider == "codex":
        return _codex_response(stdout, duration, approved_tools or {}, calls, require_tool_call,
                               final_output, require_final_file)
    try:
        event = json.loads(stdout)
        if event.get("type") != "result" or event.get("subtype") != "success" or event.get("is_error"):
            raise ValueError
        report = event["structured_output"]
        usage = usage_counts(event.get("usage", {}))
        cost = event.get("total_cost_usd")
        if type(cost) in (float, int) and 0 <= cost < 1_000_000:
            usage["provider_estimated_cost_usd"] = cost
    except (TypeError, AttributeError, ValueError, KeyError, IndexError) as exc:
        raise ProviderError("failed", "The provider returned an invalid structured research result.") from exc
    return Response(report, usage, duration)


class CliProvider:
    def __init__(self, name, profile_root, *, model="", executable=None, runner=run_cli,
                 memory_mib=DEFAULT_MEMORY_MIB, on_memory=None):
        if name not in PROVIDERS or (model and not MODEL.fullmatch(model)):
            raise ValueError("Choose a supported provider and a valid model identifier.")
        self.name, self.model = name, model
        self.profile_root = profile_root
        self.runner = runner
        self.selected_executable = executable
        validate_memory(memory_mib)
        self.memory_mib = memory_mib
        self.on_memory = on_memory

    def _invoke(self, argv, workspace, env, prompt, timeout, cancel, *, on_memory=None):
        if self.runner is run_cli:
            return self.runner(argv, workspace, env, prompt, timeout, cancel, memory_mib=self.memory_mib,
                               on_memory=on_memory)
        return self.runner(argv, workspace, env, prompt, timeout, cancel)

    def executable(self):
        if self.selected_executable is None:
            return find_executable(self.name)
        path = Path(self.selected_executable)
        if not path.is_absolute() or path.name.casefold() != self.name + ".exe" or not path.is_file():
            return None
        return str(path.resolve())

    @property
    def profile_directory(self):
        return (self.profile_root / self.name).resolve()

    def _environment(self):
        keys = ("SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "COMSPEC", "USERPROFILE", "APPDATA",
                "LOCALAPPDATA", "TEMP", "TMP", "PROGRAMFILES", "PROGRAMDATA")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        profile = self.profile_directory
        profile.mkdir(parents=True, exist_ok=True)
        if self.name == "codex":
            env["CODEX_HOME"] = str(profile.resolve())
        else:
            env["CLAUDE_CONFIG_DIR"] = str(profile.resolve())
        return env

    def _command(self, executable, workspace, broker=None):
        schema = workspace / "schema.json"
        schema.write_text(json.dumps(REPLY_SCHEMA), encoding="utf-8")
        if self.name == "codex":
            features = ("shell_tool", "unified_exec", "view_image", "hooks", "apps", "plugins",
                        "multi_agent", "multi_agent_v2", "skill_mcp_dependency_install", "tool_search")
            mcp = "mcp_servers={}"
            if broker:
                command, args = json.dumps(broker["command"]), json.dumps(broker["args"])
                mcp = f"mcp_servers={{ncrash_research={{command={command},args={args},startup_timeout_sec=25,tool_timeout_sec=5}}}}"
            argv = [executable, "--no-daemon", "--ask-for-approval", "never",
                    "-c", 'web_search="disabled"', "-c", mcp,
                    *[arg for feature in features for arg in ("--disable", feature)],
                    "exec", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                    "--json", "--output-schema", str(schema), "--output-last-message", str(workspace / FINAL_OUTPUT)]
        else:
            mcp = ({"ncrash_research": {key: broker[key] for key in ("command", "args")}} if broker else {})
            tools = (["--allowedTools", ",".join(f"mcp__ncrash_research__{name}" for name in broker["names"])]
                     if broker else ["--disallowedTools", "mcp__*"])
            argv = [executable, "-p", "--bare", "--setting-sources", "", "--tools", "",
                    "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": mcp}), *tools,
                    "--permission-mode", "dontAsk", "--disable-slash-commands", "--no-session-persistence",
                    "--max-turns", "4" if broker else "1", "--output-format", "json", "--json-schema", json.dumps(REPLY_SCHEMA)]
        if self.model:
            argv.extend(("--model", self.model))
        if self.name == "codex":
            argv.append("-")
        return argv

    def probe(self, cancel):
        exe = self.executable()
        profile = str(self.profile_directory)
        if exe is None:
            detail = ("Select an installed " + self.name + ".exe at an absolute path."
                      if self.selected_executable else "Install the provider CLI or add it to PATH.")
            return Status(self.name, None, None, "unavailable", profile, detail)
        version = None
        try:
            env = self._environment()
            with TemporaryDirectory(prefix="ncrash-provider-") as scratch:
                workspace = Path(scratch)
                code, output, _ = self._invoke([exe, "--version"], workspace, env, "", 6, cancel)
                match = VERSION.search(output + "\n" + getattr(output, "stderr", "")) if not code else None
            if not match:
                return Status(self.name, exe, None, "unverified", profile,
                              "The selected executable did not return a recognizable version.")
            version = match.group()
            if self.name == "claude":
                configured = bool(load_key(claude_credential_target(self.profile_root)))
                auth = "API key stored · connection unverified" if configured else "Claude Console API key required"
                return Status(self.name, exe, version, auth, profile)
            with TemporaryDirectory(prefix="ncrash-provider-") as scratch:
                code, output, _ = self._invoke([exe, "login", "status"], Path(scratch), env, "", 6, cancel)
            lower = (output + "\n" + getattr(output, "stderr", "")).casefold()
            if code == 0 and "logged in using" in lower:
                return Status(self.name, exe, version, "authenticated", profile)
            if "not logged in" in lower:
                return Status(self.name, exe, version, "sign-in required", profile)
            return Status(self.name, exe, version, "unverified", profile,
                          "The Codex CLI returned an unrecognized login status.")
        except ProviderError as exc:
            if exc.status == "cancelled":
                raise
            return Status(self.name, exe, version, "unverified", profile, str(exc))
        except ValueError:
            return Status(self.name, exe, version, "credential storage unavailable", profile)
        except OSError:
            return Status(self.name, exe, version, "unverified", profile,
                          "The isolated CLI profile or temporary directory could not be opened.")

    def submit(self, prompt, timeout, cancel):
        exe = self.executable()
        if exe is None:
            raise ProviderError("failed", "The selected CLI executable is unavailable. Run provider diagnostics.")
        env = self._environment()
        key = None
        if self.name == "claude":
            key = load_key(claude_credential_target(self.profile_root))
            if not key:
                raise ProviderError("failed", "Save a Claude Console API key for this profile before running Claude research.")
            # Bare mode has no access to subscription OAuth. Scope the saved key to this child.
            env["ANTHROPIC_API_KEY"] = key
        with TemporaryDirectory(prefix="ncrash-research-") as scratch:
            workspace = Path(scratch)
            snapshot = workspace / "approved-tools.json"
            broker = None
            calls = ()
            tools = {}
            try:
                evidence = json.loads(prompt).get("evidence", {})
            except (ValueError, AttributeError):
                evidence = {}
            if evidence.get("interactive_tools"):
                from .model_provenance import state_digest
                from .research_mcp import LIMIT, catalog, permissions, usage_valid

                results = evidence["tool_results"]
                tools = catalog(results)
                if evidence["interactive_tools"] != {"maximum_successful_calls": LIMIT, "tools": permissions(results)}:
                    raise ValueError("The interactive tool permissions differ from the approved snapshot.")
                snapshot.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
                entrypoint = [] if getattr(sys, "frozen", False) else [
                    str(Path(__file__).resolve().parents[1] / "main.py")]
                broker = {"command": str(Path(sys.executable).resolve()),
                          "args": [*entrypoint, "--research-mcp", str(snapshot), state_digest(results)],
                          "names": list(tools)}
            argv = self._command(exe, workspace, broker)
            final = workspace / FINAL_OUTPUT
            if self.name == "codex" and (final.exists() or final.is_symlink()):
                raise ProviderError("failed", "The Codex output destination was already present before launch.",
                                    evidence={"category": "response_schema", "stage": "output_file", "issue": "stale_file"})
            latest = None

            def record(sample):
                nonlocal latest
                latest = sample
                if self.on_memory is not None:
                    self.on_memory(sample)

            try:
                code, stdout, duration = self._invoke(argv, workspace, env, prompt, timeout, cancel, on_memory=record)
            except ProviderError as failure:
                if latest is not None:
                    failure.evidence = {**(failure.evidence or {"category": failure.status}), "memory": asdict(latest)}
                raise
            memory = asdict(latest) if latest is not None else None
            stderr = getattr(stdout, "stderr", "")
            diagnostics = {"provider": self.name, "exit_code": code, "stderr_bytes": len(stderr.encode("utf-8")),
                           "memory": memory}
            if code:
                failure = self._connection_error(stdout + "\n" + stderr, code)
                failure.evidence = {**diagnostics, "category": "process_exit"}
                raise failure
            if broker and (journal := snapshot.with_suffix(".calls")).exists():
                try:
                    if journal.stat().st_size > 16_384:
                        raise ValueError("Journal size limit")
                    records = [_strict_json(line) for line in journal.read_text(encoding="utf-8").splitlines()]
                    if not usage_valid(records, evidence):
                        raise ValueError("Journal receipt mismatch")
                except (OSError, ValueError, RecursionError) as exc:
                    raise ProviderError("failed", "The research tool journal differs from the approved snapshot.",
                                        evidence={**diagnostics, "category": "tool_journal"}) from exc
                calls = tuple(records)
            final_output = None
            if self.name == "codex" and (final.exists() or final.is_symlink()):
                try:
                    if (not final.is_file() or final.is_symlink()
                            or getattr(final.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        raise OSError("Unexpected final output destination")
                    with final.open("rb") as stream:
                        final_output = stream.read(MAX_OUTPUT_BYTES + 1)
                except OSError as exc:
                    raise ProviderError("failed", "The Codex final-message file could not be safely read.",
                                        evidence={**diagnostics, "category": "response_schema",
                                                  "stage": "output_file", "issue": "unreadable_file"}) from exc
        try:
            result = decode_response(self.name, stdout, duration, approved_tools=tools, calls=calls,
                                     require_tool_call=bool(evidence.get("tool_use_instruction")),
                                     final_output=final_output, require_final_file=self.name == "codex")
        except ProviderError as error:
            failure = self._known_connection_error(stderr)
            if error.evidence is None or error.evidence["category"] == "provider_error":
                failure = failure or self._known_connection_error(stdout)
            if failure:
                failure.evidence = error.evidence or {**diagnostics, "category": "provider_error"}
                raise failure from None
            error.evidence = {**(error.evidence or {"category": "response_schema"}), "memory": memory}
            raise
        if key and isinstance(result.report, dict):
            result = replace(result, report={field: text.replace(key, "[credential withheld]")
                                             if isinstance(text, str) else text
                                             for field, text in result.report.items()})
        if self.runner is run_cli:
            result = replace(result, execution="provider CLI")
        return replace(result, tool_calls=calls, memory=memory)

    def _connection_error(self, output, code):
        return self._known_connection_error(output, code) or ProviderError(
            "failed", f"The research CLI exited with status 0x{code & 0xffffffff:08X}. "
                      "Run Provider diagnostics and check that the installed CLI supports this workspace.")

    def _known_connection_error(self, output, code=0):
        lower = output.casefold()
        if any(text in lower for text in ("memory allocation of", "unable to allocate", "memoryerror", "out of memory")):
            return ProviderError("failed", f"The provider job could not allocate memory under its {self.memory_mib} MiB "
                                           "limit. Free system memory or choose a higher provider memory preset.")
        if code & 0xffffffff == 0xC00000FD or "overflowed its stack" in lower:
            return ProviderError("failed", "The provider CLI reported a stack overflow. Check the provider version "
                                           "and memory diagnostics before retrying.")
        if re.search(r"mcp[^\n]{0,180}(startup failed|failed to start|failed to connect|handshake failed|startup timeout)", lower):
            return ProviderError("failed", "The approved MCP broker failed to start. Verify the Windows package "
                                           "and check its provider memory limit.")
        if any(text in lower for text in ("rate limit", "quota", "429", "usage limit", "insufficient credits",
                                         "credit balance", "402 payment")):
            return ProviderError("failed", "The provider reported a rate, credit, or usage limit.")
        if any(text in lower for text in ("not logged", "not authenticated", "authentication", "unauthorized",
                                         "invalid api key", "invalid x-api-key", "401")):
            action = ("Check the Claude Console API key in Windows Credential Manager." if self.name == "claude"
                      else "Sign in to the isolated Codex profile and retry.")
            return ProviderError("failed", action)
        if any(text in lower for text in ("certificate", "econnrefused", "enotfound", "econnreset", "network error")):
            return ProviderError("failed", "The provider connection failed. Check network and certificate settings.")
        if re.search(r"(?:unexpected status|http(?: status)?|status code)\s*[:=]?\s*5\d\d\b", lower):
            return ProviderError("failed", "The provider service returned an error. Check its service status before retrying.")
        return None

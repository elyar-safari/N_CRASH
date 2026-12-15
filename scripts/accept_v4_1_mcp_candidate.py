"""Prepare or execute the single bounded Codex acceptance session for a verified candidate."""

import argparse
from contextlib import closing
from dataclasses import asdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys
from threading import Event
from time import monotonic
from unittest.mock import patch

from scripts.audit_v4_1_operational_local import json_file, write_receipt
from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest


def prepared_candidate(run):
    package = json_file(run / "package-verification.json")
    exe = Path(package["executable"]).resolve()
    assert digest(exe) == package["executable_sha256"]
    bytecode = json_file(run / "package-bytecode.json")
    assert bytecode["executable_sha256"] == package["executable_sha256"]
    assert all(bytecode["modules"][key]["status"] == "match" for key in
               ("n_crash.ai_research", "n_crash.research_mcp", "n_crash.provider_resources"))
    assert (run / "mcp-memory-passed-exit.txt").read_text().strip() == "0"
    assert (run / "verified-desktop-exit.txt").read_text().strip() == "0"
    local = json_file(run / "mcp-memory-passed/local-mcp-results.json")
    assert local["external_provider_attempts"] == 0
    assert set(local["corrected"]) >= {"1024", "1536"}
    assert local["windows_resource_controls"]["over_budget_allocation_refused"]
    return package, exe


def independent_fixture(evidence):
    points = evidence["fixture"]["observations"]
    (x0, y0), (x1, y1) = points[:2]
    slope = Fraction(y1 - y0, x1 - x0)
    intercept = y0 - slope * x0
    residuals = [str(Fraction(y) - (slope * x + intercept)) for x, y in points]
    assert slope == 2 and intercept == 3 and residuals == ["0"] * 4
    return {"slope": str(slope), "intercept": str(intercept), "exact_residuals": residuals}


def independent_expression(evidence, expression):
    from n_crash.formula_builder import _real_domain, _symbolic, parse
    import sympy as sp

    reference = independent_fixture(evidence)
    try:
        x = sp.Symbol("x", real=True)
        tree = parse(expression, ("x",), ordinary=True, exact_constants=True)
        symbolic = _symbolic(tree, {"x": x})
        domain = _real_domain(tree, {"x": x}, x)
        rows = []
        for point, observed in evidence["fixture"]["observations"]:
            predicted = sp.simplify(symbolic.subs(x, point))
            rows.append({"x": point, "observed": observed, "predicted": str(predicted),
                         "exact_residual": str(sp.simplify(predicted - observed))})
        polynomials_agree = sp.cancel(symbolic - (2*x + 3)) == 0
    except (ArithmeticError, ValueError, TypeError, KeyError, NotImplementedError):
        return {**reference, "status": "no exact returned-expression proof"}
    passed = polynomials_agree and domain == sp.S.Reals and all(row["exact_residual"] == "0" for row in rows)
    return {**reference, "returned_expression": expression, "ordinary_real_domain": str(domain),
            "observations": rows, "exact_expression_agreement": bool(polynomials_agree),
            "status": "verified" if passed else "rejected"}


def cli_events(output, expected, validate_report, usage_counts, *, tool_name="mathematical_specification"):
    """Keep bounded, allowlisted evidence without saving console or credential output."""
    events = {"turn_started": False, "turn_completed": False, "turn_failed": False, "non_json_lines": 0,
              "provider_usage": {}, "observed_mcp_events": [], "structured_cli_response": None,
              "structured_cli_response_invalid": False, "tool_argument_rejection_observed": False}
    for line in output.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            events["non_json_lines"] += 1
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind in ("turn.started", "turn.completed", "turn.failed"):
            events[kind.replace(".", "_")] = True
        if kind == "turn.completed" and isinstance(event.get("usage"), dict):
            events["provider_usage"] = usage_counts(event["usage"])
        item = event.get("item")
        if kind != "item.completed" or not isinstance(item, dict):
            continue
        if item.get("type") == "agent_message":
            try:
                events["structured_cli_response"] = validate_report(json.loads(item.get("text", "")))
                events["structured_cli_response_invalid"] = False
            except (ValueError, TypeError):
                events["structured_cli_response"] = None
                events["structured_cli_response_invalid"] = True
        if item.get("type") != "mcp_tool_call" or item.get("server") != "ncrash_research":
            continue
        arguments = item.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = {}
        matches = arguments == expected
        events["observed_mcp_events"].append({
            "approved_tool": item.get("tool") == tool_name,
            "typed_arguments_printed": arguments is not None,
            "typed_arguments_match": matches,
            "typed_arguments": arguments if matches else None,
        })
    events["tool_argument_rejection_observed"] = "tool request exceeds the approved permissions" in output.lower()
    return events


def safe_broker_journal(path, allowed_digest, *, tool_name="mathematical_specification"):
    if not path.exists():
        return [], False
    if path.stat().st_size > 16_384:
        return [], True
    expected = {"name": tool_name, "input_sha256": allowed_digest, "result_sha256": allowed_digest}
    try:
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    except ValueError:
        return [], True
    return [record for record in records if record == expected], any(record != expected for record in records)


def cli_failure_category(output, exit_code):
    lower = output.lower()
    if "overflowed its stack" in lower or (exit_code is not None and exit_code & 0xFFFFFFFF == 0xC00000FD):
        return "stack_overflow"
    if any(text in lower for text in ("memory allocation of", "unable to allocate", "memoryerror", "out of memory")):
        return "memory_allocation"
    if any(text in lower for text in ("insufficient credits", "credit balance", "usage limit", "subscription", "402 payment")):
        return "subscription_or_usage_limit"
    if "rate limit" in lower or re.search(r"(?:status|http)\D{0,12}429\b", lower):
        return "provider_rate_limit"
    if any(text in lower for text in ("not logged", "not authenticated", "unauthorized", "invalid api key")):
        return "authentication"
    if re.search(r"mcp[^\n]{0,180}(startup failed|failed to start|failed to connect|handshake failed|startup timeout)", lower):
        return "mcp_initialization"
    if "tool request exceeds the approved permissions" in lower:
        return "tool_argument_or_tool_budget"
    if any(text in lower for text in ("certificate", "econnrefused", "enotfound", "econnreset", "network error")):
        return "external_network"
    if re.search(r"(?:unexpected status|http(?: status)?|status code)\s*[:=]?\s*5\d\d\b", lower):
        return "provider_service"
    return None


def acceptance_failure(passed, archive, diagnostics, mathematics):
    if passed:
        return None
    if archive["state"] == "timed_out":
        return "timeout"
    if category := diagnostics.get("cli_failure_category"):
        return category
    if mathematics.get("status") == "rejected":
        return "independent_math_verification"
    if diagnostics.get("local_broker_journal_invalid"):
        return "tool_journal_mismatch"
    serialized = next((item["detail"][len("Provider evidence "):] for item in reversed(archive["events"])
                       if item["detail"].startswith("Provider evidence ")), "")
    if serialized:
        category = json.loads(serialized).get("category")
        if category == "response_schema":
            return "structured_response"
        if category in {"tool_arguments", "unauthorized_tool", "tool_event"}:
            return "tool_argument_or_tool_budget"
        if category in {"tool_result", "tool_journal"}:
            return "tool_journal_mismatch"
        if category:
            return category
    detail = archive["events"][-1]["detail"].lower()
    if "without calling an approved mcp tool" in detail:
        return "required_tool_call_not_observed"
    if "structured research result" in detail or diagnostics.get("structured_cli_response_invalid"):
        return "structured_response"
    if archive["state"] == "cancelled":
        return "cancelled"
    return "unclassified_cli_or_archive_failure"


def prepare(folder, package):
    from n_crash import ai_research
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB

    folder.mkdir()
    store = folder / "provider-acceptance.sqlite3"
    task = ai_research.Task(
        "Corrected broker operational acceptance", "codex", "linear", timeout_seconds=120, iterations=1,
        max_calls=1, tool_requests=({"tool": "mathematical_specification", "arguments": {"fixture": "linear"}},),
        interactive_tools=True, require_tool_call=True,
    )
    identifier = ai_research.create(store, task)
    archive = ai_research.read(store, identifier)
    receipt = {
        "approval": "awaiting explicit user approval",
        "id": identifier,
        "candidate": package,
        "provider_execution_limit_mib": DEFAULT_MEMORY_MIB,
        "approval_sha256": ai_research.approval_fingerprint(task, archive["evidence"]),
        "provider_order": task.schedule,
        "task": archive["task"],
        "outbound_evidence": archive["evidence"],
        "independent_verification": independent_fixture(archive["evidence"]),
    }
    assert archive["state"] == "awaiting_approval" and archive["revision"] == package["revision"]
    write_receipt(folder / "corrected-codex-preview.json", receipt)
    print(json.dumps({"status": "awaiting_approval", "approval_sha256": receipt["approval_sha256"]}))


def execute(folder, package, previous, approval):
    from n_crash import ai_research
    from n_crash.model_provenance import state_digest
    from n_crash.provider_resources import DEFAULT_MEMORY_MIB, ProviderMemoryMonitor
    from n_crash import research_providers
    from n_crash.research_providers import CliProvider

    preview = json_file(folder / "corrected-codex-preview.json")
    result_path = folder / "authenticated-codex-result.json"
    assert not result_path.exists()
    assert package == preview["candidate"] and approval == preview["approval_sha256"]
    identifier = preview["id"]
    database = folder / "provider-acceptance.sqlite3"
    original = ai_research.read(database, identifier)
    assert original["state"] == "awaiting_approval" and not original["reports"]
    assert original["task"] == preview["task"] and original["evidence"] == preview["outbound_evidence"]
    assert original["revision"] == package["revision"]
    task = ai_research.Task(**original["task"])
    assert task.schedule == ("codex",) and task.fixture == "linear"
    assert task.timeout_seconds == 120 and task.iterations == task.max_calls == 1 and task.require_tool_call
    assert not task.historical_experiment and not task.source_review_sha256
    assert ai_research.approval_fingerprint(task, original["evidence"]) == approval
    memory = ProviderMemoryMonitor()
    known = json_file(previous / "external-acceptance.json")["providers"]["codex"]
    profile = Path(known["profile"]).parent
    cancel = Event()
    probe = CliProvider("codex", profile, executable=known["executable"]).probe(cancel)
    if probe.authentication != "authenticated":
        raise ValueError("The existing isolated Codex profile needs authentication.")

    (tool,) = original["evidence"]["tool_results"]
    tool_digest = state_digest(tool["payload"])
    assert tool_digest == tool["sha256"]
    assert tool["payload"]["request"] == {"tool": "mathematical_specification", "arguments": {"fixture": "linear"}}
    approved_arguments = {"input_sha256": tool_digest, "arguments": {"fixture": "linear"}}
    prompt = (folder / "exact-outbound-prompt.json").read_bytes()
    schema = json_file(folder / "exact-provider-response-schema.json")
    assert schema == research_providers.REPLY_SCHEMA
    diagnostics = {}
    memory_samples = []
    original_runner = research_providers.run_cli
    subprocess_module = research_providers.subprocess
    clock_start = monotonic()

    def on_memory(sample):
        memory.record(sample)
        memory_samples.append({"elapsed_seconds": round(monotonic() - clock_start, 3), **asdict(sample)})

    class ProcessObserver:
        process = None

        def __getattr__(self, name):
            return getattr(subprocess_module, name)

        def Popen(self, *args, **kwargs):
            assert self.process is None
            self.process = subprocess_module.Popen(*args, **kwargs)
            return self.process

    def observed_run(argv, workspace, env, payload, timeout, cancel, **options):
        assert not diagnostics and payload.encode("utf-8") == prompt
        assert json_file(workspace / "schema.json") == schema
        assert options["memory_mib"] == preview["provider_execution_limit_mib"] == DEFAULT_MEMORY_MIB
        assert 0 < timeout <= 120 and Path(env["CODEX_HOME"]).resolve() == Path(known["profile"]).resolve()
        observer = ProcessObserver()
        code, output, duration = None, "", None
        try:
            with patch.object(research_providers, "subprocess", observer):
                code, output, duration = original_runner(argv, workspace, env, payload, timeout, cancel, **options)
        finally:
            stdout_file = workspace / "stdout"
            if not stdout_file.exists():
                stdout_file = workspace / "output"
            if not output and stdout_file.is_file():
                with stdout_file.open("rb") as handle:
                    output = handle.read(research_providers.MAX_OUTPUT_BYTES).decode("utf-8", "replace")
            stderr = getattr(output, "stderr", "")
            if not stderr and (workspace / "stderr").exists():
                with (workspace / "stderr").open("rb") as handle:
                    stderr = handle.read(research_providers.MAX_OUTPUT_BYTES).decode("utf-8", "replace")
            journal, journal_invalid = safe_broker_journal(workspace / "approved-tools.calls", tool_digest)
            diagnostics.update({
                "exact_prompt_sha256": sha256(prompt).hexdigest(),
                "cli_process_created": observer.process is not None,
                "cli_exit_code": observer.process.returncode if observer.process is not None else code,
                "runner_duration_seconds": duration, "local_broker_journal": journal,
                "stderr_bytes": len(stderr.encode("utf-8")),
                "local_broker_journal_invalid": journal_invalid,
                "cli_failure_category": cli_failure_category(
                    output + "\n" + stderr, observer.process.returncode if observer.process is not None else code),
                **cli_events(output, approved_arguments, ai_research.validate_report, research_providers.usage_counts),
            })
        return code, output, duration

    def configured_adapter(provider, profile_root, *, model):
        assert provider == "codex" and profile_root == profile
        return CliProvider(provider, profile, executable=known["executable"], model=model,
                           memory_mib=DEFAULT_MEMORY_MIB, on_memory=on_memory, runner=observed_run)

    with patch.object(research_providers, "run_cli", observed_run):
        ai_research.start(database, identifier, approval, cancel, profile, provider_factory=configured_adapter)
    reopened = ai_research.read(database, identifier)
    verification = ai_research.verify_archive(database, identifier)
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        attempts = connection.execute("SELECT sequence,provider FROM attempts WHERE session=?", (identifier,)).fetchall()
    assert attempts == [(1, "codex")]
    assert reopened["evidence"] == original["evidence"]
    journal = [entry for report in reopened["reports"] for entry in report.get("tool_calls", [])]
    verified_journal = bool(journal) and journal == diagnostics.get("local_broker_journal")
    returned = reopened["reports"][0]["report"] if reopened["reports"] else diagnostics.get("structured_cli_response")
    mathematics = (independent_expression(reopened["evidence"], returned["expression"])
                   if returned else independent_fixture(reopened["evidence"]))
    passes = (reopened["state"] == "completed" and verified_journal and len(reopened["reports"]) == 1
              and diagnostics.get("cli_exit_code") == 0 and diagnostics.get("turn_completed")
              and not diagnostics.get("local_broker_journal_invalid")
              and mathematics.get("status") == "verified"
              and verification["status"] == "independently_reconstructed"
              and verification["evidence_digest"] == approval
              and all(report["execution"] == "provider CLI" and report["verification"]["status"] == "verified"
                      for report in reopened["reports"]))
    if task.compact_codex_prompt and passes:
        (accepted,) = reopened["reports"]
        typed_calls = [item["typed_arguments"] for item in diagnostics["observed_mcp_events"]
                       if item["approved_tool"] and item["typed_arguments_match"]]
        corroborated = accepted["cli_evidence"]["corroborated_calls"]
        passes = (typed_calls == [approved_arguments] and bool(corroborated)
                  and corroborated == [{**receipt, "arguments": approved_arguments["arguments"]} for receipt in journal])
    sample = memory.latest()
    result = {
        "acceptance": "passed" if passes else "incomplete",
        "failure_category": acceptance_failure(passes, reopened, diagnostics, mathematics),
        "attempts": attempts,
        "official_codex_version": probe.version,
        "isolated_authentication": probe.authentication,
        "candidate": package,
        "approval_sha256": approval,
        "approved_typed_tool_result": tool,
        "provider_mcp_journal": journal,
        "cli_observation": diagnostics,
        "job_memory": asdict(sample) if sample else None,
        "job_memory_samples": memory_samples,
        "independent_mathematical_reference": mathematics,
        "archive": reopened,
        "reopened_verification": verification,
    }
    write_receipt(result_path, result)
    print(json.dumps({"acceptance": result["acceptance"], "archive_state": reopened["state"],
                      "provider_mcp_calls": len(journal), "structured_reports": len(reopened["reports"])}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("--approval")
    args = parser.parse_args()
    run = args.run.resolve()
    package, exe = prepared_candidate(run)
    frozen = FrozenProject(exe)
    sys.meta_path.insert(0, frozen)
    with patch.multiple(sys, create=True, frozen=True, executable=str(exe), _MEIPASS=str(frozen.directory)):
        if args.approval:
            execute(run / "candidate-codex-acceptance", package, args.previous.resolve(), args.approval)
        else:
            prepare(run / "candidate-codex-acceptance", package)


if __name__ == "__main__":
    main()

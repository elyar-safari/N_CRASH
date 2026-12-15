from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
from threading import Event

import pytest

from n_crash import ai_research, research_providers
from n_crash.model_provenance import state_digest
from n_crash.research_providers import CliProvider, ProviderError, REPLY_FIELDS, Response, decode_response, run_cli


def claim(expression):
    report = {key: "Synthetic mathematical review" for key in REPLY_FIELDS}
    report["expression"] = expression
    return report


def prepared(tmp_path, mode="independent", **options):
    path = tmp_path / "research.sqlite"
    task = ai_research.Task("Approved synthetic study", mode, "rational", **options)
    identifier = ai_research.create(path, task)
    return path, identifier, state_digest(ai_research.read(path, identifier)["evidence"])


def test_independent_reports_have_no_peer_output_and_disagreement_is_locally_resolved(tmp_path):
    path, identifier, approval = prepared(tmp_path)
    seen = []

    class Mock:
        def __init__(self, provider, profile, *, model):
            self.provider = provider

        def submit(self, prompt, timeout, cancel):
            seen.append(json.loads(prompt))
            expression = "(2*x^2-2)/(2*x-2)" if self.provider == "codex" else "x+1"
            return Response(claim(expression), {"input_tokens": 42, "output_tokens": 19}, .2)

    with pytest.raises(ValueError, match="Approve"):
        ai_research.start(path, identifier, "wrong", Event(), tmp_path, provider_factory=Mock)
    assert seen == []
    result = ai_research.start(path, identifier, approval, Event(), tmp_path, provider_factory=Mock)
    assert [row["previous_report"] for row in seen] == [None, None]
    assert result["state"] == "completed"
    assert [entry["verification"]["status"] for entry in result["reports"]] == ["verified", "rejected"]
    assert result["disagreements"][0]["resolved_by_reference"]
    assert all("evidence" in row and row["evidence"] == seen[0]["evidence"] for row in seen)
    assert ai_research.read(path, identifier) == result
    with pytest.raises(ValueError, match="Approve"):
        ai_research.start(path, identifier, approval, Event(), tmp_path, provider_factory=Mock)
    with sqlite3.connect(path) as db, pytest.raises(sqlite3.IntegrityError, match="immutable"):
        db.execute("UPDATE reports SET payload='{}'")


def test_sequential_review_budget_and_cancel_preserve_prior_reports(tmp_path):
    path, identifier, approval = prepared(tmp_path, "implementation_review", daily_calls=1)
    findings = []

    class Mock:
        def __init__(self, provider, profile, *, model):
            self.provider = provider

        def submit(self, prompt, timeout, cancel):
            findings.append(json.loads(prompt))
            return Response(claim(""), {}, .1)

    result = ai_research.start(path, identifier, approval, Event(), tmp_path, provider_factory=Mock)
    assert result["state"] == "failed" and len(result["reports"]) == len(findings) == 1
    assert "daily" in result["events"][-1]["detail"]

    task = ai_research.Task("Second review", "analysis_verification", "rational")
    identifier = ai_research.create(path, task)
    approval = state_digest(ai_research.read(path, identifier)["evidence"])

    class CancelDuringReview(Mock):
        def submit(self, prompt, timeout, cancel):
            data = json.loads(prompt)
            if self.provider == "codex":
                assert data["previous_report"]["expression"] == ""
                cancel.set()
                raise ProviderError("cancelled", "Research was cancelled.")
            return super().submit(prompt, timeout, cancel)

    cancelled = ai_research.start(path, identifier, approval, Event(), tmp_path, provider_factory=CancelDuringReview)
    assert cancelled["state"] == "cancelled" and len(cancelled["reports"]) == 1


def test_invalid_or_outside_scope_results_are_not_verified(tmp_path):
    path, identifier, approval = prepared(tmp_path, "codex")

    class Invalid:
        def __init__(self, *args, **kwargs):
            pass

        def submit(self, prompt, timeout, cancel):
            return Response({"verified": True}, {}, .1)

    assert ai_research.start(path, identifier, approval, Event(), tmp_path, provider_factory=Invalid)["state"] == "failed"
    assert not ai_research.read(path, identifier)["reports"]
    assert ai_research.independent_check("linear", '__import__("os")')["status"] == "rejected"
    assert "credential withheld" in ai_research.validate_report(claim("token=private-value"))["expression"]


@pytest.mark.parametrize(("mode", "order", "iterations"), [
    ("codex", ("codex",), 1),
    ("claude", ("claude",), 1),
    ("independent", ("codex", "claude"), 1),
    ("implementation_review", ("codex", "claude"), 1),
    ("analysis_verification", ("claude", "codex"), 1),
    ("iterative", ("codex", "claude", "codex", "claude"), 2),
])
def test_supported_modes_bind_roles_and_retrospective_evidence(tmp_path, mode, order, iterations):
    path, identifier, approval = prepared(tmp_path, mode, iterations=iterations, max_calls=len(order))
    prompts = []

    class Mock:
        def __init__(self, provider, profile, *, model):
            pass

        def submit(self, prompt, timeout, cancel):
            prompts.append(json.loads(prompt))
            return Response(claim(""), {}, .1)

    receipt = ai_research.start(path, identifier, approval, Event(), tmp_path, provider_factory=Mock)
    assert receipt["state"] == "no_supported_relationship"
    assert receipt["scientific_status"] == "unverified"
    assert tuple(prompt["provider"] for prompt in prompts) == order
    assert all(prompt["evidence"] == receipt["evidence"] for prompt in prompts)
    assert prompts[0]["previous_report"] is None
    if mode == "independent":
        assert prompts[1]["previous_report"] is None
    elif mode in ai_research.REVIEW_INSTRUCTIONS:
        assert prompts[0]["role"] != prompts[1]["role"]
        assert all(prompt["previous_report"] == claim("") for prompt in prompts[1:])


def test_provider_commands_disable_tool_capabilities_and_validate_native_envelopes(tmp_path):
    assert "--tools" in CliProvider("claude", tmp_path)._command("claude.exe", tmp_path)
    codex = CliProvider("codex", tmp_path)._command("codex.exe", tmp_path)
    assert "shell_tool" in codex and "mcp_servers={}" in codex and "read-only" in codex
    body = claim("(x^2-1)/(x-1)")
    events = [{"type": "thread.started", "thread_id": "fixture"}, {"type": "turn.started"},
              {"type": "item.completed", "item": {"id": "answer", "type": "agent_message", "text": json.dumps(body)}},
              {"type": "turn.completed", "usage": {"input_tokens": 51, "output_tokens": 14}}]
    assert decode_response("codex", "\n".join(map(json.dumps, events)), .4).usage["input_tokens"] == 51
    events.insert(2, {"type": "item.completed", "item": {"id": "command", "type": "command_execution"}})
    with pytest.raises(ProviderError, match="outside the approved research workflow"):
        decode_response("codex", "\n".join(map(json.dumps, events)), .4)
    native = {"type": "result", "subtype": "success", "structured_output": body, "total_cost_usd": .001,
              "usage": {"input_tokens": 12}}
    assert decode_response("claude", json.dumps(native), .5).report == body
    assert decode_response("claude", json.dumps(native), .5).usage["provider_estimated_cost_usd"] == .001


def test_claude_bare_uses_only_the_approved_profile_key(tmp_path, monkeypatch):
    saved = {"value": None}
    invocations = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unrelated-console-key")
    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-openai-key")
    monkeypatch.setattr(research_providers, "find_executable", lambda _: str(tmp_path / "claude.exe"))
    monkeypatch.setattr(research_providers, "load_key", lambda target: saved["value"])

    def runner(argv, workspace, env, prompt, timeout, cancel):
        invocations.append(env)
        if "--version" in argv:
            return 0, "2.1.329 (Claude Code)", .01
        return 0, json.dumps({"type": "result", "subtype": "success",
                              "structured_output": claim(saved["value"])}), .1

    adapter = CliProvider("claude", tmp_path, runner=runner)
    assert adapter.probe(Event()).authentication == "Claude Console API key required"
    with pytest.raises(ProviderError, match="Save a Claude Console API key"):
        adapter.submit("disposable synthetic prompt", 10, Event())
    assert len(invocations) == 1 and "ANTHROPIC_API_KEY" not in invocations[0]
    saved["value"] = "scoped-synthetic-key"
    assert adapter.probe(Event()).authentication == "API key stored · connection unverified"
    result = adapter.submit("disposable synthetic prompt", 10, Event())
    assert [entry.get("ANTHROPIC_API_KEY") for entry in invocations] == [None, None, saved["value"]]
    assert all("OPENAI_API_KEY" not in env for env in invocations)
    assert result.report["expression"] == "[credential withheld]"
    assert research_providers.claude_credential_target(tmp_path) != research_providers.claude_credential_target(
        tmp_path / "other-profile")

@pytest.mark.skipif(sys.platform != "win32", reason="Verifies the Windows job process wrapper.")
def test_windows_cli_process_times_out_under_job_limit(tmp_path):
    import os

    env = {"SYSTEMROOT": os.environ["SYSTEMROOT"]}
    argv = [sys.executable, "-I", "-B", "-c", "import time; time.sleep(5)"]
    with pytest.raises(ProviderError) as caught:
        run_cli(argv, tmp_path, env, "", .3, Event())
    assert caught.value.status == "timed_out"

def test_local_probe_reports_exact_isolated_profile_and_sign_in_command(tmp_path, monkeypatch):
    profile = tmp_path / "Research's profiles"
    binary = tmp_path / "OpenAI Codex" / "codex.exe"
    monkeypatch.setattr(research_providers, "find_executable", lambda _: str(binary))
    calls = []

    def runner(argv, workspace, env, prompt, timeout, cancel):
        calls.append((argv, env, prompt))
        return (0, "codex-cli 1.2.3", .01) if "--version" in argv else (1, "Not logged in", .01)

    status = CliProvider("codex", profile, runner=runner).probe(Event())
    assert status.authentication == "sign-in required" and status.version == "1.2.3"
    assert status.executable == str(binary)
    assert status.profile_directory == str((profile / "codex").resolve())
    command = research_providers.codex_login_command(profile, status.executable)
    assert "Research''s profiles" in command and command.endswith(f"& '{binary}' login")
    assert [args[1:] for args, _, _ in calls] == [["--version"], ["login", "status"]]
    assert all(env["CODEX_HOME"] == status.profile_directory and not text for _, env, text in calls)


@pytest.mark.parametrize("exit_code, detail, expected", [
    (1, "401 invalid x-api-key", "Check the Claude Console API key"),
    (0, "insufficient credits", "rate, credit, or usage limit"),
    (1, "ECONNREFUSED", "Check network and certificate settings"),
])
def test_selected_claude_binary_stays_explicit_and_error_details_are_safe(
    tmp_path, monkeypatch, exit_code, detail, expected,
):
    binary = tmp_path / "claude.exe"
    binary.touch()
    monkeypatch.setattr(research_providers, "find_executable", lambda _: pytest.fail("must not use PATH fallback"))
    monkeypatch.setattr(research_providers, "load_key", lambda _: "private-test-key")

    def runner(argv, workspace, env, prompt, timeout, cancel):
        assert argv[0] == str(binary)
        if argv[1:] == ["--version"]:
            assert "ANTHROPIC_API_KEY" not in env
            return 0, "2.1.334 (Claude Code)", .01
        assert env["ANTHROPIC_API_KEY"] == "private-test-key"
        return exit_code, json.dumps({"type": "result", "is_error": True,
                                      "result": detail + " private-test-key"}), .1

    adapter = CliProvider("claude", tmp_path, executable=binary, runner=runner)
    assert adapter.probe(Event()).executable == str(binary)
    with pytest.raises(ProviderError, match=expected) as error:
        adapter.submit("approved fixture", 5, Event())
    assert "private-test-key" not in str(error.value)
    binary.unlink()
    assert adapter.probe(Event()).authentication == "unavailable"
    with pytest.raises(ProviderError, match="unavailable"):
        adapter.submit("approved fixture", 5, Event())

@pytest.mark.parametrize("fixture, expression, claim_type", [
    ("finite_normalizer", "1/12", "finite_normalization"),
    ("binomial_mass", "35*(1/3)^3*(2/3)^4", "binomial_probability"),
    ("quadratic_minimum", "4/3", "quadratic_minimizer"),
])
def test_typed_synthetic_claims_and_archived_reference_reconstruction(tmp_path, fixture, expression, claim_type):
    path = tmp_path / "typed-review.sqlite3"
    proposals = []

    class MockClaude:
        def __init__(self, provider, profile, *, model):
            assert provider == "claude"

        def submit(self, prompt, timeout, cancel):
            proposals.append(json.loads(prompt))
            return Response(claim(expression), {"input_tokens": 20}, .1)

    task = ai_research.Task("Synthetic claim", "claude", fixture, max_calls=1)
    identifier = ai_research.create(path, task)
    assert ai_research.verify_archive(path, identifier)["status"] == "no_report"
    with pytest.raises(ValueError, match="Approve the exact"):
        ai_research.start(path, identifier, "wrong digest", Event(), tmp_path, provider_factory=MockClaude)
    assert proposals == []
    report = ai_research.start(path, identifier, state_digest(task.approved_payload), Event(), tmp_path,
                               provider_factory=MockClaude)
    verification = report["reports"][0]["verification"]
    assert verification["status"] == "verified" and verification["claim_type"] == claim_type
    assert proposals[0]["evidence"]["claim_type"] == claim_type
    assert state_digest(proposals[0]["evidence"]) == state_digest(task.approved_payload)
    assert ai_research.independent_check(fixture, "0")["status"] == "rejected"
    assert ai_research.independent_check(fixture, "")["status"] == "unsupported"
    assert ai_research.verify_archive(path, identifier)["status"] == "independently_reconstructed"

    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TRIGGER reports_no_update")
        forged = report["reports"][0]
        forged["report"]["expression"] = "0"
        db.execute("UPDATE reports SET payload=?, digest=? WHERE session=? AND sequence=1",
                   (json.dumps(forged), state_digest([identifier, 1, forged]), identifier))
    assert ai_research.read(path, identifier)["reports"][0]["verification"]["status"] == "verified"
    check = ai_research.verify_archive(path, identifier)
    assert check["status"] == "integrity_failure"
    assert check["findings"][0]["reference"]["status"] == "rejected"

@pytest.mark.parametrize("expression, expected", [
    ("1/12 + 1e-30", "rejected"),
    ("1 / (12 + x - x)", "unverified"),
    ("0 * (1 / 0) + 1/12", "unverified"),
    ("1e-999999999", "unverified"),
    ("2**100", "unverified"),
])
def test_numeric_findings_preserve_exact_literals_and_fail_safely(expression, expected):
    assert ai_research.independent_check("finite_normalizer", expression)["status"] == expected

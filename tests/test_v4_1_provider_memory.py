"""Regressions for broker startup and the separate AI provider resource policy."""

from pathlib import Path
import subprocess
import sys

import pytest

from n_crash import ai_research, provider_resources
from n_crash.research_providers import CliProvider


def test_lightweight_broker_preserves_approved_fixture_digest():
    root = Path(__file__).resolve().parents[1]
    code = """
from n_crash.research_tools import preview
import sys
record = preview({"tool": "mathematical_specification", "arguments": {"fixture": "linear"}})
assert record["sha256"] == "0e6175e62adf89c6e5319693de77fa2dadea2f27afc24c3f7d8438b0541af8fb"
assert not set(("numpy", "scipy", "sklearn", "torch", "PySide6")).intersection(sys.modules)
"""
    subprocess.run([sys.executable, "-S", "-c", code], cwd=root, check=True, timeout=10)


def test_provider_preset_validates_host_memory_and_preserves_saved_value(tmp_path, monkeypatch):
    path = tmp_path / "provider.json"
    assert provider_resources.read_memory(path) == 1536
    monkeypatch.setattr(provider_resources, "host_available_mib", lambda: 1730)
    provider_resources.save_memory(path, 1024)
    assert provider_resources.read_memory(path) == 1024
    with pytest.raises(ValueError, match="1?536 MiB plus 512 MiB"):
        provider_resources.save_memory(path, 1536)
    for invalid in (768, 4096, True, "1024"):
        with pytest.raises(ValueError, match="supported"):
            provider_resources.save_memory(path, invalid)
    assert provider_resources.read_memory(path) == 1024


@pytest.mark.parametrize(("code", "output", "expected"), [
    (1, "401 unauthorized", "Sign in"),
    (0xC0000409, "memory allocation of 135184 bytes failed", "1536 MiB"),
    (0xC00000FD, "", "stack overflow"),
    (1, "MCP server startup failed: connection closed", "MCP broker failed"),
    (1, "unexpected status 503", "provider service"),
    (1, "network error", "network and certificate"),
    (1, "rate limit", "rate, credit, or usage limit"),
])
def test_provider_failures_have_distinct_actions(tmp_path, code, output, expected):
    provider = CliProvider("codex", tmp_path)
    assert expected in str(provider._connection_error(output, code))


def test_exact_required_tool_instruction_is_bound_to_the_preview():
    options = {"interactive_tools": True, "tool_requests": (
        {"tool": "mathematical_specification", "arguments": {"fixture": "linear"}},
    )}
    original = ai_research.Task("Fixture", "codex", "linear", **options)
    required = ai_research.Task("Fixture", "codex", "linear", require_tool_call=True, **options)
    initial = ai_research.outbound_evidence(original)
    updated = ai_research.outbound_evidence(required)
    assert "Before answering, call" in updated["tool_use_instruction"]
    assert ai_research.approval_fingerprint(original, initial) != ai_research.approval_fingerprint(required, updated)
    with pytest.raises(ValueError, match="requiring a tool call"):
        ai_research.Task("Fixture", "codex", "linear", require_tool_call=True).validate()

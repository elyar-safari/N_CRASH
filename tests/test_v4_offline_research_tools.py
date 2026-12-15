import pytest

from scripts.v4_offline_research_tools import approved_export, preview


@pytest.mark.parametrize("tool, arguments", [
    ("synthetic_fixture", {"fixture": "binomial_mass"}),
    ("mathematical_specification", {"fixture": "quadratic_minimum"}),
    ("sanitized_summary", {"fixture": "linear"}),
    ("formula_registry", {"key": "model:Haar wavelet analysis"}),
    ("independent_references", {}),
    ("numerical_stability", {}),
    ("expression_verification", {}),
    ("statistical_assumptions", {}),
    ("regression_evidence", {}),
])
def test_offline_research_tools_bind_the_exact_preview(tool, arguments):
    request = {"tool": tool, "arguments": arguments}
    shown = preview(request)
    assert shown["payload"]["result"] and approved_export(request, shown["sha256"]) == shown
    with pytest.raises(ValueError, match="exact offline research tool preview"):
        approved_export(request, "0"*64)


@pytest.mark.parametrize("submission", [
    {"tool": "read_database", "arguments": {}},
    {"tool": "synthetic_fixture", "arguments": {"fixture": "sealed-cohort"}},
    {"tool": "synthetic_fixture", "arguments": {"fixture": {"path": "data/capture.sqlite3"}}},
    {"tool": "numerical_stability", "arguments": {"path": "data/capture.sqlite3"}},
    {"tool": "formula_registry", "arguments": {"key": "../../data/capture.sqlite3"}},
])
def test_offline_research_tool_allowlist_rejects_unapproved_inputs(submission):
    with pytest.raises(ValueError):
        preview(submission)

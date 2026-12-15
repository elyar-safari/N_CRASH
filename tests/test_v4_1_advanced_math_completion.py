"""Check the worker, independent references, and the approval-bound tool server."""

from copy import deepcopy
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
from threading import Event

import pytest

from n_crash import ai_research, experiments, hierarchical_bayes_references, parametric_copula_references
from n_crash import recurrence_references, research_mcp, research_providers, research_review, research_tools, v4_verification
from n_crash.model_provenance import state_digest
from n_crash.v4_reports import export
from tests.test_registry_calendar import calendar_fixture


def archive(path, method, config, dataset=None):
    identifier = experiments.create(path, method, method, config=config, dataset=dataset)
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    receipt = v4_verification.verify(path, identifier)
    assert receipt["passed"], [row for row in receipt.get("references", []) if not row["passed"]]
    return identifier, experiments.read(path, identifier)["result"]["calculation"]


def test_copula_archive_and_approved_descriptive_projection(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).digest()
    config = experiments.Configuration(draws=20, size=16)
    key, result = archive(path, "parametric-copula", config, dataset["id"])
    assert sha256(capture.read_bytes()).digest() == before
    assert {model["family"] for row in result["findings"].values() for model in row["models"].values()} == {"gaussian", "student-t"}
    summary = research_tools.historical_summary(path, key)
    assert summary["method"] == "parametric-copula" and summary["cohort_sha256"] == dataset["fingerprint"]
    assert dataset["id"] not in json.dumps(summary) and str(path) not in json.dumps(summary)
    from n_crash.datasets import load_dataset
    _, rows = load_dataset(path, dataset["id"])
    forged = deepcopy(result)
    next(iter(forged["findings"].values()))["models"]["student-t"]["finite_upper_tail"][0]["p_y_gt_q_given_x_gt_q"] += .001
    cases = parametric_copula_references.historical_reference_pairs(rows)
    assert not all(row["passed"] for row in parametric_copula_references.verify(forged, cases, config))


def test_hierarchical_draws_and_unconverged_claim_evidence_are_independent(tmp_path):
    path = tmp_path / "bayes.sqlite3"
    config = experiments.Configuration(draws=20)
    key, result = archive(path, "hierarchical-bayes-sampling", config)
    target = tmp_path / "posterior.json"
    export(path, key, target)
    assert json.loads(target.read_bytes())["verification"]["passed"]
    forged = deepcopy(result)
    group = forged["findings"]["cases"]["balanced"]["diffuse"]["groups"][0]
    group["diagnostics"]["bulk_ess"] /= 2
    assert not all(row["passed"] for row in hierarchical_bayes_references.verify(forged, config))


def test_registered_temporal_study_reconstructs_known_period_and_rejects_recurrence_tamper(tmp_path):
    from n_crash.recurrence_study import instruments

    config = experiments.Configuration(draws=20, size=16, synthetic_count=128)
    path = tmp_path / "temporal.sqlite3"
    _, result = archive(path, "temporal-recurrence", config)
    known = result["findings"]["known period and drift"]["seasonal"]
    assert known["log_slope"] == pytest.approx(.0008)
    assert known["phase_energy"] == pytest.approx(.21**2/2)
    assert known["residual_energy"] < 1e-25
    assert result["findings"]["known level break"]["state_space"]["last_innovations"]
    _, cases = instruments(config.seed, config.synthetic_count, config.size)
    result["findings"]["independent random"]["recurrence"][0]["line_length_counts"]["1"] += 1
    assert not all(row["passed"] for row in recurrence_references.verify(result, cases, config))


def test_instrument_selection_has_distinct_archive_and_handles_degenerate_codes(tmp_path):
    from n_crash.observation_likelihood import CANDIDATES, DIAGNOSTIC_SELECTION_VERSION, MODELS, fit_joint, instruments
    from n_crash.observation_likelihood_references import compare_references

    path = tmp_path / "selection.sqlite3"
    config = experiments.Configuration(seed=161803, synthetic_count=400)
    _, result = archive(path, "synthetic-instrument-model-selection", config)
    assert result["version"] == DIAGNOSTIC_SELECTION_VERSION
    for case in result["findings"]["cases"].values():
        assert list(case["models"]) == sorted(CANDIDATES)
        assert len(case["ranking"]["bic"]) == case["eligible_count"]
        assert case["eligible_count"] > 0
    assert all(fit_joint(model, [41]*160)["status"] == "insufficient_distinct_instrument_codes" for model in CANDIDATES)
    with pytest.raises(ValueError, match="declared integer observation codes"):
        fit_joint(MODELS[1], [True, 41, 42], diagnostics=True)
    altered = deepcopy(result)
    case = altered["findings"]["cases"][MODELS[1]]
    case["models"][MODELS[1]]["optimization"]["attempts"][0]["mixture_diagnostics"]["effective_counts"][0] += 1
    _, data = instruments(config.seed, config.synthetic_count)
    assert any(not row["passed"] and "effective component" in row["check"] for row in compare_references(altered, data))


@pytest.mark.parametrize(("fixture", "answer"), [
    ("matrix_inverse_entry", "-1/10"), ("directional_derivative", "1"),
    ("balanced_logistic_variance", "1/4"), ("bounded_quadratic_value", "-5"),
])
def test_closeout_claims_bind_an_exact_fixture(fixture, answer):
    assert ai_research.independent_check(fixture, answer)["status"] == "verified"
    assert ai_research.independent_check(fixture, "0")["status"] == "rejected"
    assert ai_research.independent_check(fixture, "evaluate(anything)")["status"] == "unverified"


def wires(entry, *, denied=True):
    tool = entry["payload"]["request"]["tool"]
    approved = {"input_sha256": entry["sha256"], "arguments": entry["payload"]["request"]["arguments"]}
    requests = [("initialize", {"protocolVersion": "2025-06-18"}), ("tools/list", {})]
    if denied:
        requests.append(("tools/call", {"name": tool, "arguments": dict(approved, arguments={"path": "capture.sqlite3"})}))
    requests.append(("tools/call", {"name": tool, "arguments": approved}))
    return "".join(json.dumps({"jsonrpc": "2.0", "id": index, "method": method, "params": params})+"\n"
                   for index, (method, params) in enumerate(requests, 1))


def test_mcp_commits_typed_result_and_counts_rejected_calls(tmp_path):
    entry = research_tools.preview({"tool": "mathematical_specification", "arguments": {"fixture": "linear"}})
    target, journal = io.StringIO(), io.StringIO()
    research_mcp.serve(io.StringIO(wires(entry)+wires(entry, denied=False)), target, [entry], journal, limit=2)
    records = list(map(json.loads, target.getvalue().splitlines()))
    assert records[1]["result"]["tools"][0]["inputSchema"]["properties"]["input_sha256"]["const"] == entry["sha256"]
    assert records[2]["result"]["isError"]
    assert records[3]["result"]["structuredContent"] == entry
    assert records[-1]["result"]["isError"]
    assert len(journal.getvalue().splitlines()) == 1


def test_codex_cli_contract_archives_local_broker_usage(tmp_path):
    path = tmp_path / "assistant.sqlite3"
    codex = tmp_path / "codex.exe"
    codex.touch()
    task = ai_research.Task("Interactive local fixture", "codex", "linear", interactive_tools=True,
                            tool_requests=({"tool": "mathematical_specification", "arguments": {"fixture":"linear"}},))
    identifier = ai_research.create(path, task)
    evidence = ai_research.read(path, identifier)["evidence"]
    digest = ai_research.approval_fingerprint(task, evidence)
    counts = []

    def runner(argv, workspace, env, prompt, timeout, cancel):
        entry = json.loads(prompt)["evidence"]["tool_results"][0]
        data = workspace / "approved-tools.json"
        assert "shell_tool" in argv and any("mcp_servers={ncrash_research=" in item for item in argv)
        child = subprocess.run([sys.executable, str(Path(ai_research.__file__).parents[1]/"main.py"),
                                "--research-mcp", str(data), state_digest([entry])], input=wires(entry),
                               text=True, encoding="utf-8", capture_output=True, timeout=25, check=True)
        completion = json.loads(child.stdout.splitlines()[-1])
        assert completion["result"]["structuredContent"] == entry
        counts.append(completion)
        reply = dict.fromkeys(research_providers.REPLY_FIELDS, "Synthetic acceptance report")
        reply["expression"] = "2*x+3"
        (workspace / research_providers.FINAL_OUTPUT).write_text(json.dumps(reply), encoding="utf-8")
        return 0, "\n".join(map(json.dumps, [
            {"type": "thread.started", "thread_id": "fixture"}, {"type": "turn.started"},
            {"type": "item.completed", "item": {"id": "tool", "type": "mcp_tool_call", "server": "ncrash_research",
             "tool": "mathematical_specification", "status": "completed",
             "arguments": {"input_sha256": entry["sha256"], "arguments": {"fixture": "linear"}},
             "result": {"structured_content": completion["result"]["structuredContent"]}}},
            {"type": "item.completed", "item": {"id": "answer", "type": "agent_message", "text": json.dumps(reply)}},
            {"type": "turn.completed", "usage": {"input_tokens": 11, "output_tokens": 7}},
        ])), .05

    def factory(name, profile, model):
        return research_providers.CliProvider(name, profile, model=model, executable=str(codex), runner=runner)

    with pytest.raises(ValueError, match="Approve the exact"):
        ai_research.start(path, identifier, state_digest(evidence), Event(), tmp_path, provider_factory=factory)
    assert not counts
    report = ai_research.start(path, identifier, digest, Event(), tmp_path, provider_factory=factory)
    assert report["state"] == "completed"
    assert report["reports"][0]["execution"] == "local fixture" and len(report["reports"][0]["tool_calls"]) == 1
    assert ai_research.verify_archive(path, identifier)["findings"][0]["tool_receipts_match"]


def test_approved_source_review_projection_is_bound_without_source_content(tmp_path):
    path = tmp_path / "ai.sqlite3"
    selected = tmp_path / "local.json"
    draft = research_review.prepare({"title":"Private math proposal", "affected_files":["n_crash/research_review.py"],
                                    "proposed_change":"Record a known derivative.", "mathematical_justification":"d(x)=1.",
                                    "suggested_tests":["Compare d(x) with 1"]})
    reviewed = research_review.review(draft, draft["packet_sha256"], "Fixture Reviewer", "recommend_approval", "Check complete.")
    record = research_review.approve(reviewed, reviewed["review_sha256"], "Fixture Approver")
    research_review.write_new(selected, record)
    fingerprint = ai_research.import_source_review(path, selected)
    task = ai_research.Task("Source review approved material", "codex", "linear", source_review_sha256=fingerprint)
    key = ai_research.create(path, task)
    evidence = ai_research.read(path, key)["evidence"]
    assert evidence["approved_source_review"]["decision_sha256"] == record["decision_sha256"]
    assert "Private math proposal" not in json.dumps(evidence)
    assert "Fixture Reviewer" not in json.dumps(evidence) and str(selected) not in json.dumps(evidence)
    assert ai_research.verify_archive(path, key)["evidence_matches"]


@pytest.mark.parametrize(("fixture", "answer"), [("wilson_zero_count", "1/6"), ("beta_credible_quantile", "1/2"),
                                               ("triangular_cdf", "1/16"), ("without_replacement_covariance", "-3/50")])
def test_expanded_exact_claim_controls(fixture, answer):
    assert ai_research.independent_check(fixture, answer)["status"] == "verified"
    assert ai_research.independent_check(fixture, "0")["status"] == "rejected"


def test_piecewise_exact_comparison_checks_endpoints_and_decimal_coefficients():
    from n_crash.formula_builder import Formula, safe_equivalence

    assert safe_equivalence(Formula("first", "where_lt(x,0,-x,x)"),
                            Formula("second", "where_lt(x*x,0,8,where_lt(x,0,-x,x))"))["established"]
    assert not safe_equivalence(Formula("point", "where_lt(x*x,0,0,where_lt(0,x*x,1,2))"),
                                Formula("elsewhere", "1"))["established"]
    assert not safe_equivalence(Formula("hole", "where_lt(x,0,x,(x*x-1)/(x-1))"),
                                Formula("whole", "where_lt(x,0,x,x+1)"))["established"]
    assert not safe_equivalence(Formula("decimal A", "1.000000000000000001*x"),
                                Formula("decimal B", "1.000000000000000002*x"))["established"]
    assert safe_equivalence(Formula("decimal product", "0.1*x+0.2*x"), Formula("decimal", "0.3*x"))["established"]

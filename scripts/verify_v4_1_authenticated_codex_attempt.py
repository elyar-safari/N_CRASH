"""Reproduce the archived response-decoding failure without sending a provider request."""

import argparse
import ast
from contextlib import closing
from fractions import Fraction
import json
from pathlib import Path
import sqlite3
import sys

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import digest


def affine(node):
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return Fraction(0), Fraction(node.value)
    if isinstance(node, ast.Name) and node.id == "x":
        return Fraction(1), Fraction(0)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        terms = affine(node.operand)
        return tuple(-value for value in terms) if isinstance(node.op, ast.USub) else terms
    if not isinstance(node, ast.BinOp):
        raise ValueError("The returned expression is outside this independent affine control.")
    left, right = affine(node.left), affine(node.right)
    if isinstance(node.op, ast.Add):
        return left[0] + right[0], left[1] + right[1]
    if isinstance(node.op, ast.Sub):
        return left[0] - right[0], left[1] - right[1]
    if isinstance(node.op, ast.Mult) and not (left[0] and right[0]):
        return left[0] * right[1] + left[1] * right[0], left[1] * right[1]
    raise ValueError("The expression is outside the affine sum and product grammar.")


def verify_observed_math(evidence, report):
    slope, intercept = affine(ast.parse(report["expression"], mode="eval").body)
    (x0, y0), (x1, y1) = evidence["fixture"]["observations"][:2]
    expected_slope = Fraction(y1-y0, x1-x0)
    expected_intercept = y0 - expected_slope*x0
    observations = []
    for x, y in evidence["fixture"]["observations"]:
        predicted = slope*x + intercept
        observations.append({"x": x, "observed": y, "predicted": str(predicted), "residual": str(predicted-y)})
    assert (slope, intercept) == (expected_slope, expected_intercept) == (2, 3)
    assert len(observations) == 4 and all(row["residual"] == "0" for row in observations)
    return {"verification": "exact affine coefficients", "ordinary_real_domain": "all real numbers",
            "slope": str(slope), "intercept": str(intercept), "observations": observations}


def reproduce_decoder(observed):
    from n_crash.research_providers import ProviderError, decode_response

    (event,) = observed["observed_mcp_events"]
    report = observed["structured_cli_response"]
    tool = "mathematical_specification"
    projected = (
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "mcp_tool_call", "server": "ncrash_research",
                                          "tool": tool, "arguments": event["typed_arguments"]}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(report)}},
        {"type": "turn.completed", "usage": observed["provider_usage"]},
    )
    json_lines = "\n".join(json.dumps(item, ensure_ascii=False) for item in projected)
    pure = decode_response("codex", json_lines, observed["runner_duration_seconds"], tool_names=(tool,))
    assert pure.report == report and pure.usage == observed["provider_usage"]
    local_diagnostic = "WARNING: local acceptance control deliberately inserts a non-JSON console line"
    try:
        decode_response("codex", local_diagnostic + "\n" + json_lines,
                        observed["runner_duration_seconds"], tool_names=(tool,))
    except ProviderError as exc:
        assert isinstance(exc.__cause__, json.JSONDecodeError)
        return {"control": "offline decoder reproduction on the accepted embedded bytecode",
                "recorded_non_json_lines_in_actual_run": observed["non_json_lines"],
                "json_event_projection_accepted": True, "representative_non_json_line_rejected": True,
                "error_category": type(exc.__cause__).__name__, "application_error": str(exc),
                "comparison_note": "The control uses an allowlisted event projection. It does not reconstruct the original console transcript.",
                "external_requests": 0}
    raise AssertionError("The frozen decoder unexpectedly accepted a mixed stream.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    folder = args.run.resolve() / "candidate-codex-acceptance"
    receipt = json.loads((folder / "authenticated-codex-result.json").read_bytes())
    candidate = receipt["candidate"]
    executable = Path(candidate["executable"])
    assert digest(executable) == candidate["executable_sha256"]
    observed = receipt["cli_observation"]
    assert receipt["archive"]["state"] == "failed" and not receipt["archive"]["reports"]
    assert observed["turn_completed"] and observed["cli_exit_code"] == 0 and observed["non_json_lines"] > 0
    broker = observed["local_broker_journal"]
    (event,) = observed["observed_mcp_events"]
    assert event["approved_tool"] and event["typed_arguments_match"]
    tool = receipt["approved_typed_tool_result"]
    assert event["typed_arguments"] == {"input_sha256": tool["sha256"], "arguments": {"fixture": "linear"}}
    assert broker == [{"name": "mathematical_specification", "input_sha256": tool["sha256"],
                       "result_sha256": tool["sha256"]}]
    assert not observed["local_broker_journal_invalid"]
    math = verify_observed_math(receipt["archive"]["evidence"], observed["structured_cli_response"])
    sys.meta_path.insert(0, FrozenProject(executable))
    decoder = reproduce_decoder(observed)
    archive = folder / "provider-acceptance.sqlite3"
    session = receipt["archive"]["id"]
    with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT state FROM sessions WHERE id=?", (session,)).fetchone() == ("failed",)
        assert db.execute("SELECT sequence,provider FROM attempts WHERE session=?", (session,)).fetchall() == [(1, "codex")]
        assert db.execute("SELECT count(*) FROM reports WHERE session=?", (session,)).fetchone() == (0,)
    result = {"exact_executable_sha256": candidate["executable_sha256"], "ordinary_affine_check": math,
              "decoder_evidence": decoder, "archive": {"id": session, "sha256": digest(archive),
              "state": "failed", "existing_reports": 0, "integrity": "ok", "foreign_keys": "ok"},
              "provider_mcp_call_corroborated": True}
    with (folder / "independent-attempt-verification.json").open("x", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
        out.write("\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()

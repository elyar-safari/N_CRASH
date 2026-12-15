"""Create unapproved provider previews and replay a disposable desktop archive."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
from fractions import Fraction
import json
import math
from pathlib import Path
import sqlite3
from statistics import correlation, median
import sys
from zoneinfo import ZoneInfo

from scripts.audit_v4_1_point_hmm_exact import FrozenProject
from scripts.build_v4_1_release_acceptance_audit import BUILD, EXE, RELEASE, digest


def json_file(path):
    return json.loads(path.read_bytes())


def write_receipt(path, receipt):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write("\n")


def prepare_provider_previews(folder):
    from n_crash import ai_research, research_mcp
    from n_crash.model_provenance import state_digest

    database = folder / "provider-previews.sqlite3"
    assert not database.exists()
    tool = {"tool": "mathematical_specification", "arguments": {"fixture": "linear"}}
    for provider in ("codex", "claude"):
        task = ai_research.Task(
            f"Operational acceptance — {provider.title()} linear fixture", provider, "linear",
            timeout_seconds=120, iterations=1, max_calls=1, daily_calls=12,
            tool_requests=(tool,), interactive_tools=True,
        )
        identifier = ai_research.create(database, task)
        archive = ai_research.read(database, identifier)
        assert archive["state"] == "awaiting_approval" and not archive["reports"]
        evidence = archive["evidence"]
        assert set(evidence) == {"material_contract", "fixture", "tool_results", "interactive_tools"}
        (snapshot,) = evidence["tool_results"]
        assert snapshot["payload"]["request"] == tool and snapshot["sha256"] == state_digest(snapshot["payload"])
        (registration,) = evidence["interactive_tools"]["tools"]
        arguments = registration["inputSchema"]["properties"]["arguments"]
        assert registration["name"] == tool["tool"] and arguments["properties"] == {
            "fixture": {"type": "string", "const": "linear"}}
        assert not arguments["additionalProperties"]
        assert evidence["interactive_tools"]["maximum_successful_calls"] == research_mcp.LIMIT == 12
        points = evidence["fixture"]["observations"]
        (x0, y0), (x1, y1) = points[:2]
        slope = Fraction(y1 - y0, x1 - x0)
        intercept = y0 - slope * x0
        assert all(y == slope * x + intercept for x, y in points)
        expression = f"{slope}*x+{intercept}"
        assert ai_research.independent_check("linear", expression)["status"] == "verified"
        assert ai_research.independent_check("linear", "2*x+4")["status"] == "rejected"
        write_receipt(folder / f"{provider}-outbound-preview.json", {
            "approval": "awaiting explicit user approval",
            "provider_order": task.schedule,
            "task": archive["task"],
            "approval_sha256": ai_research.approval_fingerprint(task, evidence),
            "outbound_evidence": evidence,
            "local_reference": {"expression": expression, "rows": len(points), "altered_intercept_rejected": True},
            "attempts": 0,
        })
    with closing(sqlite3.connect(database)) as conn:
        assert conn.execute("SELECT count(*) FROM attempts").fetchone()[0] == 0
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def verify_historical(run, receipts):
    export = run / "native-workspace/historical-descriptive.json"
    capture = (run / "integration-data/databases/capture.sqlite3").resolve()
    document = json_file(export)
    diagnostic = document["diagnostics"]
    checksum = digest(capture)
    cutoff = datetime.fromisoformat(document["exclusive_cutoff"])
    assert document["filters"]["group"] == "all" and document["filters"]["timestamp"] == "start"
    with closing(sqlite3.connect(capture.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        rows = connection.execute(
            "SELECT session_id, started, crashed, multiplier FROM rounds ORDER BY started, round_id"
        ).fetchall()
    assert checksum == digest(capture)
    assert all(datetime.fromisoformat(start) <= datetime.fromisoformat(crash) < cutoff
               for _, start, crash, _ in rows)
    zone = ZoneInfo("Europe/Istanbul")
    dated = [(datetime.fromisoformat(start).astimezone(zone).date().isoformat(), Fraction(str(value)))
             for _, start, _, value in rows]
    counts = Counter(date for date, _ in dated)
    assert len(rows) == diagnostic["rows"] == 80 and counts == diagnostic["istanbul_dates"]
    pairs = [(left[3], right[3]) for left, right in zip(rows, rows[1:]) if left[0] == right[0]]
    pearson = correlation(*zip(*pairs))
    observed = diagnostic["correlations"]["Adjacent selected rounds within a session"]
    assert observed["eligible"] == observed["used"] == len(pairs) == 79
    assert math.isclose(pearson, observed["dependence"]["pearson_r"], rel_tol=0, abs_tol=1e-14)
    comparison = diagnostic["distribution"]
    reference_date = min(counts)
    assert comparison["reference_group"] == reference_date
    reference = [value for date, value in dated if date == reference_date]
    remaining = [value for date, value in dated if date != reference_date]
    cdf_distance = max(abs(Fraction(sum(x <= cutoff for x in reference), len(reference))
                           - Fraction(sum(x <= cutoff for x in remaining), len(remaining)))
                       for cutoff in set(reference + remaining))
    assert math.isclose(float(cdf_distance), comparison["empirical_cdf_distance"], rel_tol=0, abs_tol=1e-14)
    medians = [float(median(values)) for values in (reference, remaining)]
    assert all(math.isclose(a, b, rel_tol=0, abs_tol=1e-14)
               for a, b in zip(medians, comparison["medians"], strict=True))
    write_receipt(receipts / "historical-descriptive-replay.json", {
        "scope": "disposable chronological desktop fixture",
        "export_sha256": digest(export), "unchanged_capture_sha256": checksum,
        "exclusive_cutoff": document["exclusive_cutoff"], "rows": len(rows), "local_dates": dict(counts),
        "pearson_r": pearson, "adjacent_pairs": len(pairs),
        "reference_date": reference_date, "empirical_cdf_distance": str(cdf_distance), "group_medians": medians,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run.resolve()
    identity = json_file(run / "package-verification.json")
    executable = Path(identity["executable"])
    assert digest(executable) == EXE and identity["revision"] == RELEASE and identity["build_sha256"] == BUILD
    sys.meta_path.insert(0, FrozenProject(executable))
    receipts = run / "operational-receipts"
    receipts.mkdir(exist_ok=True)
    verify_historical(run, receipts)
    prepare_provider_previews(receipts)


if __name__ == "__main__":
    main()

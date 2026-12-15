"""Attach fresh evidence to the previous matrix and apply reviewed scope changes."""

import argparse
import ast
from collections import Counter
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
DECISIONS = {
    "LEAK-05": ("PARTIAL", "Built-in fitter isolation passed. The shipped sampled validator accepted "
                "deliberate preprocessing contamination at unsampled registered rows."),
    "FAIR-02": ("PARTIAL", "A valid local digest matched against two separate fixture round IDs. "
                "A provider-published, round-bound reveal cannot be authenticated."),
    "PERF-03": ("PARTIAL", "Offscreen navigation and background-worker controls passed. No measured "
                "event-loop latency test covered simultaneous collection, modeling, and large render workloads."),
}
GROUP_SCOPE = {
    "Advanced research infrastructure": "Reviewed saved replay, optimization, artifact, or report contracts. "
    "Reproduction eligibility is a workflow check and does not establish a live statistical signal.",
    "Anomaly and drift detection": "Reviewed the fixture or benchmark diagnostics path. Flags describe the "
    "observed sample and do not identify a provider change or actionable prediction.",
    "Calibration and uncertainty": "Reviewed finite-sample fit/coverage outputs and rendering or saved "
    "results. Calibration and coverage observations are conditional on the evaluated cohort.",
    "Completion dashboard": "Viewer loads the JSON matrix and computes verified/applicable with tested filtering.",
    "Data collection": "Reviewed collector and storage behavior using local fixtures and archived records. "
    "Current end-to-end provider capture was unverified.",
    "Data leakage prevention": "Reviewed temporal and integrity checks against the registered pipeline. "
    "See the independent cutoff audit and documented limits of sampled reconstruction.",
    "Database": "Reviewed the schema, data path and fixture or isolated archive evidence. The scale "
    "benchmark used generated SQLite outcomes.",
    "Ensemble research": "Reviewed averaging, separate stack fitting or retrospective paired gains on "
    "chronological partitions. These results describe the tested cohort.",
    "Evaluation metrics": "Reviewed metric formulas and scoring fixture. Statistical significance "
    "support refers to the calculation, independent of the sign or significance of an individual model.",
    "Experimental machine-learning models": "Reviewed fit and score paths on local and archived evidence. "
    "Executed models do not establish a predictive advantage.",
    "Fairness verification": "Reviewed local digest or report behavior. Provider proof authenticity "
    "depends on separately documented and supplied protocol evidence.",
    "Feature research": "Reviewed the registered lag, time, chronological feature-study or explanation "
    "path and experiment evidence. Historical importance is cohort-specific.",
    "GUI": "Reviewed the linked desktop entry point and widget/loading smoke coverage or saved panel evidence.",
    "Independent validation": "Reviewed cutoff, different protocol partitions or frozen artifact checks. "
    "Same-cohort reproduction and truly independent replication are separate tests.",
    "Performance and stability": "Reviewed offscreen, recorded-workload or loopback evidence for the "
    "specific performance path. Current provider reliability was outside the fixture.",
    "Round lifecycle": "Reviewed round projection and archived phase counts. Undocumented betting "
    "and settlement semantics are unconfirmed.",
    "Statistical analysis": "Reviewed estimator or diagnostic implementation and fixture outputs. "
    "The matrix verifies a calculation path and does not infer a provider signal.",
}
SPECIFIC = {
    "COL-06": "Retention metadata and retained-body hashes are available. Original withheld bytes are unavailable.",
    "COL-10": "Watermark control covers relay delivery gaps. A connection never observed cannot be included.",
    "COL-12": "The prior cited test reused an identical shape. A fresh three-message fixture verified two distinct variants.",
    "RND-01": "Archive confirms projections and pre-start stage ordering. Exact betting and settlement semantics remain unconfirmed.",
    "DB-04": "Verified the authenticated batch write on loopback. Separate rejected requests carrying a body "
    "sometimes lost the 403 response on Windows. See the final audit's test history.",
    "DB-10": "Verified indexed loading and full default CPU fitting on 1,000,001 explicitly synthetic rows.",
    "DB-11": "The existing executable migrated a disposable archive and preserved all 14,283 round rows.",
    "ML-14": "Reproduced source and packaged HMM Brier and independently matched all validation/holdout probabilities.",
    "VAL-07": "Prediction fitter inputs and artifact were invariant to holdout poisoning. The separate domain "
    "diagnostic intentionally trains on holdout covariates with domain labels.",
    "VAL-10": "Verified saved experiment metadata and reproduced the archived HMM run with a fixed dataset and seed.",
    "LEAK-02": "The shipped gate rejected sampled injections and accepted all four unsampled injections. "
    "The independent full-row replay caught all eight and matched all archived features.",
    "CAL-06": "Verified the Bayesian summary computation with prior sensitivity. No probability claim about live rounds is implied.",
    "DRIFT-06": "A fresh three-message fixture verified two distinct sanitized key shapes. "
    "Changes that preserve key shape are outside this check.",
    "DRIFT-11": "Domain-label classifier deliberately uses covariates from both periods. Its report "
    "does not feed the crash predictor.",
    "FAIR-01": "Local supplied SHA/HMAC digest consistency and persistence. Provider commitment authenticity is outside this scope.",
    "FAIR-03": "Official nonce serialization, progression and matching proof examples for the exact feed are unavailable.",
    "FAIR-04": "Matched the published SHA-256 abc test value and rejected the wrong input.",
    "FAIR-05": "Matched RFC 4231 cases 1 and 2 as exact UTF-8 text and rejected the wrong inputs.",
    "FAIR-06": "The exact provider input and multiplier derivation, rounding and published worked examples are unavailable.",
    "FAIR-07": "Recorded local digest associations can be reviewed. Unavailable authenticated provider history prevents a historical proof audit.",
    "RES-13": "Verified the conservative classifier and disjoint/frozen-artifact criteria using controls. "
    "The archived HMM did not establish an independently replicated result.",
    "GUI-09": "The app renders a local SHA/HMAC digest-check interface and local history. Authenticity is tracked separately.",
    "PERF-04": "Measured sampled peak RSS of 938.96 MiB for the default CPU million-row synthetic workload.",
    "PERF-08": "CPU fallback and CUDA execution retain separate status. Re-executed all four neural "
    "candidates on CUDA with the packaged app and separately confirmed HMM CPU execution.",
}


def tests_by_path(xml):
    return {
        case.attrib["classname"].replace(".", "/") + ".py::" + case.attrib["name"]:
        "passed" if len(case) == 0 else case[0].tag
        for case in ET.parse(xml).iter("testcase")
    }


def check(row, tests, files):
    if not row["source_file"]:
        return {}
    source = ROOT / row["source_file"]
    pattern = r"^(\d+)[–-](\d+)$"
    match = re.match(pattern, row["source_lines"])
    if not match:
        raise ValueError(f"Invalid range for {row['id']}: {row['source_lines']}")
    first, last = [int(value) for value in match.groups()]
    text = source.read_text(encoding="utf-8-sig")
    tree = ast.parse(text)
    matches = [node for node in ast.walk(tree)
               if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
               and node.name == row["symbol"].split(".")[-1] and first <= node.lineno <= last]
    if not matches or last > len(text.splitlines()):
        raise ValueError(f"Stale source location for {row['id']}")
    covered = files[row["source_file"]]
    count = sum(first <= line <= last for line in covered["executed_lines"])
    case = row["automated_test"]
    file, test_name = case.split("::")
    test_tree = ast.parse((ROOT / file).read_text(encoding="utf-8-sig"))
    method = next(node for node in ast.walk(test_tree)
                  if isinstance(node, ast.FunctionDef) and node.name == test_name.split("[")[0])
    return {"test_result": tests[case], "test_source_lines": f"{method.lineno}–{method.end_lineno}",
            "suite_lines_executed_in_source_range": count}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("previous_matrix", type=Path)
    parser.add_argument("coverage", type=Path)
    parser.add_argument("junit", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    before = json.loads(args.previous_matrix.read_text(encoding="utf-8-sig"))
    coverage = json.loads(args.coverage.read_text(encoding="utf-8"))
    covered = {name.replace("\\", "/"): value for name, value in coverage["files"].items()}
    tests = tests_by_path(args.junit)
    features = []
    for original in before["features"]:
        row = dict(original)
        identifier = row["id"]
        status, reason = DECISIONS.get(identifier, (row["status"], None))
        fresh = check(row, tests, covered)
        if status == "VERIFIED" and (fresh.get("test_result") != "passed"
                                    or not fresh["suite_lines_executed_in_source_range"]):
            raise SystemExit(f"Review required for {identifier}: {fresh}")
        row.update(fresh, previous_status=row["status"], status=status,
                   independent_review=reason or SPECIFIC.get(identifier) or GROUP_SCOPE[row["category"]])
        if reason:
            row["limitations"] = reason
        features.append(row)
    counts = Counter(entry["status"] for entry in features)
    applicable = len(features) - counts["NOT_APPLICABLE"]
    totals = coverage["totals"]
    result = {
        "audited_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "previous_audited_at": before["audited_at"],
        "status_counts": dict(counts), "applicable": applicable,
        "verified_percent": round(100 * counts["VERIFIED"] / applicable, 2),
        "test_coverage": {"display": f'{totals["percent_covered_display"]}% combined line/branch',
                          "totals": totals, "scope": "Latest complete n_crash Python test process and threads"},
        "evidence": {"source": "Current checkout inspected against package manifest",
                     "coverage_and_test_note": "Executed-line counts are for the complete suite, not per-test tracing.",
                     "report": "FINAL_INDEPENDENT_AUDIT.md"},
        "features": features,
    }
    args.destination.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with args.destination.with_suffix(".csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(key for row in features for key in row)))
        writer.writeheader()
        writer.writerows(features)
    print(f"Reviewed {len(features)} requirements. {dict(counts)}. {result['verified_percent']:.2f}% verified.")


if __name__ == "__main__":
    main()

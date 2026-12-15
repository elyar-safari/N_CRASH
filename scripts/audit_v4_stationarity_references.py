"""Publish source verification evidence for archived ADF and KPSS diagnostics."""

import argparse
from contextlib import closing
import json
import sqlite3
import subprocess
from time import perf_counter

import numpy as np

from n_crash.datasets import load_dataset
from n_crash.experiments import read as read_experiment
from n_crash.model_provenance import state_digest
from n_crash.stationarity_references import stationarity_references
from n_crash.v4_diagnostics import chronological_diagnostics
from n_crash.v4_verification import receipt as read_receipt
from n_crash.v4_visuals import archived_inputs
from scripts.audit_v4_logging_reference import cases, digest, read, write_json
from scripts.audit_v4_sequence_references import PRIOR, PRIOR_AUDIT, PRIOR_SHA256, ROOT, preservation


PHASE = "v4-stationarity-verification-20261206"
RUN = ROOT / "build" / PHASE
DOCS = ROOT / "docs/verification" / PHASE
BASELINE = ROOT / "build/v4-pacf-change-point-20261206"


def sealed_fixture(path):
    saved = read(path)
    payload = saved["payload"]
    assert state_digest(payload) == saved["report_sha256"]
    research = path.parent / "research.sqlite3"
    capture = path.parent / "capture.sqlite3"
    before = [digest(db) for db in (research, capture)]
    manifest, cohort = load_dataset(research, payload["dataset"])
    assert manifest["fingerprint"] == payload["cohort_sha256"]
    values = np.array([item.multiplier for item in cohort])
    values.setflags(write=False)
    archived = payload["diagnostics"]["stationarity"]
    verified = stationarity_references(values, archived, lambda: None)
    assert before == [digest(db) for db in (research, capture)]
    return {"cohort_sha256": manifest["fingerprint"], "report_sha256": saved["report_sha256"],
            "observations": len(cohort), "archived": archived, "verification": verified}


def prior_desktop_archive():
    packaged = PRIOR / "exact"
    path = packaged / "packaged-acceptance-data/databases/capture.research-v4.sqlite3"
    report = packaged / "packaged-acceptance/scientific-fixture.json"
    wal = path.with_suffix(path.suffix + "-wal")
    files = tuple(item for item in (path, wal, report) if item.is_file())
    hashes = {item.name: digest(item) for item in files}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        (identifier,), = db.execute("SELECT id FROM v4_experiments WHERE method='bayesian'").fetchall()
    archive = read_experiment(path, identifier)
    receipt = read_receipt(path, identifier)
    assert receipt["passed"] and receipt["result_sha256"] == archive["result_sha256"]
    values, _ = archived_inputs(path, archive)
    values.setflags(write=False)
    archived = read(report)["stationarity"]
    verification = stationarity_references(values, archived, lambda: None)
    assert verification["passed"] and len(verification["references"]) == 10
    assert hashes == {item.name: digest(item) for item in files}
    return {"file_sha256": hashes, "cohort_sha256": archive["result"]["dataset"]["fingerprint"],
            "result_sha256": archive["result_sha256"], "receipt_sha256": receipt["verification_sha256"],
            "archived": archived, "verification": verification}


def array_fixture(values, seed, probability, limit):
    values.setflags(write=False)
    archived = chronological_diagnostics(values, 20, seed)["stationarity"]
    start = perf_counter()
    verified = stationarity_references(values, archived, lambda: None)
    elapsed = perf_counter() - start
    assert verified["passed"] and verified["adf"]["p"] == probability and verified["adf"]["p_limit"] == limit
    return {"observations": len(values), "seed": seed, "multiplier_sha256": state_digest(values.tolist()),
            "seconds": elapsed, "archived": archived, "verification": verified}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_revision")
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "--verify", args.source_revision + "^{commit}"],
                                       cwd=ROOT, text=True).strip()
    subprocess.run(["git", "diff", "--quiet", revision, "--", "n_crash", "tests", "chrome_extension"], cwd=ROOT, check=True)
    assert digest(PRIOR_AUDIT) == PRIOR_SHA256
    previous, historic = prior_desktop_archive(), preservation(RUN)
    capture_recheck = read(RUN / "final-live-preservation.json")
    assert capture_recheck["integrity"] == ["ok"] and capture_recheck["foreign_key_check"]
    assert all(row["preflight"] == row["preserved"] for row in capture_recheck["tables"].values())
    rounds = capture_recheck["tables"]["rounds"]
    assert rounds["preflight_completed"] == rounds["same_completed_evidence"] == 50_334
    historic["capture_recheck"] = capture_recheck
    large = array_fixture(np.exp(.75 + .06 * np.random.default_rng(811).normal(size=50_000)),
                          811, 0., "lower_response_surface_limit")
    explosive = .005 * 1.035**np.arange(128) + np.random.default_rng(117).normal(0., .0015, 128)
    upper = array_fixture(np.exp(.7 + explosive), 117, 1., "upper_response_surface_limit")
    baseline, full, focused = cases(BASELINE / "regression.xml"), cases(RUN / "complete.xml"), cases(RUN / "final-focused.xml")
    assert len(baseline) == 530 and len(full - baseline) == 8 and len(focused) == 34
    assert baseline <= full and focused <= full
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")

    fixtures = RUN / "verified-fixtures"
    names = ("stationary", "unit_root", "interpolated", "constant")
    paths = sorted(fixtures.glob("test_immutable_archived_statio*/archived.json"))
    positive = {name: sealed_fixture(path) for name, path in zip(names, paths, strict=True)}
    assert all(case["verification"]["passed"] for case in positive.values())
    assert [positive[name]["verification"]["kpss"]["p_limit"] for name in names[:3]] == [
        "p_at_least_table_limit", "p_at_most_table_limit", "interpolated"]
    assert positive["constant"]["verification"]["status"] == "constant_cohort"

    negative = {}
    for path in sorted(fixtures.glob("test_resealed_*/tampered-*.json")):
        name = path.stem.removeprefix("tampered-")
        case = sealed_fixture(path)
        failed, = (row["check"] for row in case["verification"]["references"] if not row["passed"])
        if name == "constant":
            assert failed == "Archived constant series has no ADF or KPSS estimates"
        else:
            method, field = name.split("-")
            label = {"score": "statistic", "lags": "selected lag", "p": "probability or limit"}[field]
            assert failed == f"Archived {method.upper()} {label}"
        control = "constant" if name == "constant" else "stationary"
        assert not case["verification"]["passed"] and case["cohort_sha256"] == positive[control]["cohort_sha256"]
        negative[name] = case
    assert len(negative) == 7

    desktop_dir = RUN / "desktop"
    desktop = read(desktop_dir / "desktop.json")
    assert len(desktop["screenshots"]) == len(desktop["compact_screenshots"]) == 15
    assert "Chronological ADF and KPSS include independent statistics, lags and probability checks" in desktop["checks"]
    desktop_report = read(desktop_dir / "scientific-fixture.json")
    assert desktop_report["stationarity_verification"]["passed"]
    DOCS.mkdir(parents=True, exist_ok=True)
    evidence = DOCS / "evidence.json"
    write_json(evidence, {"source_revision": revision, "consolidated_audit_sha256": PRIOR_SHA256,
                          "previous_packaged_archive": previous, "preservation": historic,
                          "fixtures": positive, "tamper_cases": negative, "large_fixture": large, "upper_limit_fixture": upper,
                          "tests": {"baseline_retained": len(baseline), "python": len(full), "javascript": 4,
                                    "focused": len(focused), "new": sorted(full - baseline),
                                    "junit_sha256": digest(RUN / "complete.xml")},
                          "desktop": {"checks": len(desktop["checks"]), "workspaces": len(desktop["screenshots"]),
                                      "report_sha256": digest(desktop_dir / "scientific-fixture.json"),
                                      "verification": desktop_report["stationarity_verification"]}})
    print(json.dumps({"evidence_sha256": digest(evidence), "observations": large["observations"],
                      "reference_seconds": large["seconds"], "desktop_checks": len(desktop["checks"]),
                      "python": len(full), "focused": len(focused), "new": sorted(full - baseline)}, indent=2))


if __name__ == "__main__":
    main()

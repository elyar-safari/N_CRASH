"""Publish a source audit addendum without revising the frozen release archive."""

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess

from n_crash.experiments import Configuration, read as read_experiment
from n_crash.model_provenance import state_digest
from n_crash.sequence_references import chronological_change_references
from n_crash.statistical_references import randomness_diagnostics_references
from n_crash.v4_verification import receipt as read_receipt
from n_crash.v4_visuals import archived_inputs
from scripts.audit_v4_logging_reference import cases, digest, read, write_json


ROOT = Path(__file__).resolve().parents[1]
PHASE = "v4-pacf-change-point-20261206"
RUN = ROOT / "build" / PHASE
DOCS = ROOT / "docs/verification" / PHASE
PRIOR = ROOT / "build/v4-statistical-completion-20261205"
PRIOR_AUDIT = ROOT / "N_CRASH_V4_STATISTICAL_COMPLETION_AUDIT.zip"
PRIOR_SHA256 = "27f4238ee067290828a00841a0bdb094d99337ee593aead3c9825de7cfb566af"


def current_results(prefix):
    path, = (RUN / "verified-fixtures").glob(f"{prefix}*/research.sqlite3")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT e.state,r.created,r.payload,r.digest,v.created,v.payload,v.digest
            FROM v4_experiments e JOIN v4_experiment_results r ON r.experiment=e.id
            JOIN v4_verifications v ON v.experiment=e.id WHERE e.method='randomness' ORDER BY e.created,e.id""").fetchall()
    evidence = []
    for state, created, payload, result_hash, verified, saved, receipt_hash in rows:
        result, receipt = json.loads(payload), json.loads(saved)
        assert state_digest([created, result]) == result_hash == receipt["result_sha256"]
        assert state_digest([verified, receipt]) == receipt_hash
        references = [row for row in receipt["references"] if row["check"].startswith(("Archived PACF", "Archived CUSUM"))]
        evidence.append({"state": state, "cohort_sha256": result["dataset"]["fingerprint"], "result_sha256": result_hash,
                         "verification_sha256": receipt_hash, "checks": receipt["checks"],
                         "diagnostics": receipt["randomness_diagnostic_checks"], "references": references})
    return evidence


def previous_desktop_archives():
    prior = PRIOR / "exact"
    path = prior / "packaged-acceptance-data/databases/capture.research-v4.sqlite3"
    wal = path.with_suffix(path.suffix + "-wal")
    files = tuple(item for item in (path, wal) if item.is_file())
    originals = {item.name: digest(item) for item in files}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT method,id FROM v4_experiments WHERE method IN ('randomness','bayesian')").fetchall()
    assert len(rows) == 2
    archives = dict(rows)
    random = read_experiment(path, archives["randomness"])
    original = read_receipt(path, archives["randomness"])
    saved = read(prior / "packaged-acceptance/randomness-verification.json")
    assert original == saved and random["result_sha256"] == original["result_sha256"]
    values, _ = archived_inputs(path, random)
    result = random["result"]
    settings = Configuration(**result["configuration"])
    diagnostic, _, pacf, change = randomness_diagnostics_references(values, result["calculation"]["findings"], settings, lambda: None)
    assert len(pacf) == 11 and len(change) == 5 and all(row["passed"] for row in (*pacf, *change))
    other = read_experiment(path, archives["bayesian"])
    values, _ = archived_inputs(path, other)
    config = other["result"]["configuration"]
    report_path = prior / "packaged-acceptance/scientific-fixture.json"
    chronological = chronological_change_references(values, read(report_path)["change_point"],
                                                     min(config["draws"], 199), config["seed"], lambda: None)
    assert len(chronological) == 4 and all(row["passed"] for row in chronological)
    assert {item.name: digest(item) for item in files} == originals
    return {"archive_bytes_sha256": originals, "result_sha256": random["result_sha256"],
            "original_verification_sha256": original["verification_sha256"], "diagnostics": diagnostic,
            "archived_references": [*pacf, *change], "chronological_report_sha256": digest(report_path),
            "chronological_references": chronological}


def preservation(run=RUN):
    history = read(run / "live-preservation.json")
    assert history["schema_version"] == 13 and history["integrity"] == ["ok"] and history["foreign_key_check"]
    assert all(row["preflight"] == row["preserved"] for row in history["tables"].values())
    rounds = history["tables"]["rounds"]
    assert rounds["preflight_completed"] == rounds["same_completed_evidence"]
    pages = read(run / "database-page-verification.json")
    for name in ("capture", "research", "probe"):
        assert pages[f"restored-{name}.sqlite3"]["bytes_after_header_identical"]
    for name in ("live_research", "legacy_probe"):
        assert pages[name]["integrity"] == pages[name]["foreign_keys"] == "ok"
        assert all(row["missing_prior_rows"] == 0 for row in pages[name]["tables"].values())
    bets = pages["live_betting_receipt_preservation"]
    assert bets["preflight_raw_betting_events"] == bets["same_raw_and_parsed_event_plus_receipt"] == 367_908
    shipped = read(PRIOR / "engineering-shortcut.json")
    for name in ("shortcut", "target", "production_shortcut", "production_target"):
        assert digest(Path(shipped[name])) == shipped[f"{name}_sha256"]
    return {"history": history, "database_pages": pages, "release_executable_sha256": shipped["target_sha256"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_revision", help="Source checkpoint used for the recorded verification")
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "--verify", args.source_revision + "^{commit}"],
                                       cwd=ROOT, text=True).strip()
    subprocess.run(["git", "diff", "--quiet", revision, "--", "n_crash", "tests", "chrome_extension"], cwd=ROOT, check=True)
    assert digest(PRIOR_AUDIT) == PRIOR_SHA256
    baseline, full, focused = cases(PRIOR / "regression.xml"), cases(RUN / "regression.xml"), cases(RUN / "final-focused.xml")
    assert len(baseline) == 524 and len(full) == 530 and len(focused) == 33 and baseline <= full and focused <= full
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")
    positive, = current_results("test_immutable_shift_archive_v")
    assert positive["state"] == "verified" and all(positive["checks"].values()) and len(positive["references"]) == 16
    negative = current_results("test_resealed_sequence_diagnos")
    failures = {"Archived PACF lag 10", "Archived CUSUM boundary index", "Archived CUSUM scaled score",
                "Archived CUSUM permutation probability"}
    assert len(negative) == len(failures)
    for case in negative:
        assert case["state"] == "rejected" and case["cohort_sha256"] == positive["cohort_sha256"]
        assert case["checks"]["reproduced_calculation"] and not case["checks"]["independent_references"]
        failed, = (row["check"] for row in case["references"] if not row["passed"])
        failures.remove(failed)
    original, historic = previous_desktop_archives(), preservation()
    desktop_path = RUN / "desktop"
    desktop = read(desktop_path / "desktop.json")
    assert len(desktop["screenshots"]) == len(desktop["compact_screenshots"]) == 15
    assert "Scientific Verification checked archived PACF and CUSUM" in desktop["checks"]
    assert "Chronological CUSUM includes an independent boundary, score and permutation check" in desktop["checks"]
    native = read(desktop_path / "randomness-verification.json")
    assert native["verification_sha256"] and native["checks"]["archived_pacf"] and native["checks"]["archived_change_point"]
    view = read(desktop_path / "scientific-fixture.json")["change_point_verification"]
    assert view["passed"] and len(view["references"]) == 4
    limits = read(RUN / "supported-limit.json")
    assert limits["observations"] == 50_000 and limits["draws"] == 1999 and limits["checked"] == 30

    DOCS.mkdir(parents=True, exist_ok=True)
    write_json(DOCS / "evidence.json", {"source_revision": revision, "previous_audit_sha256": PRIOR_SHA256,
               "positive": positive, "tamper_cases": negative, "previous_desktop_archives": original,
               "supported_limit_fixture": limits,
               "preservation": historic, "tests": {"baseline_retained": len(baseline), "python": len(full), "javascript": 4,
               "focused": len(focused), "new": sorted(full - baseline), "junit_sha256": digest(RUN / "regression.xml")},
               "desktop": {"checks": len(desktop["checks"]), "fixture_receipt_sha256": native["verification_sha256"],
                            "source_desktop_sha256": digest(desktop_path / "desktop.json"), "chronological": view}})
    rounds = historic["history"]["tables"]["rounds"]
    change = positive["diagnostics"]["change_point"]
    (DOCS / "PACF_CHANGE_POINT_VERIFICATION.md").write_text(f"""# V4 PACF and change-point verification

This source addendum records checkpoint `{revision}`. The previously accepted Windows package and its consolidated audit retain their recorded hashes.

## Independent diagnostics

The PACF reference uses compensated lagged products and the Levinson–Durbin recursion for ten biased-autocovariance Yule–Walker coefficients. The production archive obtains the coefficients through least squares. Constant cohorts carry an explicit status. A uniform binary64 centering residual in a legacy constant archive is checked as a numerical artifact. [Statsmodels Yule–Walker and Levinson–Durbin convention](https://www.statsmodels.org/stable/generated/statsmodels.tsa.stattools.pacf.html).

The archived randomness CUSUM uses an independent scalar cumulative scan, preserves the first maximum and the archived zero-based index, and checks cohort length, scaled score and add-one permutation probability. It preserves the ordered seed stream consumed by the preceding mutual-information test and the archived centering convention for tied permutation scores. The separate Chronological Diagnostics view checks its trimmed one-based boundary, standardized score, draws and probability. Its null still requires exchangeable observations. The selected boundary remains retrospective.

## Immutable fixtures and tamper rejection

The known shifted cohort matched a boundary after round {change['candidate_index'] + 1} with a scaled score of {change['scaled_score']:.8g} and a probability of {change['global_permutation_p']:.8g}. Hand checks cover AR(1) and a two-lag numerical example. Fixtures also cover ties, an interior seeded tail and constant cohorts. Four results were resealed with modified PACF, CUSUM boundary, score or probability. Ordinary replay was held equal to each altered archive. The independent reference rejected all four.

An immutable heavy-tailed fixture at the supported 50,000-observation and 1,999-draw limits passed 30 serial and change-point comparisons. The independent diagnostic calculation completed in {limits['reference_seconds']:.2f} seconds on the test host.

The preceding packaged randomness archive passed all 16 new checks in read-only replay. Its earlier receipt and database content hashes were preserved. The packaged Chronological Diagnostics output also passed all four new comparisons against its original cohort.

## Regression and preservation

All {len(full)} browser-enabled Python tests passed, retaining all {len(baseline)} baseline identities. The {len(focused)} focused Python checks and four JavaScript tests passed. The Windows source desktop passed {len(desktop['checks'])} checks across 15 workspaces and exercised both diagnostic routes on disposable data. Packaged acceptance remains attached to the earlier exact candidate.

Read-only SQLite checks preserved {rounds['preflight']:,} baseline rounds, {rounds['preflight_completed']:,} completed rounds and 367,908 raw and parsed betting observations with available receipts. SQLite integrity, foreign keys, archived research and legacy tables, and restored pages passed. The active engineering release and production shortcuts matched their earlier fingerprints. Original coverage remains 882/918 verified, and mathematical extension coverage remains 18/23.

Machine-readable checks are in [evidence.json](evidence.json).
""", encoding="utf-8")
    print(f"{DOCS / 'PACF_CHANGE_POINT_VERIFICATION.md'}\nEvidence SHA-256 {digest(DOCS / 'evidence.json')}")


if __name__ == "__main__":
    main()

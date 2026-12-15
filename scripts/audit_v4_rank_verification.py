"""Publish source verification for the archived chronological rank tests."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.datasets import load_dataset
from n_crash.experiments import read as read_experiment
from n_crash.model_provenance import state_digest
from n_crash.numerical_references import rank_references
from n_crash.v4_verification import receipt as read_receipt
from scripts.audit_v4_distribution_fits import preservation
from scripts.audit_v4_logging_reference import cases, digest, read, write_json


ROOT = Path(__file__).resolve().parents[1]
PHASE = "v4-rank-verification-20261205"
RUN = ROOT / "build" / PHASE
REPORT = ROOT / "docs/verification" / PHASE / "RANK_TEST_VERIFICATION.md"
ARCHIVE = ROOT / "N_CRASH_V4_RANK_VERIFICATION_AUDIT.zip"
PRIOR = ROOT / "build/v4-distribution-fits-20261205"
PRIOR_AUDIT = ROOT / "N_CRASH_V4_DISTRIBUTION_FIT_AUDIT.zip"
PRIOR_SHA256 = "6ccb59908c20c51a74fe9418ab252c4b5d709ecb50d5eca66c902e106e08bafc"
TEST_NAMES = ("Mann–Whitney", "Kruskal–Wallis")


def archived_ranks(result):
    comparisons = result["calculation"]["findings"]["chronological_comparisons"]
    return {name: comparisons[name] for name in TEST_NAMES if name in comparisons}


def fixture_receipts(prefix):
    path, = (RUN / "evidence-fixtures").glob(f"{prefix}*/research.sqlite3")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT e.state,r.created,r.payload,r.digest,v.created,v.payload,v.digest
            FROM v4_experiments e JOIN v4_experiment_results r ON r.experiment=e.id
            JOIN v4_verifications v ON v.experiment=e.id
            WHERE e.method='distribution' ORDER BY e.created,e.id""").fetchall()
    receipts = []
    for state, created, payload, result_hash, verified, verification, verification_hash in rows:
        result, receipt = json.loads(payload), json.loads(verification)
        assert state_digest([created, result]) == result_hash == receipt["result_sha256"]
        assert state_digest([verified, receipt]) == verification_hash
        references = [row for row in receipt["references"] if row["check"].startswith(TEST_NAMES)
                      or row["check"] == "Archived rank-test availability"]
        receipts.append({"state": state, "dataset_sha256": result["dataset"]["fingerprint"],
                         "result_sha256": result_hash, "verification_sha256": verification_hash,
                         "archived_ranks": archived_ranks(result), "reference_ranks": receipt["distribution_rank_checks"],
                         "checks": receipt["checks"], "references": references})
    return receipts


def previous_rank_evidence():
    prior_path, = (PRIOR / "evidence-fixtures").glob("test_historical_spectral_and_d[0-9]/research.sqlite3")
    database_hash = digest(prior_path)
    with ZipFile(PRIOR_AUDIT) as archive:
        published = json.loads(archive.read("evidence/fitted-distributions.json"))["historical"]
    with closing(sqlite3.connect(prior_path.as_uri() + "?mode=ro", uri=True)) as db:
        (identifier, cohort), = db.execute("SELECT id,dataset FROM v4_experiments WHERE method='distribution'")
    original = read_experiment(prior_path, identifier)
    receipt = read_receipt(prior_path, identifier)
    assert original["result_sha256"] == published["result_sha256"]
    assert receipt["verification_sha256"] == published["verification_sha256"]
    manifest, frozen = load_dataset(prior_path, cohort)
    assert manifest["fingerprint"] == published["cohort_sha256"]
    statistics = archived_ranks(original["result"])
    reference, checks = rank_references([item.multiplier for item in frozen], statistics, lambda: None)
    assert len(checks) == 6 and all(row["passed"] for row in checks)
    assert digest(prior_path) == database_hash
    return {"dataset_sha256": manifest["fingerprint"], "database_sha256": database_hash,
            "result_sha256": original["result_sha256"], "original_verification_sha256": receipt["verification_sha256"],
            "archived_ranks": statistics, "reference_ranks": reference, "references": checks}


def evidence():
    historical, = fixture_receipts("test_historical_spectral_and_d")
    exact, = fixture_receipts("test_rank_reference_exact_unti")
    constant, = fixture_receipts("test_constant_distribution_arc")
    rejected = fixture_receipts("test_rank_archive_rejects_rese")
    for record in (historical, exact, constant):
        assert record["state"] == "verified" and all(record["checks"].values())
        assert all(row["passed"] for row in record["references"])
    assert len(historical["references"]) == len(exact["references"]) == 6
    assert historical["reference_ranks"]["tie_groups"] > 0
    assert exact["reference_ranks"]["mann_whitney"]["p_method"] == "exact rank allocations"
    assert constant["reference_ranks"]["status"] == "constant_cohort" and len(constant["references"]) == 1
    expected_failures = {"Mann–Whitney first-half U", "Mann–Whitney two-sided p-value",
                         "Kruskal–Wallis tie-corrected H", "Kruskal–Wallis p-value"}
    assert len(rejected) == len(expected_failures)
    assert len({case["dataset_sha256"] for case in rejected}) == 1
    for case in rejected:
        assert case["state"] == "rejected"
        assert {name for name, passed in case["checks"].items() if not passed} == {
            "independent_references", "distribution_rank_references"}
        failed, = (row["check"] for row in case["references"] if not row["passed"])
        expected_failures.remove(failed)
    return {"historical": historical, "small_untied": exact, "constant": constant, "resealed_rejections": rejected,
            "previous_phase_archive": previous_rank_evidence()}


def report(revision, counts, historical, tables, betting, sweep):
    baseline, full, focused = counts
    mann, kw = historical["mann_whitney"], historical["kruskal_wallis"]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(f"""# Independent verification of archived rank tests

Source checkpoint `{revision}` adds six independent checks for the archived Mann–Whitney and Kruskal–Wallis tests. The historical fixture contains {historical['observations']:,} observations and {historical['tie_groups']:,} tied-value groups. It passed all six checks.

## Chronological statistics and ties

- The reference keeps the original two-half and four-quarter splits, including extra observations in earlier groups on uneven splits. It pools the observed values and assigns tied values their mean rank. Twice each rank is stored as an integer during reconstruction.
- Mann–Whitney reports U for the first chronological half and the matching signed rank-biserial effect. For the normal approximation, the reference applies the tie-adjusted variance and half-unit continuity correction. For the small untied branch, it counts the exact allocations of pooled ranks.
- Kruskal–Wallis computes uncorrected H from centered group rank sums and divides it by `C = 1 − Σ(t³ − t)/(N³ − N)`. Its independent probability uses the three-degree-of-freedom chi-square tail. The absolute comparison tolerance divides a bound for subtraction rounding by the same correction factor. [Mann–Whitney convention](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.mannwhitneyu.html) · [Kruskal–Wallis convention](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.kruskal.html) · [NIST rank test formulation](https://itl.nist.gov/div898/handbook/prc/section4/prc41.htm).

| Historical reference | Value |
| --- | ---: |
| Pooled tie correction | {historical['tie_correction']:.10g} |
| Mann–Whitney first-half U | {mann['statistic']:.1f} |
| Mann–Whitney signed rank-biserial | {mann['rank_biserial']:.10g} |
| Mann–Whitney two-sided p | {mann['p']:.10g} |
| Kruskal–Wallis uncorrected H | {kw['uncorrected_h']:.10g} |
| Kruskal–Wallis tie-corrected H | {kw['statistic']:.10g} |
| Kruskal–Wallis p | {kw['p']:.10g} |

The hand-calculated tied fixture, the 17-observation untied archive and the constant archive passed. The supplemental sweep passed {sum(row['checks_passed'] for row in sweep.values())} checks across {len(sweep)} immutable cohorts, including two 50,000-observation cases. The previously published Phase 52 result also passed read-only reconstruction. Its database bytes, archived result digest and original verification receipt were preserved.

## Tamper rejection

Four disposable results were resealed with a changed U, a Mann–Whitney p-value without tie correction, an uncorrected Kruskal–Wallis H, or an altered Kruskal–Wallis p-value. Ordinary replay was held equal to each resealed payload. Cohort identity, the exclusive cutoff, checksum and replay all passed. The independent receipt identified the changed field and rejected every result.

## Regression and preservation

The browser-enabled source regression passed {full} Python tests, retaining all {baseline} baseline identities. All {focused} focused checks and four JavaScript tests passed. Read-only comparisons matched {tables['rounds']['preflight']:,} baseline round identities and {betting:,} raw and parsed betting observations with available receipts. Research and legacy tables retained their baseline rows, and SQLite integrity and foreign-key checks passed. The earlier candidate, rollback executable and both shortcuts match their audited fingerprints.

Original coverage remains 882/918 verified, with 35 partial and one blocked. Extension coverage remains 18/23. V4-12-032, V4-24-001 and V4-54-009 retain their partial status. The p-value references check computation on archived chronological groups. Statistical interpretation still requires the declared sampling assumptions. Source verification applies to this checkpoint. Packaged acceptance applies to the existing Windows candidate.
""", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_revision", help="Git checkpoint used for the new regression")
    revision = subprocess.check_output(["git", "rev-parse", "--verify", parser.parse_args().source_revision + "^{commit}"],
                                       cwd=ROOT, text=True).strip()
    subprocess.run(["git", "diff", "--quiet", revision, "--", "n_crash", "tests", "chrome_extension"],
                   cwd=ROOT, check=True)
    assert digest(PRIOR_AUDIT) == PRIOR_SHA256
    old, new, focused = cases(PRIOR / "regression.xml"), cases(RUN / "regression.xml"), cases(RUN / "evidence-tests.xml")
    assert len(old) == 517 and len(new) == 520 and len(focused) == 34 and old <= new and focused <= new
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")
    fixtures = evidence()
    tables, betting = preservation(RUN)
    sweep = read(RUN / "rank-sweep.json")
    assert len(sweep) == 7 and all(case["checks_passed"] == 6 for case in sweep.values())
    report(revision, (len(old), len(new), len(focused)), fixtures["historical"]["reference_ranks"], tables, betting, sweep)
    with TemporaryDirectory(dir=RUN, prefix="rank-audit-") as directory:
        stage = Path(directory)
        ranks = stage / "rank-references.json"
        write_json(ranks, fixtures)
        tests = stage / "regression-identities.json"
        write_json(tests, {"previous_audit_sha256": PRIOR_SHA256, "source_revision": revision,
                           "preserved_python_identities": len(old), "passed_python": len(new), "passed_javascript": 4,
                           "added": sorted(new - old), "focused": sorted(focused),
                           "regression_junit_sha256": digest(RUN / "regression.xml")})
        files = {REPORT.name: REPORT, "V4_PROGRESS.md": ROOT / "V4_PROGRESS.md", f"evidence/{ranks.name}": ranks,
                 f"evidence/{tests.name}": tests}
        for name in ("rank-sweep.json", "live-preservation.json", "database-page-verification.json"):
            files[f"evidence/{name}"] = RUN / name
        hashes = {name: digest(path) for name, path in files.items()}
        manifest = stage / "FILE_SHA256.json"
        write_json(manifest, hashes)
        candidate = stage / ARCHIVE.name
        with ZipFile(candidate, "x", compression=ZIP_DEFLATED) as archive:
            for name, path in files.items():
                archive.write(path, name)
            archive.write(manifest, manifest.name)
        with ZipFile(candidate) as archive:
            assert archive.testzip() is None and set(archive.namelist()) == {*hashes, manifest.name}
            assert all(sha256(archive.read(name)).hexdigest() == checksum for name, checksum in hashes.items())
        candidate.replace(ARCHIVE)
    print(f"{ARCHIVE.name} {digest(ARCHIVE)}")


if __name__ == "__main__":
    main()

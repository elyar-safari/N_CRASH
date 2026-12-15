"""Publish the source audit for independent fixed-location distribution fits."""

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
from n_crash.v4_diagnostics import distribution_fit_checks
from n_crash.v4_verification import receipt as read_receipt
from scripts.audit_v4_logging_reference import cases, digest, read, write_json


ROOT = Path(__file__).resolve().parents[1]
PHASE = "v4-distribution-fits-20261205"
RUN = ROOT / "build" / PHASE
REPORT = ROOT / "docs/verification" / PHASE / "DISTRIBUTION_FIT_VERIFICATION.md"
ARCHIVE = ROOT / "N_CRASH_V4_DISTRIBUTION_FIT_AUDIT.zip"
PRIOR = ROOT / "build/v4-logging-reference-20261205"
PRIOR_AUDIT = ROOT / "N_CRASH_V4_LOGGING_NUMERICAL_AUDIT.zip"
PRIOR_SHA256 = "31778c7a95eed5f09b458816971ea95ab5bf78c2ea3cae1e66b6f56e0e944587"


def fixture_receipts(prefix):
    fixture, = (RUN / "evidence-fixtures").glob(f"{prefix}*/research.sqlite3")
    with closing(sqlite3.connect(fixture.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT e.state,r.created,r.payload,r.digest,v.created,v.payload,v.digest
            FROM v4_experiments e JOIN v4_experiment_results r ON r.experiment=e.id
            JOIN v4_verifications v ON v.experiment=e.id
            WHERE e.method='distribution' ORDER BY e.created,e.id""").fetchall()
    receipts = []
    for state, created, payload, result_hash, verified, verification, verification_hash in rows:
        result, receipt = json.loads(payload), json.loads(verification)
        assert state_digest([created, result]) == result_hash == receipt["result_sha256"]
        assert state_digest([verified, receipt]) == verification_hash
        receipts.append({"state": state, "cohort_sha256": result["dataset"]["fingerprint"],
                         "observations": result["calculation"]["sample_size"],
                         "result_sha256": result_hash, "verification_sha256": verification_hash,
                         "archived_fits": result["calculation"]["findings"]["fits"],
                         "reference_fits": receipt["distribution_fit_checks"], "checks": receipt["checks"],
                         "references": receipt["references"]})
    return receipts


def historical_evidence():
    positive, = fixture_receipts("test_historical_spectral_and_d")
    constant, = fixture_receipts("test_constant_distribution_arc")
    rejected = fixture_receipts("test_distribution_fit_archive_")
    assert positive["state"] == constant["state"] == "verified"
    assert all(positive["checks"].values()) and all(constant["checks"].values())
    assert not constant["archived_fits"] and not constant["reference_fits"]
    failed_refs = {"lognormal shape", "exponential KS distance", "pareto AIC", "pareto AIC is finite"}
    assert len(rejected) == len(failed_refs)
    for case in rejected:
        assert case["state"] == "rejected" and case["cohort_sha256"] == positive["cohort_sha256"]
        assert {name for name, value in case["checks"].items() if not value} == {
            "distribution_fit_references", "independent_references"}
        failed, = (row["check"] for row in case["references"] if not row["passed"])
        failed_refs.remove(failed)
    assert len(positive["references"]) == 31
    return {"historical": positive, "constant": constant, "resealed_rejections": rejected,
            "previous_phase_archive": previous_archived_fit()}


def previous_archived_fit():
    path, = (PRIOR / "evidence-fixtures").glob("test_historical_spectral_and_d[0-9]/research.sqlite3")
    database_hash = digest(path)
    with ZipFile(PRIOR_AUDIT) as archive:
        published = json.loads(archive.read("evidence/numerical-references.json"))["distribution"]
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        (identifier, cohort), = db.execute("SELECT id,dataset FROM v4_experiments WHERE method='distribution'")
    archive = read_experiment(path, identifier)
    receipt = read_receipt(path, identifier)
    assert archive["result_sha256"] == published["result_sha256"]
    assert receipt["verification_sha256"] == published["verification_sha256"]
    assert cohort == published["immutable_cohort"]
    manifest, observations = load_dataset(path, cohort)
    result = archive["result"]
    references, checks = distribution_fit_checks(result["calculation"], [row.multiplier for row in observations],
                                                 result["configuration"]["seed"], lambda: None)
    assert len(checks) == 15 and all(check["passed"] for check in checks)
    assert all(record["goodness_of_fit"] == receipt["distribution_fit_checks"][name]["goodness_of_fit"]
               for name, record in references.items())
    assert digest(path) == database_hash
    return {"cohort_sha256": manifest["fingerprint"], "database_sha256": database_hash,
            "result_sha256": archive["result_sha256"], "original_verification_sha256": receipt["verification_sha256"],
            "reference_fits": references, "checks": checks}


def preservation(run=RUN):
    live = read(run / "live-preservation.json")
    assert live["schema_version"] == 13 and live["integrity"] == ["ok"] and live["foreign_key_check"]
    tables = live["tables"]
    assert all(row["preflight"] == row["preserved"] for row in tables.values())
    assert tables["rounds"]["preflight_completed"] == tables["rounds"]["same_completed_evidence"]
    pages = read(run / "database-page-verification.json")
    for name in ("restored-capture.sqlite3", "restored-research.sqlite3", "restored-probe.sqlite3"):
        assert pages[name]["bytes_after_header_identical"]
    for name in ("live_research", "legacy_probe"):
        assert pages[name]["integrity"] == pages[name]["foreign_keys"] == "ok"
        assert all(row["missing_prior_rows"] == 0 for row in pages[name]["tables"].values())
    betting = pages["live_betting_receipt_preservation"]
    assert betting["preflight_raw_betting_events"] == betting["same_raw_and_parsed_event_plus_receipt"]
    previous_release = read(ROOT / "build/v4-stable-candidate-20261205/engineering-shortcut.json")
    for asset in ("shortcut", "target", "production_shortcut", "production_target"):
        assert digest(Path(previous_release[asset])) == previous_release[f"{asset}_sha256"]
    return tables, betting["preflight_raw_betting_events"]


def report(revision, counts, evidence, tables, betting, sweep):
    baseline, full, focused = counts
    historical = evidence["historical"]
    examples = historical["reference_fits"]
    table = ["| Family | Fitted parameters in archive order | KS distance | Log-likelihood | AIC |",
             "| --- | --- | ---: | ---: | ---: |"]
    for name, fit in examples.items():
        parameters = ", ".join(f"{value:.7g}" for value in fit["reference_parameters"])
        table.append(f"| {name.capitalize()} | {parameters} | {fit['ks_distance']:.8f} | "
                     f"{fit['log_likelihood']:.8f} | {fit['aic']:.8f} |")
    table_text = "\n".join(table)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(f"""# Independent fixed-location distribution verification

Source checkpoint `{revision}` extends Scientific Verification. The frozen historical fixture has {historical['observations']:,} observations and passed all {len(historical['references'])} distribution checks, including 15 fit-specific checks. Its calculation digest and frozen dataset remained intact.

The previously published Phase 51 fixture also passed all 15 new fit checks in a read-only reconstruction. Its bootstrap results matched the earlier receipt. Its database bytes, published result digest and original verification receipt remained intact. Experiments with an existing verification receipt retain that version of their evidence.

## References

- Lognormal uses the geometric mean and the population standard deviation of logged inputs. Its reference CDF uses the complementary error function.
- Exponential uses the arithmetic mean as scale. Type I Pareto uses the sample minimum as its fitted lower support and the reciprocal of the mean log excess as shape. Both CDFs evaluate the survival complement directly.
- The two-sided KS distance uses the empirical rank immediately before and after each jump, including tied values. Likelihood sums are evaluated in the log domain. AIC uses `2k − 2 log L`, counting one estimated parameter for exponential and two for lognormal and Pareto. Location remains fixed at zero. [NIST lognormal](https://itl.nist.gov/div898/handbook/eda/section3/eda3669.htm) · [NIST exponential](https://itl.nist.gov/div898/handbook/eda/section3/eda3667.htm) · [Pareto Type I](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.pareto.html) · [KS statistic](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.kstest.html) · [Akaike’s original definition](https://ieeexplore.ieee.org/abstract/document/1100705/).

{table_text}

The constant-cohort fixture verified explicit absence of fits and AIC. The supplemental sweep passed {sum(row['checks_passed'] for row in sweep.values())} fit checks across four immutable cohorts covering tied observations, negative AIC on tightly concentrated data, supported range endpoints, and the bootstrap size bound. Recorded bootstrap probabilities remain conditional on the fixed-location IID model and a continuous sample. KS and AIC describe the archived cohort.

## Tamper rejection

Four separate disposable archived results were resealed with a changed lognormal shape, exponential KS distance, Pareto AIC, or a replacement of finite Pareto AIC by null. The ordinary replay was made to return the resealed payload. Archive checksum, matching replay, cohort identity and the exclusive development cutoff all passed. Each independent reference identified its changed field and the verifier rejected all four results.

## Regression and preservation

The browser-enabled source regression passed all {full} Python tests and retained all {baseline} previous test identities. All {focused} focused tests and four JavaScript tests passed. Read-only checks matched all {tables['rounds']['preflight']:,} baseline rounds and {betting:,} raw and parsed betting observations with available receipts. Research and legacy tables retained the recorded rows. All three restored snapshots matched their backup pages beyond the SQLite headers. Production databases passed SQLite integrity and foreign-key checks.

Original coverage remains 882/918 verified, with 35 partial and one blocked. Extension coverage remains 18/23. This evidence advances V4-12-032, V4-24-001 and V4-54-009. Broader mathematical-family coverage remains partial. The earlier Windows executables and shortcuts match their audited fingerprints. Packaged acceptance belongs to the earlier Windows candidate.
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
    assert len(old) == 514 and len(new) == 517 and len(focused) == 31 and old <= new and focused <= new
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")
    evidence = historical_evidence()
    tables, betting = preservation()
    sweep = read(RUN / "numerical-sweep.json")
    assert len(sweep) == 4 and all(row["checks_passed"] == 15 for row in sweep.values())
    report(revision, (len(old), len(new), len(focused)), evidence, tables, betting, sweep)
    with TemporaryDirectory(dir=RUN, prefix="distribution-audit-") as temporary:
        stage = Path(temporary)
        fit_data = stage / "fitted-distributions.json"
        write_json(fit_data, evidence)
        tests = stage / "regression-identities.json"
        write_json(tests, {"previous_audit_sha256": PRIOR_SHA256, "source_revision": revision,
                           "preserved_python_identities": len(old), "passed_python": len(new), "passed_javascript": 4,
                           "added": sorted(new - old), "focused": sorted(focused),
                           "regression_junit_sha256": digest(RUN / "regression.xml")})
        files = {REPORT.name: REPORT, "V4_PROGRESS.md": ROOT / "V4_PROGRESS.md", f"evidence/{fit_data.name}": fit_data,
                 f"evidence/{tests.name}": tests}
        for name in ("numerical-sweep.json", "live-preservation.json", "database-page-verification.json"):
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

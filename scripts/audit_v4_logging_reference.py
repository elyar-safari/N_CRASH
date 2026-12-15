"""Publish source-scoped V4 logging and independent numerical verification evidence."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from n_crash.model_provenance import state_digest


ROOT = Path(__file__).resolve().parents[1]
NAME = "v4-logging-reference-20261205"
RUN = ROOT / "build" / NAME
DOCS = ROOT / "docs/verification" / NAME
BASELINE = ROOT / "docs/verification/v4-stable-candidate-20261205"
BASELINE_RUN = ROOT / "build/v4-stable-candidate-20261205"
ARCHIVE = ROOT / "N_CRASH_V4_LOGGING_NUMERICAL_AUDIT.zip"
BASELINE_AUDIT = ROOT / "N_CRASH_V4_STABLE_RELEASE_CANDIDATE_AUDIT.zip"
CANDIDATE = ROOT / ("dist-research-v4-stable-candidate-20261205/N_CRASH_RESEARCH_STUDIO_V4/"
                    "N_CRASH_RESEARCH_STUDIO_V4.exe")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def markdown(name, body):
    (DOCS / name).write_text(body.strip() + "\n", encoding="utf-8")


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(name, records):
    with (DOCS / name).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, records[0].keys())
        writer.writeheader()
        writer.writerows(records)


def cases(path):
    entries = ET.parse(path).findall(".//testcase")
    assert all(row.find(tag) is None for row in entries for tag in ("skipped", "error", "failure")), path
    unique = {f"{row.attrib['classname']}::{row.attrib['name']}" for row in entries}
    assert len(unique) == len(entries)
    return unique


def numerical_evidence():
    path, = (RUN / "evidence-fixtures").glob("test_historical_spectral_and_d[0-9]/research.sqlite3")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""SELECT e.method,e.dataset,r.created,r.payload,r.digest,v.created,v.payload,v.digest
            FROM v4_experiments e JOIN v4_experiment_results r ON r.experiment=e.id
            JOIN v4_verifications v ON v.experiment=e.id WHERE e.state='verified' ORDER BY e.method""").fetchall()
    assert len(rows) == 2 and rows[0][1] == rows[1][1]
    evidence = {}
    for method, cohort, calculated, archived, result_hash, verified, payload, verification_hash in rows:
        calculation, result = json.loads(archived), json.loads(payload)
        assert state_digest([calculated, calculation]) == result_hash
        assert state_digest([verified, result]) == verification_hash
        assert result["passed"] and result["result_sha256"] == result_hash
        evidence[method] = {"immutable_cohort": cohort, "result_sha256": result_hash, "verification_sha256": verification_hash,
                            "checks": result["checks"], "references": result["references"]}
    assert all(item["passed"] for record in evidence.values() for item in record["references"])
    return evidence


def requirements():
    matrix = csv_rows(BASELINE / "REQUIREMENT_TRACEABILITY_MATRIX.csv")
    remaining = csv_rows(BASELINE / "REMAINING_REQUIREMENTS_CLASSIFICATION.csv")
    assert Counter(row["status"] for row in matrix)["Verified"] == 881
    close = "V4-40-007"
    numerical = {"V4-12-032", "V4-24-001", "V4-54-009"}
    for row in matrix:
        if row["id"] == close:
            row.update(status="Verified", verification_evidence="LOGGING_BOUNDARY_VERIFICATION.md", known_limitations="",
                       source_files="n_crash/diagnostics.py; n_crash/browser.py; n_crash/experiments.py; n_crash/embedded_engine.py; n_crash/ai_assistant.py",
                       test_references="tests/test_v4_logging_boundaries.py; tests/test_v4_ai.py; tests/test_embedded_browser.py; tests/test_v4_stabilization.py")
        elif row["id"] in numerical:
            row["verification_evidence"] += "; MATHEMATICAL_PRECISION_REPORT.md"
            row["test_references"] += "; tests/test_v4_numerical_references.py"
    for row in remaining:
        row["baseline_status"] = row["current_status"]
        if row["id"] == close:
            row.update(current_status="Verified", remaining_acceptance="",
                       new_evidence="Application-owned diagnostics exercised across the logged boundaries with synthetic canaries.")
        elif row["id"] in numerical:
            row["new_evidence"] += " Spectral and descriptive distribution references now check frozen archived inputs."
    counts = Counter(row["status"] for row in matrix)
    assert (counts["Verified"], counts["Partially implemented"], counts["Blocked"]) == (882, 35, 1)
    write_csv("REQUIREMENT_TRACEABILITY_MATRIX.csv", matrix)
    write_csv("REMAINING_REQUIREMENTS_CLASSIFICATION.csv", remaining)
    shutil.copyfile(BASELINE / "EXTENSION_REQUIREMENTS_MATRIX.csv", DOCS / "EXTENSION_REQUIREMENTS_MATRIX.csv")
    return counts


def reports(checks, revision, old, new, focused, history, databases):
    markdown("CURRENT_PROJECT_STATUS.md", f"""
# V4 logging and numerical verification

Source checkpoint {revision} closes V4-40-007 for the application-owned diagnostic routes. Original coverage is **882/918 verified** with 35 partial and one blocked. Extension coverage remains 18/23.

Independent verification now evaluates archived distribution statistics and regular and irregular spectra against frozen cohorts. Existing fit records and the previous verified Windows candidate retain their identities. The new checks are source-verified.
""")
    markdown("LOGGING_BOUNDARY_VERIFICATION.md", """
# Application logging boundaries

| Boundary | Disposable evidence |
| --- | --- |
| Collector and SQLite recovery | The actual collector batch writer encountered a locked disposable database, retried and recorded its recovery using an allowlisted message. Script path/query and browser attachment canaries stayed out of capture diagnostics. |
| Chrome relay and capture status | The loopback relay request error emitted a fixed status without stderr traceback. An overflow receipt ignored the injected detail. The capture worker published only a fixed failure code and text. The browser-enabled regression exercised the authenticated relay with separate test profiles. |
| Worker lifecycle and history | The actual queue rejected a private callback message, published a typed SQLite failure, and recovered an expired lease. Legacy failed-row and event text were withheld on read, while known diagnostics and original rows remained intact. The Windows memory test exercised a real spawned worker and lease recovery. |
| Renderer and console | Renderer failure uses an enumerated code. The loopback Chromium regression showed a safe console category and withheld URL path, query and message text before and after renderer recovery. |
| Inference | Existing injectable and loopback tests verified explicit remote authorization, transport failures, credential redaction and protocol handling without contacting an external model. |
| Exports and database failures | Existing fixtures verified write failure cleanup, competing destinations, stable SQLite lock messages and successful retry. |
| Worker startup and application audit failure | A failing worker startup emitted a stable code without a private path or exception payload. Audit failure files use categorized failures and application module locations. |
| Reliability telemetry | An unrecognized collector state was projected to a fixed value. A publisher failure emitted a fixed warning without its injected path. |

Scope covers diagnostic persistence, local status presentation, worker events and reportable application-owned logs. Retained historical research inputs, archived raw observations and explicitly authorized exports continue under their separate policies. No historical diagnostic row was edited by the application changes.
""")
    numbers = {method: len(value["references"]) for method, value in checks.items()}
    markdown("MATHEMATICAL_PRECISION_REPORT.md", f"""
# Independent checks of archived calculations

The Scientific Verification receipt checks the original frozen inputs and archived outputs. The historical fixture supplied {numbers['spectral']} spectral references and {numbers['distribution']} distribution references. The calculation and frozen historical input digests remained unchanged. A deliberately resealed disposable spectrum with a changed Hann coefficient independently failed verification.

- The round-index reference uses direct sine and cosine sums over the centered log series. It independently applies periodic Hann and rectangular weights, one-sided density scaling and the DC/Nyquist exceptions. For small complete spectra it independently checks the strongest nonzero bin. Larger spectra use deterministic bin samples, including the archived peak.
- The irregular wall-clock reference checks gap statistics and the frequency grid, then measures the explained energy of orthogonalized sine and cosine fits. It samples the archived grid and excludes numerically degenerate projections. The checks cover constant series and availability without timestamps.
- The distribution reference verifies the frozen cohort mean, sample standard deviation, median, MAD, interpolated quantiles, empirical CDF and the upper-tail count and Pareto index. The existing fit and replay verification remains active.

The supplemental sweep passed 1,132 comparisons across 21 immutable arrays of 32 to 2,049 observations. It included constant values, seeded heavy tails and discrete ties with positive irregular time intervals.

Spectral power uses absolute and relative tolerances suited to the two estimators. The receipt records each applied tolerance. Broader cross-family precision and optimizer criteria retain their matrix status. [SciPy periodogram contract](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.periodogram.html) · [SciPy Lomb–Scargle contract](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.lombscargle.html).
""")
    markdown("TEST_RESULTS.md", f"""
# Test verification

All {len(old)} baseline Python identities passed in the {len(new)}-test browser-enabled regression. All four JavaScript tests and {len(focused)} selected source integration checks passed. The original packaged acceptance remains attached to its previously audited Windows executable.
""")
    counts = history["tables"]
    betting = databases["live_betting_receipt_preservation"]["preflight_raw_betting_events"]
    research = len(databases["live_research"]["tables"])
    legacy = len(databases["legacy_probe"]["tables"])
    markdown("DATABASE_PRESERVATION_REPORT.md", f"""
# Preservation

Read-only comparison against the previous captured checkpoint retained all {counts['raw_messages']['preflight']:,} raw message identities, all {counts['rounds']['preflight']:,} round identities and all {betting:,} raw and parsed betting records with available receipts. All {research} research and {legacy} legacy probe tables passed row comparisons. The three prior restored snapshots match their backup pages beyond the SQLite file headers. Capture schema 13, SQLite integrity and foreign keys passed. The reproducibility fixture matched every archived calculation checksum and the frozen data bytes. The previous executable, both desktop shortcuts and the rollback target verified against their recorded SHA-256 values.
""")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_revision", help="Git checkpoint used for the recorded source regression")
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "--verify", f"{args.source_revision}^{{commit}}"],
                                       cwd=ROOT, text=True).strip()
    subprocess.run(["git", "diff", "--quiet", revision, "--", "n_crash", "tests", "chrome_extension"],
                   cwd=ROOT, check=True)
    DOCS.mkdir(parents=True, exist_ok=True)
    old, new = cases(BASELINE_RUN / "regression-browser.xml"), cases(RUN / "regression.xml")
    focused = cases(RUN / "evidence-tests.xml")
    assert len(old) == 506 and len(new) == 514 and old <= new and focused <= new
    assert "pass 4" in (RUN / "javascript.log").read_text(encoding="utf-8-sig")
    sweep = RUN / "numerical-sweep.log"
    assert sweep.read_text(encoding="utf-8-sig").strip() == "21 immutable synthetic cohorts and 1132 reference comparisons passed"
    assert digest(BASELINE_AUDIT) == "f1c4a5212f20aef9a3682a95846787e316d24ebd0f05f896f360d35e0315e75a"
    shortcut = read(BASELINE_RUN / "engineering-shortcut.json")
    assert digest(CANDIDATE) == shortcut["target_sha256"]
    assert digest(Path(shortcut["shortcut"])) == shortcut["shortcut_sha256"]
    assert digest(Path(shortcut["production_shortcut"])) == shortcut["production_shortcut_sha256"]
    assert digest(Path(shortcut["production_target"])) == shortcut["production_target_sha256"]
    history = read(RUN / "live-preservation.json")
    assert history["schema_version"] == 13 and history["integrity"] == ["ok"] and history["foreign_key_check"]
    assert all(row["preflight"] == row["preserved"] for row in history["tables"].values())
    completed = history["tables"]["rounds"]
    assert completed["preflight_completed"] == completed["same_completed_evidence"]
    databases = read(RUN / "database-page-verification.json")
    for label in ("restored-capture.sqlite3", "restored-research.sqlite3", "restored-probe.sqlite3"):
        assert databases[label]["bytes_after_header_identical"]
    for label in ("live_betting_receipt_preservation", "prior_audited_betting_preservation"):
        betting = databases[label]
        assert betting["preflight_raw_betting_events"] == betting["same_raw_and_parsed_event_plus_receipt"]
    for label in ("live_research", "legacy_probe"):
        database = databases[label]
        assert database["integrity"] == database["foreign_keys"] == "ok"
        assert all(row["missing_prior_rows"] == 0 for row in database["tables"].values())
    checks = numerical_evidence()
    requirements()
    reports(checks, revision, old, new, focused, history, databases)
    with TemporaryDirectory(dir=RUN, prefix="logging-audit-") as directory:
        stage = Path(directory)
        files = {path.name: path for path in DOCS.iterdir() if path.suffix in (".md", ".csv")}
        files["V4_PROGRESS.md"] = ROOT / "V4_PROGRESS.md"
        write_json(stage / "numerical-references.json", checks)
        write_json(stage / "regression-identities.json", {"baseline_retained": len(old), "passed": len(new),
                   "added": sorted(new - old), "focused": sorted(focused), "junit_sha256": digest(RUN / "regression.xml")})
        for name in ("numerical-references.json", "regression-identities.json"):
            files[f"evidence/{name}"] = stage / name
        files["evidence/live-preservation.json"] = RUN / "live-preservation.json"
        files["evidence/database-page-verification.json"] = RUN / "database-page-verification.json"
        files["evidence/numerical-sweep.log"] = sweep
        checksums = {name: digest(path) for name, path in files.items()}
        write_json(stage / "FILE_SHA256.json", checksums)
        candidate = stage / ARCHIVE.name
        with ZipFile(candidate, "x", compression=ZIP_DEFLATED, compresslevel=6) as output:
            for name, path in sorted(files.items()):
                output.write(path, name)
            output.write(stage / "FILE_SHA256.json", "FILE_SHA256.json")
        with ZipFile(candidate) as output:
            assert output.testzip() is None and set(output.namelist()) == {*checksums, "FILE_SHA256.json"}
            assert all(sha256(output.read(name)).hexdigest() == checksum for name, checksum in checksums.items())
        candidate.replace(ARCHIVE)
    print(f"{ARCHIVE.name} {digest(ARCHIVE)}")


if __name__ == "__main__":
    main()

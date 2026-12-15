"""Recheck release controls against the pinned source and disposable regression archives."""

import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import isclose
from pathlib import Path
from shutil import copy2
from sqlite3 import OperationalError
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from n_crash import experiments, v4_store
from n_crash.ai_assistant import Endpoint, ask, research_context
from n_crash.comparison_diagnostics import build_receipt, export_receipt
from n_crash.leakage import canonical
from n_crash.point_tolerance import matched_replay
from n_crash.research import read_run, save_run
from n_crash.storage import connect, initialize
from n_crash.v4_verification import verify
from scripts.v4_audit import digest, info, write_json


def sidecar_state(path):
    with closing(connect(path, read_only=True)) as database:
        return {
            "version": database.execute("PRAGMA user_version").fetchone()[0],
            "integrity": [row[0] for row in database.execute("PRAGMA integrity_check")],
            "foreign_key_violations": len(database.execute("PRAGMA foreign_key_check").fetchall()),
            "schema": [tuple(row) for row in database.execute("SELECT type,name,sql FROM sqlite_schema ORDER BY name")],
            "datasets": [tuple(row) for row in database.execute("SELECT id,payload FROM datasets ORDER BY id")],
        }


def migrations(folder):
    steps = v4_store.MIGRATIONS
    origin = folder / "sidecar-v1.sqlite3"
    with patch.object(v4_store, "MIGRATIONS", steps[:1]):
        v4_store.initialize(origin)
    with v4_store.transaction(origin) as database:
        database.execute("INSERT INTO datasets VALUES ('original','synthetic','{}')")
    with closing(connect(origin)) as database:
        database.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = sidecar_state(origin)
    results = []
    for version, step in enumerate(steps[1:], 2):
        fixture = folder / f"sidecar-boundary-{version}.sqlite3"
        copy2(origin, fixture)
        broken = (*steps[:version - 1], (*step, "SELECT FROM deliberately_invalid"), *steps[version:])
        with patch.object(v4_store, "MIGRATIONS", broken):
            try:
                v4_store.initialize(fixture)
            except OperationalError as error:
                if "syntax error" not in str(error):
                    raise
            else:
                raise ValueError("The injected migration failure did not occur.")
        rolled_back = sidecar_state(fixture)
        if rolled_back != before or rolled_back["integrity"] != ["ok"] or rolled_back["foreign_key_violations"]:
            raise ValueError(f"Migration {version} changed the disposable database after rollback.")
        v4_store.initialize(fixture)
        recovered = sidecar_state(fixture)
        if (recovered["version"] != len(steps) or recovered["integrity"] != ["ok"]
                or recovered["foreign_key_violations"] or recovered["datasets"] != before["datasets"]):
            raise ValueError(f"Clean retry failed after rollback of migration {version}.")
        results.append({"failure_after_schema_version": version, "rolled_back_to": rolled_back["version"],
                        "reopened_at": recovered["version"], "preserved_rows": len(recovered["datasets"]),
                        "integrity": recovered["integrity"], "foreign_key_violations": recovered["foreign_key_violations"]})
    return results


def comparison(source, identifier, folder):
    source_before = digest(source)
    original = read_run(source, identifier)
    # These regression tests generate disposable observations in memory. Pin that
    # known scope in the comparison archive so exported diagnostics state it.
    fixture = folder / f"{identifier}.sqlite3"
    initialize(fixture)
    payload = {key: value for key, value in original.items() if key not in {"id", "created", "version"}}
    record = save_run(fixture, {**payload, "synthetic": True}, original["configuration"], original["version"])
    before = digest(fixture)
    identifier = record["id"]
    archive = read_run(fixture, identifier)
    indices, outputs = matched_replay(archive)
    keys = list(outputs)
    if not archive["synthetic"] or len(keys) < 2 or len(indices) < 12:
        raise ValueError("The independent comparison requires a matched synthetic archive.")
    results = []
    for unit in ("absolute", "relative"):
        receipt = build_receipt(fixture, identifier, indices, keys, keys[0], unit=unit, limit=2.)
        actual = [archive["holdout_observations"][index]["actual"] for index in indices]
        for key, item in receipt["formulas"].items():
            residuals = [outputs[key][index] - value for index, value in zip(indices, actual, strict=True)]
            if item["residuals"] != residuals or sum(receipt["histogram"]["counts"][key]) != len(indices):
                raise ValueError("Residual diagnostics differ from the stored matched holdout.")
            if key == keys[0]:
                continue
            paired = receipt["paired_uncertainty"]["comparisons"][key]
            expected = sum(abs(error) - abs(reference) for error, reference in
                           zip(residuals, receipt["formulas"][keys[0]]["residuals"], strict=True)) / len(indices)
            if not isclose(paired["mae_difference"], expected, abs_tol=1e-12):
                raise ValueError("The paired error differs from the direct calculation.")
        exported = folder / f"{identifier}-{unit}.json"
        export_receipt(fixture, exported, receipt)
        if info(exported) != receipt:
            raise ValueError("The export differs from the pinned receipt.")
        results.append({"unit": unit, "matched_rows": len(indices), "methods": receipt["names"],
                        "receipt_sha256": receipt["receipt_sha256"], "export_sha256": digest(exported)})
    after = digest(fixture)
    if before != after or digest(source) != source_before:
        raise ValueError("Comparison replay changed the archived fixture.")
    return {"archive_version": archive["version"], "fixture_sha256_before": before, "fixture_sha256_after": after,
            "source_fixture_sha256": source_before, "synthetic": True, "replays": results}


def simulation_isolation(folder):
    capture = folder / "disposable-capture.sqlite3"
    initialize(capture)
    before = digest(capture)
    research = v4_store.research_path(capture)
    configuration = experiments.Configuration(draws=20, size=16, seed=27)
    try:
        experiments.create(research, "Historical attachment negative control", "simulation", dataset="invalid",
                           config=configuration)
    except ValueError as error:
        if "uses synthetic trials" not in str(error):
            raise
    else:
        raise ValueError("Monte Carlo accepted a historical dataset attachment.")
    identifier = experiments.create(research, "Seeded synthetic simulation", "simulation", config=configuration)
    experiments.request(research, identifier, "queued")
    experiments.run_one(research)
    row = experiments.read(research, identifier)
    result = row["result"]
    dataset = result["dataset"]
    verification = verify(research, identifier)
    after = digest(capture)
    if (dataset != {"kind": "synthetic trials", "seed": 27, "rounds": 0} or not verification["passed"]
            or not verification["checks"]["reproduced_calculation"] or after != before):
        raise ValueError("The Monte Carlo study failed verified reconstruction or changed capture storage.")
    with closing(connect(capture, read_only=True)) as database:
        capture_rows = {table: database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                        for table in ("raw_messages", "rounds", "research_runs")}
    if any(capture_rows.values()):
        raise ValueError("The simulation manufactured capture rows.")
    return {"dataset": dataset, "historical_attachment_rejected": True, "result_sha256": row["result_sha256"],
            "capture_sha256_before": before, "capture_sha256_after": after, "capture_rows": capture_rows,
            "independent_verification": True}


def rejected_assistant_context(folder):
    fixture = folder / "rejected-experiment.sqlite3"
    marker = "Fixture-only title must stay local"
    identifier = experiments.create(fixture, marker, "simulation", config=experiments.Configuration(draws=20, seed=14))
    experiments.request(fixture, identifier, "queued")
    experiments.run_one(fixture)
    original = experiments.read(fixture, identifier)
    with v4_store.transaction(fixture) as database:
        config = dict(original["result"]["configuration"], draws=21)
        database.execute("UPDATE v4_experiments SET config=? WHERE id=?", (canonical(config), identifier))
    outcome = verify(fixture, identifier)
    expected = {"configuration_identity", "reproduced_calculation"}
    citation = f"experiment:{identifier}"
    if outcome["passed"] or {name for name, ok in outcome["checks"].items() if not ok} != expected:
        raise ValueError("The verifier accepted a contradictory disposable experiment configuration.")
    before = digest(fixture)
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            message = json.loads(raw)["messages"][1]["content"]
            row, = json.loads(message.split("\n", 1)[1])["archived_experiments"]
            received.append({"citation": row["citation"], "passed": row["independent_verification"],
                             "findings": row["verification_findings"], "private_title_sent": marker.encode() in raw})
            reason = (f"{row['citation']} failed verification because the archived configuration changed "
                      "and the calculation did not reproduce.")
            body = json.dumps({"choices": [{"message": {"content": reason}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            endpoint = Endpoint(url=f"http://127.0.0.1:{server.server_port}", model="release-fixture", enabled=True)
            answer = ask(endpoint, "Explain why this archived experiment failed verification.",
                         context=research_context(fixture, (identifier,)))
        finally:
            server.shutdown()
            thread.join(timeout=5)
    observed, = received
    after = digest(fixture)
    if (observed["citation"] != citation or observed["passed"] is not False or set(observed["findings"]) != expected
            or observed["private_title_sent"] or citation not in answer or "did not reproduce" not in answer
            or after != before):
        raise ValueError("The assistant did not carry the approved verification failure evidence read-only.")
    return {"provider": "deterministic loopback fixture", "transport": "HTTP on 127.0.0.1", "request_checks": observed,
            "archived_result_sha256": original["result_sha256"], "fixture_sha256_before": before,
            "fixture_sha256_after": after, "response": answer}


def database_authority(folder):
    capture = folder / "authority-capture.sqlite3"
    initialize(capture)
    checksum = digest(capture)
    with closing(connect(capture, read_only=True)) as database:
        if database.execute("SELECT COUNT(*) FROM rounds").fetchone()[0] != 0:
            raise ValueError("The authority fixture is empty by design.")
        try:
            database.execute("CREATE TABLE forbidden(id INTEGER)")
        except OperationalError as error:
            if "readonly" not in str(error):
                raise
        else:
            raise ValueError("The read-only capture allowed a schema write.")
    try:
        experiments.create(capture, "Wrong authority", "simulation")
    except ValueError as error:
        if "Choose a V4 research database" not in str(error):
            raise
    else:
        raise ValueError("The experiment route wrote to the capture database.")
    future = folder / "future-sidecar.sqlite3"
    v4_store.initialize(future)
    version = len(v4_store.MIGRATIONS) + 1
    with closing(connect(future)) as database, database:
        database.execute(f"PRAGMA user_version={version}")
    future_before = sidecar_state(future)
    try:
        v4_store.initialize(future)
    except ValueError as error:
        if "requires a newer version" not in str(error):
            raise
    else:
        raise ValueError("The migrator accepted a future schema.")
    if digest(capture) != checksum or sidecar_state(future) != future_before:
        raise ValueError("The rejected database operations changed fixture state.")
    return {"capture_schema": 13, "capture_sha256": checksum, "read_only_queries_succeeded": True,
            "read_only_ddl_rejected": True, "capture_experiment_write_rejected": True, "future_version_rejected": version}


def run(receipts):
    fixtures = receipts / "regression-fixtures"
    numeric = next(fixtures.glob("test_reconstruct_holdout_from_0/capture.sqlite3"))
    symbolic = next(fixtures.glob("test_protected_symbolic_holdou0/symbolic.sqlite3"))
    original = info(symbolic.with_name("symbolic-replay.json"))["run_id"]
    with closing(connect(numeric, read_only=True)) as database:
        standard, = [row[0] for row in database.execute("SELECT id FROM research_runs")]
    with TemporaryDirectory(dir=receipts, prefix=".release-controls-") as scratch:
        folder = Path(scratch)
        receipt = {"database_migration_rollback": migrations(folder), "simulation_isolation": simulation_isolation(folder),
                   "rejected_assistant_context": rejected_assistant_context(folder),
                   "database_authority": database_authority(folder),
                   "comparison": [comparison(numeric, standard, folder), comparison(symbolic, original, folder)]}
    write_json(receipts / "release-controls.json", receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipts", type=Path)
    run(parser.parse_args().receipts)

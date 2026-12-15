from contextlib import closing
from dataclasses import replace
import json
import subprocess
import sys

import numpy as np
import pytest

from n_crash import automatic_discovery as discovery, experiments
from n_crash.discovery_archive import records, register, scalar_value
from n_crash.formula_expression import evaluate, parse
from n_crash.formula_registry import registry_records, user_formula_versions
from n_crash.storage import connect
from n_crash.v4_health import verify_database
from n_crash.v4_reports import export
from n_crash.v4_verification import receipt, verify


def run(path, config):
    job = experiments.create(path, "Discovery fixture", discovery.METHOD, config=config)
    experiments.request(path, job, "queued")
    assert experiments.run_one(path) == job
    return job, experiments.read(path, job)


@pytest.mark.parametrize("fixture", sorted(discovery.KNOWN))
def test_known_fixture_has_an_independently_recovered_expression(tmp_path, fixture):
    path = tmp_path / "research.sqlite3"
    job, archive = run(path, discovery.Configuration(fixture=fixture))
    outcome = verify(path, job)
    findings = archive["result"]["calculation"]["findings"]
    assert findings["status"] == "completed" and findings["candidates"][0]["supported"]
    assert outcome["passed"] and outcome["references"][0]["synthetic_equivalence_within_1e_8"]
    assert outcome["result_sha256"] == archive["result_sha256"]
    assert findings["inputs"]["calibration_used"] is False
    if fixture == "missing":
        assert all(row[0] > 0 for row in findings["inputs"]["missing_input_counts"])
        assert all(row["fixture_index"] % 9 for row in findings["observations"])


@pytest.mark.parametrize(("fixture", "seed"), [
    ("constant", 42), ("random", 0), ("random", 17), ("random", 42), ("random", 1234), ("invalid", 42),
])
def test_negative_controls_never_present_a_supported_candidate(fixture, seed):
    config = discovery.Configuration(fixture=fixture, seed=seed)
    receipt = discovery.execute(None, None, config)
    findings = receipt["calculation"]["findings"]
    assert findings["status"] == "no_supported_relationship"
    assert all(not row["supported"] for row in findings["candidates"])
    if fixture == "invalid":
        assert any("protection" in key for key in findings["warnings"])


def test_holdout_truth_cannot_change_expression_selection_or_coefficients(monkeypatch):
    fixture = discovery.synthetic_fixture
    settings = discovery.Configuration(fixture="multiple")
    baseline = discovery.execute(None, None, settings)

    def alternate(*args):
        design, target, columns = fixture(*args)
        target[196:] = np.random.default_rng(93).normal(100, 10, len(target) - 196)
        return design, target, columns

    monkeypatch.setattr(discovery, "synthetic_fixture", alternate)
    modified = discovery.execute(None, None, settings)
    first, second = [result["calculation"]["findings"] for result in (baseline, modified)]
    for name in ("train", "validation"):
        assert first["inputs"]["partitions"][name] == second["inputs"]["partitions"][name]
    assert first["inputs"]["partitions"]["holdout"] != second["inputs"]["partitions"]["holdout"]
    assert baseline["dataset"]["fingerprint"] != modified["dataset"]["fingerprint"]
    assert [(item["identity"], item["coefficients"]) for item in first["candidates"]] == [
        (item["identity"], item["coefficients"]) for item in second["candidates"]]
    assert not any(item["supported"] for item in second["candidates"])


@pytest.mark.parametrize("source", ["sqrt(x)", "log(x)", "1/x", "x^2", "exp(x)", "sin(x)+x*x"])
def test_independent_scalar_reconstructs_protected_domains(source):
    values = np.array([[-50.], [-2.], [0.], [1.e-9], [.5], [40.]])
    tree = parse(source, ("x",))
    estimates, flags = evaluate(tree, values, ("x",))
    replay = [scalar_value(tree, {"x": float(value)}) for value in values[:, 0]]
    assert np.allclose(estimates, [item[0] for item in replay])
    assert flags.tolist() == [item[1] for item in replay]


def test_dependency_empty_and_timeout_have_distinct_archived_states(tmp_path, monkeypatch):
    path = tmp_path / "research.sqlite3"
    with monkeypatch.context() as scope:
        scope.setattr(discovery.sys, "frozen", True, raising=False)
        _, missing = run(path, discovery.Configuration(engine="PySR"))
    assert missing["experiment"]["state"] == "failed"
    unavailable = missing["result"]["calculation"]["findings"]
    assert unavailable["backend"]["status"] == "unavailable" and unavailable["attempted"] == 0

    def empty(*args, receipt, strict, **kwargs):
        assert strict
        receipt["status"] = "empty_candidates"
        return (), "The adapter emitted no expression."

    with monkeypatch.context() as scope:
        scope.setattr(discovery, "adapter_expressions", empty)
        scope.setattr(discovery, "find_spec", lambda _: True)
        _, result = run(path, discovery.Configuration(engine="gplearn"))
    assert result["result"]["calculation"]["findings"]["status"] == "no_supported_relationship"
    assert result["result"]["calculation"]["findings"]["attempted"] == 0

    def deadline(_):
        raise discovery.SearchTimeout

    monkeypatch.setattr(discovery.Control, "check", deadline)
    job, result = run(path, discovery.Configuration())
    assert result["experiment"]["state"] == "failed"
    assert result["result"]["calculation"]["findings"]["backend"]["status"] == "time_limit"
    with pytest.raises(ValueError, match="Start a new search"):
        experiments.request(path, job, "queued")


def test_discovery_real_worker_crash_recovers_lease_and_keeps_immutable_archives(tmp_path):
    path = tmp_path / "research.sqlite3"
    job = experiments.create(path, "Recovery fixture", discovery.METHOD, config=discovery.Configuration())
    experiments.request(path, job, "queued")
    crash = (
        "from pathlib import Path; import os, sys; from n_crash import experiments as e; "
        "p=Path(sys.argv[1]); e.calculate=lambda *a,**k: os._exit(91); e.run_one(p)"
    )
    child = subprocess.run([sys.executable, "-c", crash, str(path)], timeout=30, check=False)
    assert child.returncode == 91
    child_archive = experiments.read(path, job)
    assert child_archive["experiment"]["state"] == "running" and child_archive["result"] is None
    with closing(connect(path)) as db, db:
        db.execute("UPDATE v4_experiments SET lease='2000-01-01T00:00:00+00:00' WHERE id=?", (job,))
    assert experiments.run_one(path) == job
    archive = experiments.read(path, job)
    assert any("lease expired" in event["detail"] for event in archive["events"])
    item = archive["result"]["calculation"]["findings"]["candidates"][0]
    with pytest.raises(ValueError, match="verification"):
        register(path, job, item["identity"])
    assert verify(path, job)["passed"]
    key = register(path, job, item["identity"])
    assert register(path, job, item["identity"]) == key
    assert not user_formula_versions(path) and len(records(path)) == 1
    row = next(item for item in registry_records(path) if item["key"] == key)
    assert row["validation_status"] == "research_candidate"
    assert row["reproducibility_status"] == "independent_scalar_replay"
    output = tmp_path / "report.json"
    export(path, job, output)
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["result_sha256"] == archive["result_sha256"]
    assert report["verification"] == receipt(path, job)
    assert verify_database(path) == 4


def test_cancel_releases_owner_and_budget_exhaustion_is_explicit(tmp_path, monkeypatch):
    path = tmp_path / "research.sqlite3"
    config = discovery.Configuration()
    job = experiments.create(path, "Cancellation fixture", discovery.METHOD, config=config)
    experiments.request(path, job, "queued")
    candidates = discovery.native_bases

    def cancel(columns, seed):
        experiments.request(path, job, "cancelling")
        yield from candidates(columns, seed)

    with monkeypatch.context() as scope:
        scope.setattr(discovery, "native_bases", cancel)
        assert experiments.run_one(path) == job
    archive = experiments.read(path, job)
    assert archive["experiment"]["state"] == "cancelled" and archive["experiment"]["owner"] is None
    assert archive["result"] is None
    _, latest = run(path, replace(config, candidates=1))
    assert latest["result"]["calculation"]["findings"]["stop"] == "candidate_budget"

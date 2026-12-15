"""Exercise versioned research materials through the provider archive and approval path."""

from contextlib import closing
from dataclasses import replace
import json
import sqlite3
from threading import Event

import pytest

from n_crash import ai_research, experiments, research_tools, v4_verification
from n_crash.model_provenance import state_digest
from n_crash.research_providers import REPLY_FIELDS, Response
from tests.test_registry_calendar import calendar_fixture


class RecordingProvider:
    calls = []

    def __init__(self, name, path, *, model):
        self.model = model

    def submit(self, prompt, timeout, cancel):
        self.calls.append(json.loads(prompt))
        report = dict.fromkeys(REPLY_FIELDS, "Synthetic provider test.")
        report["expression"] = "2*x+3"
        return Response(report, {"input_tokens": 20, "output_tokens": 12}, .01)


@pytest.fixture
def coverage(tmp_path):
    _, store, dataset = calendar_fixture(tmp_path)
    job = experiments.create(store, "Locally identified coverage study", "historical-interval-coverage", dataset=dataset["id"])
    experiments.request(store, job, "queued")
    assert experiments.run_one(store) == job
    assert v4_verification.verify(store, job)["passed"]
    return store, job


def test_nine_research_results_and_verified_descriptive_summary_use_the_exact_preview(tmp_path, coverage):
    research, job = coverage
    path = tmp_path / "ai-research.sqlite3"
    request = []
    for key in research_tools.TOOL_LABELS:
        arguments = {"fixture": "linear"} if key in research_tools.FIXTURE_TOOLS else {}
        if key == "formula_registry":
            arguments = {"key": "model:Haar wavelet analysis"}
        request.append({"tool": key, "arguments": arguments})
    task = ai_research.Task("Approved fixture context", "codex", "linear", tool_requests=tuple(request),
                            historical_experiment=job)
    identifier = ai_research.create(path, task, research_path=research)
    archived = ai_research.read(path, identifier)
    evidence = archived["evidence"]
    approval = ai_research.approval_fingerprint(task, evidence)
    assert ai_research.approval_fingerprint(replace(task, mode="claude"), evidence) != approval
    assert ai_research.approval_fingerprint(replace(task, codex_model="different"), evidence) != approval
    RecordingProvider.calls.clear()
    with pytest.raises(ValueError, match="Approve the exact"):
        ai_research.start(path, identifier, state_digest(evidence), Event(), tmp_path,
                          research_path=research, provider_factory=RecordingProvider)
    assert RecordingProvider.calls == []
    report = ai_research.start(path, identifier, approval, Event(), tmp_path,
                               research_path=research, provider_factory=RecordingProvider)
    assert report["state"] == "completed" and report["reports"][0]["execution"] == "local fixture"
    assert RecordingProvider.calls[0]["evidence"] == evidence
    assert len(evidence["tool_results"]) == 9
    assert all(state_digest(item["payload"]) == item["sha256"] for item in evidence["tool_results"])
    historical = evidence["historical_summary"]
    assert historical["independent_checks_passed"] > 0 and len(historical["targets"]) == 2
    sent = json.dumps(RecordingProvider.calls)
    assert job not in sent and "Locally identified coverage study" not in sent and str(research) not in sent
    assert ai_research.verify_archive(path, identifier, research_path=research)["status"] == "independently_reconstructed"


def test_historical_selection_rejects_unverified_resealed_scientific_receipt_and_missing_context(tmp_path, coverage):
    research, job = coverage
    path = tmp_path / "ai-research.sqlite3"
    task = ai_research.Task("Summary approval", "codex", "linear", historical_experiment=job)
    identifier = ai_research.create(path, task, research_path=research)
    evidence = ai_research.read(path, identifier)["evidence"]
    approval = ai_research.approval_fingerprint(task, evidence)
    with pytest.raises(ValueError, match="development archive"):
        ai_research.start(path, identifier, approval, Event(), tmp_path)
    with closing(sqlite3.connect(research)) as db, db:
        db.execute("DROP TRIGGER v4_verifications_no_update")
        saved = db.execute("SELECT created,payload FROM v4_verifications WHERE experiment=?", (job,)).fetchone()
        forged = json.loads(saved[1])
        forged["checks"]["exclusive_observation_cutoff"] = False
        db.execute("UPDATE v4_verifications SET payload=?,digest=? WHERE experiment=?",
                   (json.dumps(forged), state_digest([saved[0], forged]), job))
    with pytest.raises(ValueError, match="Independently verify"):
        ai_research.start(path, identifier, approval, Event(), tmp_path, research_path=research)
    assert ai_research.verify_archive(path, identifier, research_path=research)["status"] == "integrity_failure"


@pytest.mark.parametrize(("fixture", "value"), [
    ("matrix_determinant", "31"), ("quadratic_derivative", "4"), ("quadratic_objective", "3"),
    ("normal_median_cdf", "1/2"), ("cancellation_control", "(1e16+1)-1e16"),
    ("uniform_credible_endpoint", "1/40"),
])
def test_expanded_fixture_claims_use_exact_independent_values(fixture, value):
    assert ai_research.independent_check(fixture, value)["status"] == "verified"
    assert ai_research.independent_check(fixture, "0")["status"] == "rejected"

def test_synthetic_instrument_joint_fit_archives_and_independently_rejects_forged_bic(tmp_path, monkeypatch):
    from copy import deepcopy
    from n_crash.observation_likelihood import METHOD, fit_joint, MODELS
    from n_crash.v4_reports import export

    path = tmp_path / "statistics.sqlite"
    config = experiments.Configuration(seed=161803, synthetic_count=1024)
    identifier = experiments.create(path, "Synthetic interval observations", METHOD, config=config)
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    archived = experiments.read(path, identifier)
    instrument = archived["result"]["calculation"]["findings"]["fits"]
    assert all(fit["status"] == "fitted" for fit in instrument.values())
    assert sorted(fit["free_parameters"] for fit in instrument.values()) == [2, 5]
    assert fit_joint(MODELS[1], (50,) * 1024)["status"] == "insufficient_distinct_instrument_codes"
    verification = v4_verification.verify(path, identifier)
    assert verification["passed"] and verification["checks"]["instrument_likelihood_references"]
    report = tmp_path / "instrument.json"
    export(path, identifier, report)
    assert json.loads(report.read_bytes())["verification"]["passed"]

    forged_job = experiments.create(path, "Altered BIC control", METHOD, config=config)
    experiments.request(path, forged_job, "queued")
    assert experiments.run_one(path) == forged_job
    forged = deepcopy(experiments.read(path, forged_job)["result"])
    forged["calculation"]["findings"]["fits"][MODELS[0]]["bic"] += 1
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DROP TRIGGER v4_results_no_update")
        created, = db.execute("SELECT created FROM v4_experiment_results WHERE experiment=?", (forged_job,)).fetchone()
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (json.dumps(forged), state_digest([created, forged]), forged_job))
    monkeypatch.setattr(v4_verification, "calculate", lambda *args, **kwargs: forged)
    rejected = v4_verification.verify(path, forged_job)
    assert rejected["checks"]["reproduced_calculation"]
    assert not rejected["passed"] and not rejected["checks"]["instrument_likelihood_references"]

def test_frozen_tail_uncertainty_preserves_sessions_and_rejects_changed_return_bounds(tmp_path):
    from copy import deepcopy
    from n_crash.datasets import load_dataset
    from n_crash.tail_uncertainty import METHOD
    from n_crash.tail_uncertainty_references import reference

    _, store, dataset = calendar_fixture(tmp_path)
    config = experiments.Configuration(seed=43, draws=20, size=16)
    with pytest.raises(ValueError, match="immutable development dataset"):
        experiments.create(store, "No cohort", METHOD, config=config)
    identifier = experiments.create(store, "Frozen tail uncertainty", METHOD, dataset=dataset["id"], config=config)
    experiments.request(store, identifier, "queued")
    assert experiments.run_one(store) == identifier
    report = experiments.read(store, identifier)
    summary = report["result"]["calculation"]["findings"]
    assert summary["bootstrap_lengths"] == [8, 16, 32, 64]
    assert summary["maxima_widths"] == [8, 16, 32]
    assert all(item["status"] == "sampled" for item in summary["bootstrap"].values())
    checked = v4_verification.verify(store, identifier)
    assert checked["passed"] and checked["checks"]["tail_uncertainty_references"]
    altered = deepcopy(report["result"]["calculation"])
    result = altered["findings"]["bootstrap"]["8"]["summary"]["gpd-2"]["return_levels"]["100"]
    result["limits"] = [1., 1.]
    _, observations = load_dataset(store, dataset["id"])
    assert not all(row["passed"] for row in reference(altered, observations, config))

from contextlib import closing
from dataclasses import replace
from itertools import count
import json
from threading import Event

import pytest

from n_crash import ai_research, experiments, research_coordinator, research_plans as plans, v4_verification
from n_crash.datasets import create_dataset, load_dataset
from n_crash.diagnostics import WORKER_LEASE_EXPIRED
from n_crash.leakage import canonical
from n_crash.model_provenance import state_digest
from n_crash.storage import connect
from n_crash.studio.v4_regime_acceptance import WINDOWS, seed


@pytest.mark.parametrize(("changes", "message"), [
    ({"mode": "claude"}, "Review mode to Codex only"),
    ({"iterations": 2}, "Iterations to 1"),
    ({"max_calls": 2}, "Calls per task to 1"),
    ({"interactive_tools": False}, "Enable interactive MCP tools"),
    ({"require_tool_call": False}, "Require an MCP tool invocation"),
    ({"tool_requests": ()}, "Select only Statistical assumptions"),
    ({"tool_requests": ({"tool": "statistical_assumptions", "arguments": {}},
                        {"tool": "formula_registry", "arguments": {"key": "model:Fourier analysis"}})}, "Select only Statistical assumptions"),
    ({"tool_requests": ({"tool": "statistical_assumptions", "arguments": {"fixture": "linear"}},)}, "arguments to the empty object"),
])
def test_completed_plan_validation_identifies_incompatible_settings(changes, message):
    task = ai_research.Task("Review plan", "codex", "linear", max_calls=1, research_plan="1" * 32, interactive_tools=True,
                            require_tool_call=True, propose_hypotheses=True,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},))
    task.validate()
    with pytest.raises(ValueError, match=message):
        replace(task, **changes).validate()


def fixture(root, control, *, methods=("bayesian", plans.REGIME)):
    capture, research = root / "capture.sqlite3", root / "development.sqlite3"
    seed(capture, control)
    dataset = create_dataset(capture, research)["id"]
    drafts = [experiments.create(
        research, method, method, dataset=dataset,
        config=experiments.Configuration(size=8, draws=99, threshold=3.,
                                          regime_windows=WINDOWS if method == plans.REGIME else None)) for method in methods]
    plan = plans.create(research, dataset, "Disposable plan with declared endpoints", "Retained observations", drafts)
    return capture, research, dataset, drafts, plan


def work(path, iterations=8):
    stop = Event()
    for _ in range(iterations):
        if not plans.advance(path, stop):
            experiments.run_one(path)


@pytest.mark.parametrize(("control", "inference"), (("shift", "supported_under_assumptions"), ("iid", "insufficient_evidence"),
                                                   ("missing", "descriptive_only"), ("sessions", "descriptive_only")))
def test_plan_uses_frozen_drafts_and_archives_negative_or_unavailable_inference(tmp_path, control, inference):
    capture, research, dataset, drafts, plan = fixture(tmp_path, control)
    frozen = capture.read_bytes()
    original = load_dataset(research, dataset)
    fields = {"question": "Is the median lower?", "assumptions": "Matched Block exchangeability",
              "relationship": "Later median is lower", "supporting_evidence": "Independent retrospective study",
              "alternatives": "Collection effects", "limitations": "Declared endpoints only"}
    path = tmp_path / "hypotheses.sqlite3"
    hypothesis = research_coordinator.register(path, research, dataset, fields, experiment=drafts[1], direction="lower")
    with pytest.raises(ValueError, match="Research Coordinator"):
        experiments.request(research, drafts[0], "queued")
    plans.request(research, plan, "start")
    work(research)
    result = plans.summary(research, plan)
    bayes, regime = result["studies"]
    assert result["state"] == "finished"
    assert bayes["calculation_verified"] and regime["calculation_verified"]
    assert regime["finding"]["inference"] == inference
    hits = sum(row.multiplier > 3. for row in original[1])
    assert bayes["finding"]["hits"] == hits
    assert bayes["finding"]["posterior_mean"] == (hits + 1) / (len(original[1]) + 2)
    assert bayes["resources"]["numerical_thread_ceiling"] == 1
    expected = {"shift": "rejected", "iid": "insufficient_evidence"}.get(control, "unavailable")
    assert research_coordinator.assess(path, research, hypothesis["id"], 1)["status"] == expected
    assert capture.read_bytes() == frozen and load_dataset(research, dataset) == original


def test_pause_resume_interruption_recovery_and_cancel_preserve_single_result(tmp_path):
    _, research, _, drafts, plan = fixture(tmp_path, "shift")
    first, second = drafts
    plans.request(research, plan, "start")
    assert not plans.advance(research, Event())
    plans.request(research, plan, "pause")
    assert experiments.claim(research, "unexpected") is None
    plans.request(research, plan, "resume")
    assert experiments.claim(research, "interrupted") == first
    with closing(connect(research)) as db, db:
        db.execute("UPDATE v4_experiments SET lease='2025-01-01T00:00:00.000000+00:00' WHERE id=?", (first,))
    work(research, iterations=2)
    assert v4_verification.receipt(research, first)["passed"]
    assert sum(row["detail"] == WORKER_LEASE_EXPIRED for row in experiments.read(research, first)["events"]) == 1
    plans.advance(research, Event())
    plans.request(research, plan, "cancel")
    work(research)
    result = plans.summary(research, plan)
    assert [row["state"] for row in result["studies"]] == ["verified", "cancelled"]
    assert not experiments.read(research, second)["result"] and result["state"] == "cancelled"
    assert len(plans.plan_aggregate(research, plan)["studies"]) == 2
    with pytest.raises(ValueError, match="cancelled"):
        plans.request(research, plan, "start")


def test_numerical_mismatch_is_archived_and_cannot_supply_a_codex_finding(tmp_path):
    _, research, _, drafts, plan = fixture(tmp_path, "shift")
    plans.request(research, plan, "start")
    work(research, iterations=1)
    first = drafts[0]
    with closing(connect(research)) as db, db:
        db.execute("DROP TRIGGER v4_results_no_update")
        row = db.execute("SELECT created,payload FROM v4_experiment_results WHERE experiment=?", (first,)).fetchone()
        result = json.loads(row["payload"])
        result["calculation"]["findings"]["hits"] += 3
        db.execute("UPDATE v4_experiment_results SET payload=?,digest=? WHERE experiment=?",
                   (canonical(result), state_digest([row["created"], result]), first))
    with pytest.raises(ValueError, match="Research Coordinator"):
        v4_verification.verify(research, first)
    work(research)
    rejected = plans.summary(research, plan)["studies"][0]
    assert rejected["state"] == "rejected" and not rejected["calculation_verified"] and rejected["finding"] is None
    assert not v4_verification.receipt(research, first)["passed"]
    task = ai_research.Task("Review this plan", "codex", "linear", max_calls=1, research_plan=plan, interactive_tools=True,
                            require_tool_call=True, propose_hypotheses=True,
                            tool_requests=({"tool": "statistical_assumptions", "arguments": {}},))
    materials = ai_research.outbound_evidence(task, research)
    assert "fixture" not in materials and "approved_source_review" not in materials
    assert "objective" not in materials["historical_summary"] and materials["historical_summary"]["studies"][0]["finding"] is None
    assert "contradictory evidence" in ai_research.research_prompt(task, "local", "codex", 1, materials, None)
    assert ai_research.claim_reference(task, materials, {"expression": "2*x+3"})["status"] == "rejected"
    assert ai_research.approval_fingerprint(task, materials) != ai_research.approval_fingerprint(
        replace(task, timeout_seconds=90), materials)
    with pytest.raises(ValueError, match="one completed"):
        ai_research.outbound_evidence(replace(task, historical_experiment=first), research)


def test_duplicate_design_and_plan_exclusion(tmp_path):
    _, research, dataset, _, plan = fixture(tmp_path, "iid", methods=("bayesian", "distribution"))
    drafts = [experiments.create(research, str(seed), "bayesian", dataset=dataset,
                                config=experiments.Configuration(seed=seed)) for seed in (1, 2)]
    with pytest.raises(ValueError, match="duplicate study designs"):
        plans.create(research, dataset, "Duplicate design", "Repeat attempts", drafts)
    distinct = experiments.create(research, "Different threshold", "bayesian", dataset=dataset,
                                  config=experiments.Configuration(threshold=4.))
    following = plans.create(research, dataset, "Next plan", "Other threshold", [drafts[0], distinct])
    plans.request(research, plan, "start")
    with pytest.raises(ValueError, match="current research plan"):
        plans.request(research, following, "start")
    work(research)
    assert all(row["calculation_verified"] for row in plans.summary(research, plan)["studies"])


def test_calculation_budget_expires_without_a_result(tmp_path, monkeypatch):
    _, research, _, drafts, plan = fixture(tmp_path, "iid")
    plans.request(research, plan, "start")
    clock = count(step=90)
    with monkeypatch.context() as patch:
        patch.setattr(plans, "monotonic", lambda: next(clock))
        work(research, iterations=1)
    first = experiments.read(research, drafts[0])
    assert first["experiment"]["state"] == "failed" and "time budget expired" in first["experiment"]["detail"]
    assert first["result"] is None and v4_verification.receipt(research, drafts[0]) is None
    work(research)
    result = plans.summary(research, plan)
    assert result["state"] == "finished" and not result["studies"][0]["calculation_verified"]


def test_claim_recovery_honors_limit_when_lease_expires_after_plan_poll(tmp_path, monkeypatch):
    before_boundary = "2026-12-08T23:59:59.000000+00:00"
    monkeypatch.setattr(plans, "utc", lambda: before_boundary)
    monkeypatch.setattr(experiments, "utc", lambda: before_boundary)
    _, research, _, drafts, plan = fixture(tmp_path, "iid")
    plans.request(research, plan, "start")
    plans.advance(research, Event())
    first = drafts[0]
    boundary = "2026-12-09T00:00:00.000000+00:00"
    for attempt in range(plans.MAX_ATTEMPTS):
        assert experiments.claim(research, f"interrupted-{attempt}") == first
        with closing(connect(research)) as db, db:
            expired = "2025-01-01T00:00:00.000000+00:00" if attempt < plans.MAX_ATTEMPTS - 1 else boundary
            db.execute("UPDATE v4_experiments SET lease=? WHERE id=?", (expired, first))
    with monkeypatch.context() as patch:
        patch.setattr(plans, "utc", lambda: "2026-12-08T23:59:59.999999+00:00")
        assert not plans.advance(research, Event())
        patch.setattr(experiments, "utc", lambda: "2026-12-09T00:00:00.000001+00:00")
        assert experiments.claim(research, "excess-attempt") is None
    stopped = experiments.read(research, first)
    assert stopped["experiment"]["state"] == "cancelled" and stopped["result"] is None
    assert sum(event["new_state"] == "preparing" for event in stopped["events"]) == plans.MAX_ATTEMPTS
    assert "attempt limit" in stopped["experiment"]["detail"]
    work(research)
    assert plans.summary(research, plan)["state"] == "finished"

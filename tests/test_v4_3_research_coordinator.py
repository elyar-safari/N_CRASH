from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import sqlite3
from threading import Event

import pytest

from n_crash import ai_research, experiments, research_coordinator as coordinator, v4_verification
from n_crash.datasets import create_dataset
from n_crash.research_providers import REPLY_FIELDS, Response
from n_crash.studio.v4_regime_acceptance import WINDOWS, seed


FIELDS = {"question": "Does the retained median differ?", "assumptions": "Exchangeable matched blocks",
          "relationship": "A higher median log multiplier", "supporting_evidence": "Declared synthetic fixture",
          "alternatives": "Capture selection and sampling variation", "limitations": "Retrospective scope only"}
CONFIG = experiments.Configuration(seed=42, size=8, draws=99, threshold=3., regime_windows=WINDOWS)


def setup(root, control="shift"):
    capture, research, registry = (root / name for name in ("capture.sqlite3", "research.sqlite3", "hypotheses.sqlite3"))
    seed(capture, control)
    dataset = create_dataset(capture, research)["id"]
    return capture, research, registry, dataset


def draft(research, dataset):
    return experiments.create(research, "Registered comparison", coordinator.REGIME, dataset=dataset, config=CONFIG)


@pytest.mark.parametrize(("control", "direction", "expected"), (("shift", "higher", "conditional_support"),
                          ("shift", "lower", "rejected"), ("iid", "different", "insufficient_evidence"),
                          ("sessions", "different", "unavailable")))
def test_registry_assesses_only_frozen_independently_verified_tests(tmp_path, control, direction, expected):
    capture, research, registry, dataset = setup(tmp_path, control)
    before = sha256(capture.read_bytes()).hexdigest()
    identifier = draft(research, dataset)
    design = coordinator.design_preview(research, dataset, CONFIG)
    assert design["status"] == ("descriptive_only" if control == "sessions" else "structurally_eligible")
    assert design["window_counts"] == [256, 256]
    saved = coordinator.register(registry, research, dataset, FIELDS, experiment=identifier, direction=direction)
    with pytest.raises(ValueError, match="already registered"):
        coordinator.register(registry, research, dataset, FIELDS, experiment=identifier, endpoint="tail_rate")
    with pytest.raises(ValueError, match="independently verify"):
        coordinator.assess(registry, research, saved["id"], saved["version"])
    experiments.request(research, identifier, "queued")
    assert experiments.run_one(research) == identifier
    assert v4_verification.verify(research, identifier)["passed"]
    with pytest.raises(ValueError, match="unqueued"):
        coordinator.register(registry, research, dataset, FIELDS, experiment=identifier)
    decision = coordinator.assess(registry, research, saved["id"], saved["version"])
    assert decision["status"] == expected
    assert coordinator.revisions(registry, dataset)[0]["assessment"] == decision
    assert decision["hypothesis_sha256"] == saved["sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_registry_keeps_earlier_wording_and_rejection_and_blocks_replacement(tmp_path):
    _, research, registry, dataset = setup(tmp_path)
    version = coordinator.register(registry, research, dataset, FIELDS)
    key = (version["id"], version["version"])
    rejected = coordinator.assess(registry, research, *key, rejection="An independently testable endpoint was missing.")
    revised = coordinator.register(registry, research, dataset, dict(FIELDS, question="A revised question"), prior=key)
    new, old = coordinator.revisions(registry, dataset)
    assert new["version"] == revised["version"] == 2 and new["assessment"] is None
    assert old["wording"] == FIELDS and old["assessment"] == rejected
    with pytest.raises(ValueError, match="latest"):
        coordinator.register(registry, research, dataset, FIELDS, prior=key)
    with closing(sqlite3.connect(registry)) as db:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("INSERT OR REPLACE INTO hypotheses SELECT * FROM hypotheses WHERE version=1")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            db.execute("UPDATE assessments SET payload='{}'")
        db.execute("DROP TRIGGER hypotheses_no_UPDATE")
        db.execute("UPDATE hypotheses SET digest='bad' WHERE version=1")
        db.commit()
    with pytest.raises(ValueError, match="checksum"):
        coordinator.revisions(registry, dataset)


def test_archived_ai_suggestion_is_provenance_without_acceptance_or_new_provider_request(tmp_path):
    _, research, registry, dataset = setup(tmp_path)
    ai_path = tmp_path / "ai.sqlite3"
    task = ai_research.Task("Local quality review", "codex", "linear", max_calls=1, quality_dataset=dataset)
    proposal = replace(task, propose_hypotheses=True, interactive_tools=True, require_tool_call=True,
                       tool_requests=({"tool": "statistical_assumptions", "arguments": {}},))
    bounded = ai_research.outbound_evidence(proposal, research)
    assert "hypothesis_request" in bounded and "fixture" not in bounded
    assert "independently testable hypotheses" in ai_research.research_prompt(proposal, "fixture", "codex", 1, bounded, None)
    session = ai_research.create(ai_path, task, research_path=research)
    before = ai_research.read(ai_path, session)

    class Offline:
        def submit(self, *args):
            return Response(dict(dict.fromkeys(REPLY_FIELDS, "Synthetic local suggestion"), expression=""), {}, 0.)

    ai_research.start(ai_path, session, ai_research.approval_fingerprint(task, before["evidence"]), Event(), tmp_path,
                      provider_factory=lambda *args, **kwargs: Offline(), research_path=research)
    historical = ai_research.read(ai_path, session)
    saved = coordinator.register(registry, research, dataset, FIELDS, ai_archive=ai_path, ai_session=session)
    assert saved["ai_source"]["session"] == session and saved["test_specification"] is None
    report, jobs, versions, archives = coordinator.dataset_activity(research, registry, ai_path, dataset)
    assert report["coverage"]["capture_completeness"] == "unknown" and jobs == []
    assert archives == [{"id": session, "state": "no_supported_relationship", "title": task.name}]
    assert versions[0]["assessment"] is None and historical == ai_research.read(ai_path, session)
    with pytest.raises(ValueError, match="records a proposal"):
        coordinator.assess(registry, research, saved["id"], saved["version"])

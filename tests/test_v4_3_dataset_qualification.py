from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
from threading import Event

import pytest

from n_crash import ai_research, experiments, research_tools, v4_verification
from n_crash.dataset_qualification import qualify
from n_crash.datasets import DEVELOPMENT_END, create_dataset
from n_crash.feed_rounds import LIVE
from n_crash.historical_regimes import METHOD
from n_crash.model_provenance import state_digest
from n_crash.research_data import utc_text
from n_crash.research_providers import REPLY_FIELDS, Response
from n_crash.storage import connect, save_message
from n_crash.studio.v4_regime_acceptance import ORIGIN, WINDOWS, seed


def make_dataset(root, condition):
    capture, research = root / "capture.sqlite3", root / "research.sqlite3"
    seed(capture, "sessions" if condition == "disconnected" else "shift")
    with closing(connect(capture)) as db, db:
        if condition == "missing_timestamp":
            db.execute("UPDATE rounds SET started=NULL WHERE round_id='feed-1100'")
        if condition == "missing_completion":
            db.execute("UPDATE rounds SET multiplier=NULL,crashed=NULL WHERE round_id='feed-1100'")
        if condition in ("out_of_order", "invalid_chronology"):
            offset = 8 if condition == "out_of_order" else 0
            db.execute("UPDATE raw_messages SET observed=? WHERE seq=101", (utc_text(ORIGIN + (400 + offset) * 1_000_000),))
        if condition in ("nonsequential", "duplicate", "conflicting_identity"):
            identity = 4000 if condition == "nonsequential" else 1000
            start = utc_text(ORIGIN + 2048_000_000) if condition == "nonsequential" else utc_text(ORIGIN)
            count = 2050 if condition == "nonsequential" else 3
            observed = utc_text(ORIGIN + count * 1_000_000)
            crash = utc_text(ORIGIN + (count - (1 if condition == "nonsequential" else 2)) * 1_000_000)
            original, = db.execute("SELECT multiplier FROM rounds WHERE round_id='feed-1000'").fetchone()
            multiplier = original + (1 if condition == "conflicting_identity" else 0)
            session = 1 if condition == "nonsequential" else 2
            if session == 2:
                db.execute("INSERT INTO capture_sessions VALUES (2,'live',?,NULL,'disposable duplicate fixture')", (start,))
                db.execute("INSERT INTO connections VALUES (2,'regime',NULL,'local',?,NULL)", (start,))
            key = f"feed-{identity}"
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES (?,?,?,?,?,?,?)""", (session, key, start, start, crash, multiplier, LIVE))
            event = save_message(db, session, "regime", 513, observed, "incoming", json.dumps({
                "type": 1, "target": "OnCrash", "arguments": [{"l": identity, "f": multiplier}]}))
            db.execute("INSERT INTO round_events VALUES (?,?,?)", (session, key, event))
    return capture, research, create_dataset(capture, research)


@pytest.mark.parametrize(("condition", "count", "exclusion", "sessions", "jumps", "reversals"), (
    ("complete", 512, None, 1, 0, 0),
    ("missing_timestamp", 511, "missing_provider_timestamps", 1, 1, 0),
    ("missing_completion", 511, "started_without_completion", 1, 1, 0),
    ("nonsequential", 513, None, 1, 1, 0),
    ("duplicate", 512, "duplicate_observation", 1, 0, 0),
    ("conflicting_identity", 511, "conflicting_round_identifier", 1, 0, 0),
    ("out_of_order", 512, None, 1, 0, 1),
    ("disconnected", 512, None, 2, 0, 0),
    ("invalid_chronology", 511, "incorrect_event_order", 1, 1, 0),
))
def test_frozen_collection_quality(tmp_path, condition, count, exclusion, sessions, jumps, reversals):
    capture, research, manifest = make_dataset(tmp_path, condition)
    preserve = [sha256(path.read_bytes()).hexdigest() for path in (capture, research)]
    report = qualify(research, manifest["id"])
    expected = {exclusion: 2 if condition == "conflicting_identity" else 1} if exclusion else {}
    assert report["observations"]["valid_completed"] == count
    assert report["observations"]["exclusions"] == expected
    assert report["timestamps"]["receipt_order_reversals"] == reversals
    assert report["timestamps"]["original_receipt_links"] == count
    assert len(report["coverage"]["sessions"]) == sessions
    assert report["coverage"]["identifier_discontinuities"] == jumps
    assert report["coverage"]["capture_completeness"] == "unknown"
    assert report["coverage"]["missing_round_count"] is None
    assert report["qualification"]["status"] == "descriptive_only"
    assert report["snapshot"]["exclusive_cutoff"] == DEVELOPMENT_END
    assert report["qualification_sha256"] == state_digest({key: value for key, value in report.items()
                                                           if key != "qualification_sha256"})
    assert [sha256(path.read_bytes()).hexdigest() for path in (capture, research)] == preserve


@pytest.mark.parametrize(("condition", "expected"), (("complete", "eligible_under_declared_assumptions"),
                                                       ("disconnected", "descriptive_only")))
def test_qualification_requires_independent_registered_comparison(tmp_path, condition, expected):
    _, research, manifest = make_dataset(tmp_path, condition)
    config = experiments.Configuration(seed=42, size=8, draws=99, threshold=3., regime_windows=WINDOWS)
    identifier = experiments.create(research, "Quality reference", METHOD, dataset=manifest["id"], config=config)
    experiments.request(research, identifier, "queued")
    assert experiments.run_one(research) == identifier
    status = qualify(research, manifest["id"], comparison=identifier)["qualification"]
    assert status["status"] == "descriptive_only" and not status["independent_comparison_receipt"]
    assert v4_verification.verify(research, identifier)["passed"]
    status = qualify(research, manifest["id"], comparison=identifier)["qualification"]
    assert status["status"] == expected and status["independent_comparison_receipt"]
    if condition == "disconnected":
        assert status["matched_complete_pairs"] == {"8": 0, "16": 0, "32": 0}
        assert "incompatible capture sessions" in status["reason"]


def test_data_quality_approval_and_archive_scope(tmp_path):
    _, research, manifest = make_dataset(tmp_path, "nonsequential")
    task = ai_research.Task("Quality control", "codex", "linear", max_calls=1, quality_dataset=manifest["id"])
    for changed in (replace(task, mode="claude"), replace(task, max_calls=2),
                    replace(task, historical_experiment="a" * 32), replace(task, source_review_sha256="a" * 64),
                    replace(task, tool_requests=({"tool": "synthetic_fixture", "arguments": {"fixture": "linear"}},))):
        with pytest.raises(ValueError, match="one Codex attempt"):
            ai_research.outbound_evidence(changed, research)
    archive = tmp_path / "ai.sqlite3"
    session = ai_research.create(archive, task, research_path=research)
    evidence = ai_research.read(archive, session)["evidence"]
    summary = evidence["historical_summary"]
    assert summary["method"] == research_tools.QUALITY_METHOD
    assert summary["identifier_discontinuities"] == 1 and summary["capture_completeness"] == "unknown"
    assert set(evidence) == {"material_contract", "tool_results", "historical_summary"}
    assert all(value not in json.dumps(evidence) for value in ("feed-", "message_id", "observed_last_receipt", "multiplier"))
    calls = []

    class Offline:
        def __init__(self, provider, profile, *, model):
            assert provider == "codex"

        def submit(self, prompt, remaining, cancelled):
            calls.append(json.loads(prompt))
            return Response(dict(dict.fromkeys(REPLY_FIELDS, "Controlled quality report."), expression=""), {}, 0.)

    options = {"provider_factory": Offline, "research_path": research}
    with pytest.raises(ValueError, match="Approve the exact"):
        ai_research.start(archive, session, "wrong", Event(), tmp_path, **options)
    assert calls == []
    digest = ai_research.approval_fingerprint(task, evidence)
    ai_research.start(archive, session, digest, Event(), tmp_path, **options)
    call, = calls
    assert call["evidence"] == evidence and "Capture completeness is unknown" in call["instruction"]
    with pytest.raises(ValueError, match="Approve the exact"):
        ai_research.start(archive, session, digest, Event(), tmp_path, **options)
    assert ai_research.latest_quality_review(archive, manifest["id"]) == session
    assert ai_research.verify_archive(archive, session, research_path=research)["status"] == "independently_reconstructed"
    assert ai_research.read(archive, session)["scientific_status"] == "unverified"
    assert ai_research.claim_reference(task, evidence, {"expression": "2*x+3"})["status"] == "rejected"

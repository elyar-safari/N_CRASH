from contextlib import closing
from dataclasses import replace
import json

import numpy as np
import pytest
from sklearn.metrics import log_loss

from n_crash import ai_research, round_id_research as study
from n_crash.research_data import Round, microseconds
from n_crash.storage import connect, initialize


def sample(identifier, start, available, session=1):
    return Round(identifier, start, start+1, available, 2.0, session)


def test_original_round_id_parsing_formats_and_missing():
    assert study.parse_id("feed-51000058") == ("numeric", 51000058)
    assert study.parse_id("feed-AB19") == ("unsupported alphanumeric", None)
    assert study.parse_id(None) == ("missing", None)
    for invalid in ("feed-01","feed-9007199254740992","feed--1","feed-1.1"):
        assert study.parse_id(invalid) == ("malformed", None)
    numeric, categories, interaction = study.identifier_features(51000058, -12, 7)
    assert numeric[1] == 8 and numeric[3] == -1
    assert categories[:3] == ["51", "58", "51"]
    assert interaction == "8/1"


def test_raw_repeats_across_istanbul_dates_and_session_resets(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    first = "2026-11-20T23:59:59.900+03:00"
    second = "2026-11-21T00:00:00.100+03:00"
    later = "2026-11-21T00:00:01.100+03:00"
    sealed_side = "2026-11-28T00:00:00+03:00"
    with closing(connect(capture)) as db, db:
        db.executemany("INSERT INTO capture_sessions VALUES (?, 'live', ?, NULL, 'closed')",
                       [(1, first), (2, second), (3, sealed_side)])
        db.executemany(
            "INSERT INTO rounds (session_id,round_id,first_seen,started,evidence) VALUES (?,?,?,?,'fixture')",
            [(1, "feed-199", first, first), (2, "feed-199", second, second),
             (2, "feed-101", later, later), (2, None, later, None),
             (3, "feed-101", sealed_side, sealed_side)],
        )
        assert study.raw_structure(db, None) == {
            "rows": 4, "formats": {"numeric": 3, "missing": 1},
            "multiple_capture_sessions": 1, "multiple_recorded_start_dates": 1,
        }

    rows = [sample("feed-199", microseconds(first), microseconds(first) + 1),
            sample("feed-102", microseconds(second), microseconds(second) + 1, session=2),
            sample("feed-101", microseconds(later), microseconds(later) + 1, session=2)]
    result = study.descriptive(rows, [199, 102, 101], np.zeros(3, dtype=int))
    assert result["day_boundary_decreases"] == result["session_boundary_decreases"] == 1
    assert result["same_day_session_pairs"] == result["decreases"] == 1


def test_partition_purges_cross_boundary_receipts_and_leaked_clock():
    fixture = [sample("feed-100", study.VALIDATION-5, study.VALIDATION),
               sample("feed-101", study.VALIDATION-4, study.VALIDATION-1),
               sample("feed-102", study.VALIDATION+100, study.VALIDATION+110),
               sample("feed-103", study.TEST-5, study.TEST),
               sample("feed-104", study.TEST+100, study.TEST+110)]
    clocks = [row.start - 1 for row in fixture]
    train, val, test = study.partitions(fixture, clocks)
    assert train.tolist() == [1]
    assert val.tolist() == [2]
    assert test.tolist() == [4]
    assert study.partitions(fixture, [*clocks[:-1], study.TEST-1])[2].size == 0


def test_history_lags_require_strict_earlier_same_session_receipts():
    rows = [sample("feed-11", 10, 100), sample("feed-12", 110, 120, session=2),
            sample("feed-13", 130, 140), sample("feed-14", 160, 170)]
    clocks = [5, 105, 100, 145]
    _, numerical, _, _, sources = study.history_features(rows, clocks, [11,12,13,14])
    assert sources[2]["latest_result"] is None
    assert sources[3]["latest_result"] == 140 and sources[3]["previous_id"] == 100
    assert numerical[3, 3] == 1


def test_score_references_and_seeded_block_inference():
    labels = np.array([0, 1, 2, 3, 4, 5])
    probabilities = np.eye(6) * .5 + 1 / 12
    log = study.row_log_loss(labels, probabilities)
    assert log.mean() == pytest.approx(log_loss(labels, probabilities, labels=range(6)))
    result = study.metrics(probabilities, np.zeros(6), labels, np.array([1,1.3,1.7,2.5,7,15]))
    assert result["multiclass_brier"] == pytest.approx(np.square(probabilities - np.eye(6)).sum(axis=1).mean())
    blocks = [np.arange(i,i+7) for i in range(0,28,7)]
    delta = np.full(28,.25)
    one = study.paired_uncertainty(delta, blocks, None, draws=40)
    assert one == study.paired_uncertainty(delta, blocks, None, draws=40)
    assert one["ci"] == [.25,.25]


def test_aggregate_preview_is_bounded_and_checked_against_frozen_report(tmp_path):
    # Synthetic report exercises the approval boundary without any stored observations.
    result = {
        "method": study.METHOD, "protocol_sha256": study.PROTOCOL,
        "development_cutoff": study.DEVELOPMENT_END, "dataset": study.DATASET,
        "dataset_sha256": "a" * 64, "classification": "INSUFFICIENT DATA",
        "structure": {"timing": {"verified": 2}},
        "models": {"example": {"status": "insufficient", "coverage": 0,
                               "partition": {"test": {"n": 2}}}},
        "associations": {"example": {"baseline": {"adjusted_p": 1.0}}},
        "private": {"first_id": "feed-1001", "source_path": "excluded"},
    }
    archive = tmp_path / "ai-research.sqlite3"
    digest = study.archive_review(archive, result)
    task = ai_research.Task("Round ID quality", "codex", "linear", max_calls=1, round_id_review=digest)
    with pytest.raises(ValueError):
        replace(task, max_calls=2).validate()
    session = ai_research.create(archive, task)
    preview = ai_research.read(archive, session)
    evidence = preview["evidence"]
    assert "fixture" not in evidence and "historical_summary" in evidence
    payload = json.dumps(evidence)
    assert 'feed-' not in payload and "source_path" not in payload
    assert evidence["historical_summary"]["classification"] == "INSUFFICIENT DATA"
    exact_prompt = json.loads(ai_research.research_prompt(task, session, "codex", 1, evidence, None))
    assert "methodology" in task.name.lower() or "overfitting" in exact_prompt["instruction"]
    assert ai_research.claim_reference(task, evidence, {"expression": ""})["status"] == "unverified"
    study.review_path(archive, digest).write_text("{}",encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        ai_research.outbound_evidence(task, archive_path=archive)


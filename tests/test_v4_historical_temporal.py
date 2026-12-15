from contextlib import closing
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from hashlib import file_digest
import json
from threading import Event

import pytest

from n_crash import experiments
from n_crash.calendar_features import GROUPS, historical_matrix
from n_crash.datasets import DEVELOPMENT_END, create_dataset
from n_crash.feed_rounds import store_cdp_rounds
from n_crash.historical_temporal import Match, align_sequences, heatmap, load_timeline, match_rounds
from n_crash.research_control import ResearchCancelled
from n_crash.research_data import Round, microseconds, utc_text
from n_crash.storage import connect, initialize, save_message
from n_crash.temporal_ablation import METHOD
from n_crash.v4_verification import verify
from n_crash.v4_reports import export


@pytest.fixture
def historical_capture(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    with closing(connect(path)) as db, db:
        observed = "2026-11-22T02:50:00+00:00"
        for session in (1, 2):
            db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,NULL,'temporal fixture')", (session, observed))
            db.execute("INSERT INTO connections VALUES (?,'fixture',NULL,'http://127.0.0.1/',?,NULL)", (session, observed))
        sequences = {1: 0, 2: 0}

        def record(session, identifier, start, multiplier, stage=True, received=None):
            origin = datetime.fromisoformat(start)
            for target, offset, delay in (("OnStage", -1, .25), ("OnStart", 0, .05), ("OnCrash", 1, .25)):
                if target == "OnStage" and not stage:
                    continue
                actual = origin + timedelta(seconds=offset)
                seen = received if received and target == "OnCrash" else (actual + timedelta(seconds=delay)).isoformat()
                body = json.dumps({"type": 1, "target": target,
                                   "arguments": [{"l": identifier, "ts": int(actual.timestamp() * 1000), "f": multiplier}]})
                sequences[session] += 1
                message = save_message(db, session, "fixture", sequences[session], seen, "incoming", body)
                normalized = db.execute("SELECT observed FROM raw_messages WHERE id=?", (message,)).fetchone()[0]
                store_cdp_rounds(db, session, message, normalized)

        record(1, 10, "2026-11-22T02:59:55+00:00", 1.25)
        record(1, 12, "2026-11-22T03:00:05+00:00", 3.5, False)
        record(1, 13, "2026-11-23T03:00:00+00:00", 6.25)
        record(2, 14, "2026-11-23T03:00:10+00:00", 7.5, received="2026-11-23T03:00:10.500000+00:00")
        record(1, 15, "2026-11-27T20:59:57+00:00", 2.0, received=DEVELOPMENT_END)
    return path


def test_time_matching_exact_boundaries_utc_and_timestamp_provenance(historical_capture):
    with historical_capture.open("rb") as handle:
        before = file_digest(handle, "sha256").hexdigest()
    timeline = load_timeline(historical_capture)
    assert timeline == load_timeline(historical_capture, DEVELOPMENT_END)
    with historical_capture.open("rb") as handle:
        assert file_digest(handle, "sha256").hexdigest() == before
    assert len(timeline.observations) == 4 and dict(timeline.missing)["announcement"] == 1
    settings = Match(group="clock", reference_time=time(6))
    exact, = match_rounds(timeline, settings)
    assert exact["round_id"] == "feed-13" and exact["multiplier"] == 6.25
    assert exact["istanbul_time"] == "2026-11-23T06:00:00+03:00"
    assert exact["utc_timestamp"] == "2026-11-23T03:00:00.000000+00:00"
    assert exact["previous_multiplier"] == 3.5 and exact["duration_seconds"] == 1
    assert exact["bet_count"] is None
    sides = replace(settings, tolerance_seconds=5, dates=(date(2026, 11, 22),))
    assert [row["delta_seconds"] for row in match_rounds(timeline, sides)] == [-5, 5]
    nearest, = match_rounds(timeline, replace(sides, nearest=True))
    assert nearest["round_id"] == "feed-10"
    assert not match_rounds(timeline, replace(sides, tolerance_seconds=4))
    stages = match_rounds(timeline, Match(timestamp="announcement"))
    assert {row["round_id"] for row in stages} == {"feed-10", "feed-13", "feed-14"}
    receipts = match_rounds(timeline, Match(timestamp="receipt"))
    assert receipts[-1]["utc_timestamp"] == "2026-11-23T03:00:10.500000+00:00"
    assert receipts[-1]["completion_receipt_message"] > 0 and receipts[-1]["completion_receipt_ordinal"] == 0
    with pytest.raises(ValueError, match="preregistered"):
        load_timeline(historical_capture, "2026-11-27T21:00:00.000001+00:00")
    cancellation = Event()
    cancellation.set()
    with pytest.raises(ResearchCancelled):
        match_rounds(timeline, settings, cancel=cancellation)


def test_calendar_selection_and_same_session_sequence_alignment(historical_capture):
    timeline = load_timeline(historical_capture)
    weekdays = Match(group="weekday", reference_date=date(2026, 11, 29), start_date=date(2026, 11, 1),
                     end_date=date(2026, 11, 30))
    sunday = match_rounds(timeline, weekdays)
    assert [row["round_id"] for row in sunday] == ["feed-10", "feed-12"]
    assert not match_rounds(timeline, replace(weekdays, time_range=(time(23), time(4))))
    months = match_rounds(timeline, Match(group="month", reference_date=date(2026, 11, 1)))
    assert len(months) == 4
    cells = heatmap(months, "weekday", 60, "single")
    assert cells[("1 Monday", 6)]["value"] is None and cells[("1 Monday", 6)]["count"] == 2
    mean = heatmap(months, "date", 60, "mean")[("2026-11-23", 6)]
    assert mean["value"] == (6.25 + 7.5) / 2 and len(mean["rows"]) == 2
    rows = align_sequences(timeline, ((1, "feed-12"), (1, "feed-13")), 2, "both")
    assert len(rows) == 10
    first = {item["position"]: item for item in rows[:5]}
    assert first[-2]["multiplier"] == 1.25 and first[-1]["missing"] and first[-1]["expected_round_id"] == "feed-11"
    assert first[1]["multiplier"] == 6.25 and first[2]["missing"]
    assert first[2]["expected_round_id"] == "feed-14"  # Different capture session.
    assert first[0]["interval_seconds"] is None
    assert first[1]["interval_seconds"] == 86395


def test_calendar_feature_releases_exclude_equal_and_late_receipts():
    origin = microseconds("2025-01-05T03:00:00+00:00")
    second = 1_000_000
    rounds = (Round("feed-1", origin, origin + second, origin + 10 * second, 4., 1),
              Round("feed-2", origin + 10 * second, origin + 11 * second, origin + 11 * second, 8., 1),
              Round("feed-3", origin + 20 * second, origin + 21 * second, origin + 21 * second, 2., 1))
    matrix, received = historical_matrix(rounds, lambda: None)
    calendar = dict(zip(GROUPS["calendar"], matrix["calendar"][0], strict=True))
    assert calendar["hour"] == 6 and calendar["weekday"] == 6 and calendar["weekend"] == 1
    assert calendar["hour_sin"] == pytest.approx(1.) and calendar["hour_cos"] == pytest.approx(0.)
    historical = [dict(zip(GROUPS["multipliers"], row, strict=True)) for row in matrix["multipliers"]]
    assert historical[1]["prior_same_minute_count"] == 0 and historical[2]["prior_same_minute_median"] == 6
    assert received == [None, None, origin + 11 * second]


def test_temporal_ridge_runs_as_an_immutable_experiment_with_independent_replay(tmp_path):
    capture, research = tmp_path / "capture.sqlite3", tmp_path / "research.sqlite3"
    initialize(capture)
    before = microseconds("2025-01-01T03:00:00+00:00")
    with closing(connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'synthetic temporal')", (utc_text(before),))
        db.execute("INSERT INTO connections VALUES (1,'temporal',NULL,'http://127.0.0.1/',?,NULL)", (utc_text(before),))
        for index in range(1, 101):
            start = before + index * 12_000_000
            score = 1. + ((index * 7) % 33) / 10
            end = start + 1_000_000
            db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence) VALUES (1,?,?,?,?,?,?)",
                       (f"feed-{index}", utc_text(start), utc_text(start), utc_text(end), score, "Game feed crash result"))
            body = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": index, "f": score}]})
            message = save_message(db, 1, "temporal", index, utc_text(end + 1_000_000), "incoming", body)
            db.execute("INSERT INTO round_events VALUES (1,?,?)", (f"feed-{index}", message))
    manifest = create_dataset(capture, research, cutoff=DEVELOPMENT_END)
    with pytest.raises(ValueError, match="frozen"):
        experiments.create(research, "Missing manifest", METHOD)
    job = experiments.create(research, "Temporal fixture", METHOD, dataset=manifest["id"])
    experiments.request(research, job, "queued")
    assert experiments.run_one(research) == job
    archive = experiments.read(research, job)
    assert archive["experiment"]["state"] == "completed"
    findings = archive["result"]["calculation"]["findings"]
    assert findings["coverage_positions"] == [100, 55, 18]
    assert {key for key, row in findings["arms"].items() if row["status"] == "Evaluated"} == set("ABDEI")
    assert all(len(findings["arms"][arm]["estimates"]) == 18 for arm in "ABDEI")
    assert all(len(findings["arms"][arm]["paired_loss"]["ci95"]) == 2 for arm in "ABDEI")
    assert set(findings["incremental_paired_loss"]) == {"A_to_E", "B_to_E", "E_to_I"}
    receipt = verify(research, job)
    assert receipt["passed"] and receipt["checks"]["independent_references"]
    destination = tmp_path / "temporal-report.json"
    export(research, job, destination)
    assert json.loads(destination.read_text(encoding="utf-8"))["summary"]["observations"] == 100

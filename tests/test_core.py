import json
from contextlib import closing

import pytest

from n_crash.analysis import completed, experiment, import_rounds, summarize, walk_forward
from n_crash.exporting import export
from n_crash.storage import SCHEMA_VERSION, backup, connect, initialize, parse, save_message, utc


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "capture.sqlite3"
    initialize(path)
    return path


def test_signalr_separation_and_redaction():
    raw, rows = parse('{"type":1,"target":"OnBets","arguments":[{"l":81000001,"q":[],"token":"x"}]}'
                      '\x1e{"type":6}\x1eunknown\x1e')
    assert "81000001" in raw and '"x"' not in raw
    assert [(p, t) for p, t, _ in rows] == [
        ("signalr-json", "OnBets"), ("signalr-json", None), ("opaque", None)
    ]
    assert rows[-1][2] is None
    assert parse("bad", retain_opaque=True)[1][0][-1] == "bad"
    assert parse(b"\x01", retain_opaque=True) == ("AQ==", [("binary", None, "AQ==")])
    assert parse('{"other":true}')[1][0][0] == "json"


def test_schema_duplicate_and_backup(database, tmp_path):
    initialize(database)
    with closing(connect(database)) as db, db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        now = utc()
        db.execute("INSERT INTO capture_sessions VALUES (1,'synthetic',?,NULL,'observing')", (now,))
        db.execute("INSERT INTO connections VALUES (1,'c','f','wss://example.test',?,NULL)", (now,))
        payload = '{"type":1,"target":"Unknown","arguments":[{"n":1}]}'
        assert save_message(db, 1, "c", 1, now, "incoming", payload)
        assert save_message(db, 1, "c", 1, now, "incoming", payload) is None
        assert save_message(db, 1, "c", 2, now, "incoming", payload)
        assert db.execute("SELECT count FROM protocol_schemas").fetchone()[0] == 2
        assert db.execute("SELECT observed FROM raw_messages").fetchone()[0] == now
        assert db.execute("SELECT count(*) FROM rounds").fetchone()[0] == 0
    csv = tmp_path / "export.csv"
    export(database, csv, ("", "", "Unknown", "Unknown", "", ""))
    assert len(csv.read_text().splitlines()) == 3
    output = tmp_path / "export.json"
    export(database, output, ("",) * 6)
    assert len(json.loads(output.read_text())) == 2
    copy = tmp_path / "backup.sqlite3"
    backup(database, copy)
    with closing(connect(copy)) as db:
        assert db.execute("SELECT count(*) FROM raw_messages").fetchone()[0] == 2
    with pytest.raises(FileExistsError):
        backup(database, copy)


def test_round_import_and_walk_forward(database, tmp_path):
    fixture = tmp_path / "synthetic.csv"
    fixture.write_text("round_id,started,crashed,multiplier,evidence\n" + "\n".join(
        f"{i},2026-01-01T00:{i:02}:00Z,2026-01-01T00:{i:02}:05Z,{1.5 if i % 2 else 3},synthetic"
        for i in range(40)
    ))
    session, count = import_rounds(database, fixture, "synthetic")
    assert count == 40
    with closing(connect(database)) as db:
        rows = completed(db, session)
        assert db.execute("SELECT source FROM capture_sessions").fetchone()[0] == "synthetic"
    result = summarize(rows, 2)
    assert result["median"] == 2.25 and result["at_or_above"]["2"] == 0.5
    assert result["above_threshold_streaks"] == {1: 20}
    results = experiment(database, session, 2)
    assert results["evaluated_rounds"] == 19
    assert results["brier_improvement"] > 0
    first, second = map(dict, rows[:2])
    first["crashed"] = second["started"]
    with pytest.raises(ValueError, match="nonoverlapping"):
        walk_forward([first, second], 2, minimum=0)


def test_failed_import_rolls_back(database, tmp_path):
    fixture = tmp_path / "bad.csv"
    fixture.write_text("round_id,started,crashed,multiplier,evidence\n"
                       "a,2026-01-01T00:00:00Z,2026-01-01T00:00:05Z,3,fixture\n"
                       "b,2026-01-01T00:00:00,2026-01-01T00:00:05Z,3,fixture\n")
    with pytest.raises(ValueError, match="UTC offset"):
        import_rounds(database, fixture, "recorded")
    with closing(connect(database)) as db:
        for table in ("capture_sessions", "rounds"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
from contextlib import closing

from n_crash.storage import SCHEMA


def test_migrate_version_one_without_losing_capture(tmp_path):
    path = tmp_path / "v1.sqlite3"
    with closing(connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.execute("PRAGMA user_version=1")
        db.execute("INSERT INTO capture_sessions VALUES (1,'recorded',?,NULL,'existing')", (utc(),))
    initialize(path)
    with closing(connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("SELECT status FROM capture_sessions").fetchone()[0] == "existing"
        assert db.execute("SELECT count(*) FROM resource_observations").fetchone()[0] == 0

def test_next_round_forecast_uses_unique_completed_feed_scores(tmp_path):
    from contextlib import closing
    from n_crash.analysis import next_round_forecast
    from n_crash.feed_rounds import HISTORY, LIVE
    from n_crash.storage import connect, initialize

    path = tmp_path / "forecast.sqlite3"
    initialize(path)
    observed = "2026-01-01T00:00:00+00:00"
    with closing(connect(path)) as db, db:
        db.executemany(
            "INSERT INTO capture_sessions (id,source,started,status) VALUES (?, ?, ?, 'stopped')",
            [(1, "live", observed), (2, "live", observed), (3, "synthetic", observed)],
        )
        db.executemany(
            """INSERT INTO rounds(session_id,round_id,first_seen,multiplier,evidence)
               VALUES (?,?,?,?,?)""",
            [(1, "feed-41", observed, 1.5, HISTORY), (2, "feed-41", observed, 2.5, LIVE),
             (2, "feed-42", observed, 3.0, LIVE), (3, "feed-43", observed, 1.0, LIVE),
             (2, "feed-44", "2099-01-01T00:00:00+00:00", 1.0, HISTORY)],
        )
    result = next_round_forecast(path, 2)
    assert result["unique_completed_rounds"] == 2
    assert result["latest_completed_round_id"] == 42
    assert result["chance_of_reaching_threshold_percent"] == 75
    assert result["estimated_multiplier"] == 2.75

def test_feed_learning_scores_each_new_result_before_training_on_it():
    from n_crash.analysis import feed_validation

    scores = (1.0, 3.0) * 60
    before = feed_validation(scores, 2)
    hit = feed_validation(scores + (3.0,), 2)
    miss = feed_validation(scores + (1.0,), 2)
    assert hit["evaluated_rounds"] == before["evaluated_rounds"] + 1
    assert miss["evaluated_rounds"] == hit["evaluated_rounds"]
    assert hit["next_probability_by_previous_outcome"][1] > miss["next_probability_by_previous_outcome"][1]
    assert hit["candidate"]["brier"] > miss["candidate"]["brier"]
    assert hit["recent"]["rounds"] == 100

def test_multiplier_model_uses_previous_outcome_when_it_reliably_improves_error():
    from n_crash.analysis import multiplier_model

    estimate, baseline, method, validation = multiplier_model((1.91, 2.50) * 100)
    assert estimate == 1.91
    assert baseline == 2.21 or baseline == 2.20
    assert method == "Previous-round median model"
    assert validation["learned_mae"] == 0
    assert validation["baseline_mae"] > 0

def test_high_round_report_scores_only_after_warmup():
    from datetime import datetime, timedelta, timezone
    from n_crash.analysis import high_round_analysis

    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rounds = []
    for index in range(360):
        started = origin + timedelta(seconds=index * 10)
        rounds.append((started.isoformat(), (started + timedelta(seconds=3)).isoformat(),
                       10.0 if index % 5 == 0 else 1.0))
    five, ten, twenty = high_round_analysis(tuple(rounds))
    assert five["hits"] == ten["hits"] == 72
    assert twenty["hits"] == 0
    assert ten["scored"] == 108
    assert ten["learned_brier"] < ten["baseline_brier"]


def test_streak_discovery_keeps_candidate_selection_out_of_later_rounds():
    from datetime import datetime, timedelta, timezone
    from n_crash.analysis import apply_streak_forecast, discover_streak_patterns

    clock = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def timed(values):
        for index, value in enumerate(values):
            start = clock + timedelta(seconds=index * 10)
            yield start.isoformat(), (start + timedelta(seconds=3)).isoformat(), value

    repeating = (1.5, 1.5, 3.0, 6.0, 5.0, 2.0) * 180
    stable = discover_streak_patterns(tuple(timed(repeating)))
    changed = discover_streak_patterns(tuple(timed(repeating[:756] + (1.5,) * 324)))
    assert [row["pattern"] for row in stable["candidates"]] == [
        row["pattern"] for row in changed["candidates"]
    ]
    assert stable["test_baseline_hits"] == 54
    best = stable["candidates"][0]
    assert best["test_count"] == best["test_hits"] == 54
    assert best["adjusted_p"] < 0.05
    assert changed["candidates"][0]["adjusted_p"] is None

    forecast = dict(
        estimated_multiplier=2.5, multiplier_method="Historical median",
        over_five_baseline=1 / 6, over_five_probability=1 / 6, streak_probability_used=False,
    )
    apply_streak_forecast(forecast, tuple(timed(repeating[:-3])))
    assert forecast["streak_pattern"] == "LA"
    assert forecast["streak_probability_used"] is True
    assert forecast["over_five_probability"] > 0.8
    assert forecast["estimated_multiplier"] == 4.25
    assert forecast["multiplier_method"] == "Streak-adjusted median"


def test_streak_windows_exclude_missing_rounds_and_use_strict_over_five():
    from datetime import datetime, timedelta, timezone
    from n_crash.analysis import streak_segments, streak_test_counts

    clock = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rounds = []
    for values in ((1.0,) * 9 + (5.0, 6.0), (2.0, 7.0)):
        for value in values:
            rounds.append((clock.isoformat(), (clock + timedelta(seconds=3)).isoformat(), value))
            clock += timedelta(seconds=10)
        clock += timedelta(minutes=2)

    first, second = streak_segments(rounds)
    assert first == "L" * 9 + "MH"
    assert second == "MH"
    total, hits, counts = streak_test_counts(((first[:9], first[9:]), ("", second)), ("LL", "LA"))
    assert (total, hits, counts) == (2, 1, [[1, 0], [1, 1]])


def test_same_time_comparison_uses_local_round_start_and_handles_midnight():
    from n_crash.analysis import compare_rounds_by_time

    rounds = (
        ("2026-11-24T00:59:59+00:00", "", 20),
        ("2026-11-24T01:00:00+00:00", "", 2),
        ("2026-11-24T04:59:59+00:00", "", 5),
        ("2026-11-24T05:00:00+00:00", "", 50),
        ("2026-11-24T20:30:00+00:00", "", 1),
        ("2026-11-24T21:30:00+00:00", "", 8),
        ("2026-11-25T01:05:00+00:00", "", 7),
        ("2026-11-26T05:00:00+00:00", "", 9),
    )
    assert compare_rounds_by_time(rounds, 240, 480) == (
        ("2026-11-26", 0, None, 0, 0),
        ("2026-11-25", 1, 7, 1, 1),
        ("2026-11-24", 2, 3.5, 2, 0),
    )
    assert compare_rounds_by_time(rounds, 1380, 60) == (
        ("2026-11-26", 0, None, 0, 0),
        ("2026-11-25", 0, None, 0, 0),
        ("2026-11-24", 2, 4.5, 1, 1),
    )
    midnight = (
        ("2026-11-24T20:59:58.999+00:00", "", 9),
        ("2026-11-24T20:59:59+00:00", "", 4),
        ("2026-11-24T21:00:00.999+00:00", "", 2),
        ("2026-11-24T21:00:01+00:00", "", 7),
    )
    assert compare_rounds_by_time(midnight, 1439, 0, start_second=59) == (
        ("2026-11-25", 0, None, 0, 0),
        ("2026-11-24", 1, 4, 1, 0),
    )
    assert compare_rounds_by_time(midnight, 1439, 0, start_second=59, end_second=1) == (
        ("2026-11-25", 0, None, 0, 0),
        ("2026-11-24", 2, 3, 2, 0),
    )


def test_log_chart_shape_adjusts_only_when_later_observations_support_it():
    from datetime import datetime, timedelta, timezone

    from n_crash.analysis import apply_log_chart_forecast, log_chart_report, log_chart_shapes

    shape = log_chart_shapes([1.48, 2.87, 3.59, 21.67, 4.49, 2.46])[0]
    assert shape == "Three rises, then two falls from a spike"
    clock = datetime(2026, 1, 1, tzinfo=timezone.utc)
    values = ((1.1, 1.3, 1.6, 8.0, 4.0, 2.0, 10.0, 1.0) * 180)[:-2]

    def chart_report(values):
        rounds = []
        for index, value in enumerate(values):
            start = clock + timedelta(seconds=index * 10)
            rounds.append((start.isoformat(), (start + timedelta(seconds=3)).isoformat(), value))
        return log_chart_report(tuple(rounds))

    base = dict(
        estimated_multiplier=1.8, multiplier_method="Historical median",
        over_five_baseline=0.25, over_five_probability=0.25, streak_probability_used=False,
        log_chart_probability_used=False,
    )
    forecast = base.copy()
    apply_log_chart_forecast(forecast, chart_report(values))
    assert forecast["log_chart_pattern"] == shape
    assert forecast["log_chart_probability_used"]
    assert forecast["over_five_probability"] > 0.8
    assert forecast["estimated_multiplier"] > 1.8

    changed = list(values)
    for index in range(6, len(changed), 8):
        if index >= 1010:
            changed[index] = 1.5
    forecast = base.copy()
    apply_log_chart_forecast(forecast, chart_report(changed))
    assert forecast["log_chart_pattern"] == shape
    assert not forecast["log_chart_probability_used"]
    assert forecast["estimated_multiplier"] == 1.8


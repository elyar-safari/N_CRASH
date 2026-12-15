from contextlib import closing
from datetime import date
from hashlib import sha256
import json

from n_crash import experiments, registry_eval
from n_crash.automatic_discovery import Configuration as DiscoveryConfiguration, METHOD as DISCOVERY
from n_crash.datasets import create_dataset
from n_crash.discovery_archive import register
from n_crash.feed_rounds import LIVE
from n_crash.historical_temporal import heatmap
from n_crash.registry_features import POINT, PROBABILITY
from n_crash.registry_history import formula_errors, groups, open_study, ranking
from n_crash.research_data import microseconds, utc_text
from n_crash.storage import connect, initialize, save_message
from n_crash.v4_verification import verify
from tests.test_v4_registry_evaluation import frozen_registry_fixture


def execute(path, method, dataset, config):
    identifier = experiments.create(path, "Final formula fixture", method, dataset=dataset["id"], config=config)
    experiments.request(path, identifier, "queued")
    assert experiments.run_one(path) == identifier
    result = experiments.read(path, identifier)
    assert result["experiment"]["state"] == "completed", result["events"]
    return identifier, result


def test_versioned_matched_families_and_archived_calendar_errors(tmp_path):
    capture, path, dataset, _, _ = frozen_registry_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    config = registry_eval.Configuration(((POINT, "1"), (PROBABILITY, "offline-research-2"),
                                        ("model:Trimmed moving average", "1")), threshold=2.2,
                                        evaluation_version=registry_eval.FEATURE_VERSION,
                                        feature_groups=("multipliers", "calendar", "round"))
    key, archive = execute(path, registry_eval.METHOD, dataset, config)
    receipt = verify(path, key)
    assert receipt["passed"], receipt["checks"]
    current, checked = open_study(path, key)
    assert current["result_sha256"] == archive["result_sha256"] == receipt["result_sha256"]
    point, probability = (groups(current)[domain] for domain in ("multiplier", "probability"))
    assert point["dataset"]["holdout_sha256"] == probability["dataset"]["holdout_sha256"]
    assert point["candidates"][1]["status"] == "Unavailable"
    assert len([row for row in receipt["references"] if "numerical reconstruction" in row["check"] and row["passed"]]) == 2
    result = ranking(current, checked, "probability", "Log loss", version="offline-research-2", group="calendar",
                     dataset=dataset["id"], start=date(2025, 6, 1), end=date(2025, 6, 1), status="Reproducible")
    assert result["rows"] == len(probability["holdout_observations"])
    assert len(result["scores"]) == 1
    assert not ranking(current, checked, "probability", "Brier", group="missing")["scores"]
    assert not ranking(current, checked, "probability", "Brier", dataset="different")["scores"]
    assert not ranking(current, checked, "probability", "Brier", status="Scientifically validated")["scores"]
    rows = [{"round_id": row["round_id"], "started": row["started"], "session_id": row["session_id"],
             "multiplier": row["actual"], "date": "2025-06-01", "weekday": "Sunday",
             "istanbul_time": row["started"], "complete_timestamps": True} for row in point["holdout_observations"]]
    invalid = dict(rows[0], multiplier=99.)
    evidence = formula_errors(current, [invalid, *rows[1:]], point["candidates"][0]["id"])
    assert evidence["matched_rows"] == len(rows) - 1
    cells = heatmap([invalid, *evidence["rows"]], "date", 1440, "formula_mae")
    cell = next(iter(cells.values()))
    assert cell["scored"] == len(rows) - 1 and cell["count"] == len(rows)
    assert sha256(capture.read_bytes()).hexdigest() == before


def periodic_fixture(capture, first, first_id):
    initialize(capture)
    start = microseconds(first)
    with closing(connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES(1,'live',?,NULL,'synthetic known calendar fixture')", (first,))
        db.execute("INSERT INTO connections VALUES(1,'fixture',NULL,'local',?,NULL)", (first,))
        for index in range(240):
            stamp = start + index * 60_000_000
            observed = utc_text(stamp + 2_000_000)
            actual = 1 + (index % 60) * .125
            feed = first_id + index
            key = f"feed-{feed}"
            db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence) "
                       "VALUES(1,?,?,?,?,?,?)", (key, utc_text(stamp), utc_text(stamp), utc_text(stamp + 1_000_000), actual, LIVE))
            message = save_message(db, 1, "fixture", index, observed, "incoming",
                                   json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": feed, "f": actual}]}))
            db.execute("INSERT INTO round_events VALUES(1,?,?)", (key, message))


def test_discovery_cross_fixture_uses_frozen_fit_and_refuses_overlap(tmp_path):
    origin, separate = tmp_path / "origin.sqlite3", tmp_path / "separate.sqlite3"
    path = tmp_path / "research.sqlite3"
    periodic_fixture(origin, "2025-06-01T06:00:00+00:00", 1000)
    periodic_fixture(separate, "2025-06-02T06:00:00+00:00", 2000)
    first = create_dataset(origin, path)
    second = create_dataset(separate, path)
    origin_id, archive = execute(path, DISCOVERY, first, DiscoveryConfiguration(fixture=None, groups=("calendar",)))
    assert verify(path, origin_id)["passed"]
    item = archive["result"]["calculation"]["findings"]["candidates"][0]
    assert item["mae"] < 1e-8
    formula = register(path, origin_id, item["identity"])
    config = registry_eval.Configuration(((formula, 1),), evaluation_version=registry_eval.FEATURE_VERSION)
    reject, rejected = execute(path, registry_eval.METHOD, first, config)
    assert "nonoverlapping" in groups(rejected)["multiplier"]["candidates"][0]["reason"]
    assert not verify(path, reject)["passed"]
    replay, evaluated = execute(path, registry_eval.METHOD, second, config)
    row = groups(evaluated)["multiplier"]["candidates"][0]
    assert row["parameters"]["coefficients"] == item["coefficients"]
    assert row["source_result_sha256"] == archive["result_sha256"]
    assert verify(path, replay)["passed"]
    assert experiments.read(path, origin_id)["result_sha256"] == archive["result_sha256"]

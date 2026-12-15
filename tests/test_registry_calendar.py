from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from math import log
import json

import numpy as np
import pytest

from n_crash import adaptive_time, registry_calendar, registry_eval
from n_crash.datasets import create_dataset, load_dataset
from n_crash.feed_rounds import LIVE
from n_crash.model_provenance import state_digest
from n_crash.optimizer_evidence import receipt
from n_crash.registry_history import groups, open_study
from n_crash.research_data import Round, microseconds, split_indices, utc_text
from n_crash.storage import connect, initialize, save_message
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute


def calendar_fixture(tmp_path, *, constant_multiplier=None, multiplier_at=None, announcements=False, days=14):
    capture = tmp_path / "capture.sqlite3"
    research = tmp_path / "research.sqlite3"
    initialize(capture)
    start = microseconds("2025-06-01T06:00:00+00:00")
    with closing(connect(capture)) as db, db:
        for day in range(days):
            base = start + day * 86_400_000_000
            first = utc_text(base)
            session = day + 1
            db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,NULL,'disposable calendar fixture')", (session, first))
            db.execute("INSERT INTO connections VALUES (?,'calendar',NULL,'local',?,NULL)", (session, first))
            for index in range(80):
                bucket, position = divmod(index, 20)
                stamp = base + (bucket * 900 + position * 12) * 1_000_000
                started, crashed, observed = map(utc_text, (stamp, stamp + 1_000_000, stamp + 2_000_000))
                feed = day * 80 + index + 1
                multiplier = 1.2 + (.05 + .11 * bucket) * (day + 1) + .08 * ((index + day) % 9)
                if constant_multiplier is not None:
                    multiplier = constant_multiplier
                elif multiplier_at is not None:
                    multiplier = multiplier_at(index)
                key = f"feed-{feed}"
                db.execute("INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence) "
                           "VALUES (?,?,?,?,?,?,?)", (session, key, started, started, crashed, multiplier, LIVE))
                if announcements:
                    sent = utc_text(stamp - 500_000)
                    received = utc_text(stamp + 100_000 if index % 10 == 0 else stamp - 400_000)
                    stage = json.dumps({"type": 1, "target": "OnStage", "arguments": [{"l": feed, "ts": (stamp - 500_000) // 1000}]})
                    stage_id = save_message(db, session, "calendar", 100 + index, received, "incoming", stage)
                    db.execute("INSERT INTO round_stages(session_id,round_id,server_time,observed,message_id) VALUES (?,?,?,?,?)",
                               (session, key, sent, received, stage_id))
                payload = json.dumps({"type": 1, "target": "OnCrash", "arguments": [{"l": feed, "f": multiplier}]})
                event = save_message(db, session, "calendar", index, observed, "incoming", payload)
                db.execute("INSERT INTO round_events VALUES (?,?,?)", (session, key, event))
    return capture, research, create_dataset(capture, research)


def configuration(*, window=None, minutes=15, days=2, features=registry_calendar.GROUPS,
                  version=registry_eval.CALENDAR_VERSION):
    return registry_eval.Configuration(tuple((key, "1") for key in registry_calendar.MODELS),
                                       evaluation_version=version, feature_groups=features, evaluation_window=window or {},
                                       window_minutes=minutes, recent_days=days)


def records(archive):
    return {row["method"]: row for row in groups(archive)["multiplier"]["candidates"]}


def scoring_window():
    return {"timestamp": "completion", "clock": "09:15:25", "tolerance_seconds": 25}


def test_calendar_contracts_rebuild_training_design_and_replay_frozen_holdout(tmp_path):
    capture, path, dataset = calendar_fixture(tmp_path)
    before = sha256(capture.read_bytes()).hexdigest()
    job, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, full = execute(path, registry_eval.METHOD, dataset, configuration())
    _, changed = execute(path, registry_eval.METHOD, dataset, configuration(minutes=30, days=1))
    _, rounds = load_dataset(path, dataset["id"])
    subset = groups(archive)["multiplier"]["holdout_round_ids"]
    holdout = groups(full)["multiplier"]["holdout_round_ids"]
    assert 2 < len(subset) < len(holdout) == len(split_indices(rounds)[0]["holdout"])
    assert not set(subset).intersection(rounds[i].identifier for i in split_indices(rounds)[0]["train"])
    unfiltered, other_policy = records(full), records(changed)
    for model, row in records(archive).items():
        assert row["status"] == "Evaluated", row["reason"]
        assert row["feature_contract"]["version"] == registry_calendar.CONTRACT_VERSION
        assert row["parameter_sha256"] == unfiltered[model]["parameter_sha256"]
        evidence = row["training_inputs"]
        assert evidence["training_sha256"] == other_policy[model]["training_inputs"]["training_sha256"]
        assert evidence["train"] != other_policy[model]["training_inputs"]["train"]
        assert evidence["imputed_training_design"] == unfiltered[model]["training_inputs"]["imputed_training_design"]
        assert evidence["train"]["missing_count"] > 0 and evidence["imputed_training_design"]["missing_count"] == 0
        lookup = dict(zip(holdout, unfiltered[model]["holdout"]["point_estimates"], strict=True))
        np.testing.assert_allclose(row["holdout"]["point_estimates"], [lookup[key] for key in subset], rtol=1e-12, atol=1e-12)
        if model == "Calendar Gaussian process":
            assert evidence["train"]["shape"][0] > 256
            assert len(row["parameters"]["centers"]) == 256
            assert row["convergence"]["optimization"]["stopping"]["status"] == "fixed_kernel_cholesky"
        else:
            assert row["parameters"]["modulation_limit"] == .5
    proof = verify(path, job)
    assert proof["passed"], [row for row in proof["references"] if not row["passed"]]
    assert len([row for row in proof["references"] if "transformed training inputs" in row["check"] and row["passed"]]) == 2
    assert open_study(path, job)[0]["result_sha256"] == archive["result_sha256"]
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_clock_reference_uses_earlier_dates_and_excludes_equal_time_receipts():
    def observation(name, start, value, *, receipt_time=None, session=1):
        started = microseconds(start)
        receipt_us = microseconds(receipt_time) if receipt_time else started + 2_000_000
        return Round(name, started, started + 1_000_000, receipt_us, value, session)

    first = "2025-06-03T09:00:20+03:00"
    rows = [observation("older", "2025-06-01T09:00:00+03:00", 2.),
            observation("recent", "2025-06-02T09:00:00+03:00", 4.),
            observation("delayed", "2025-06-02T09:00:12+03:00", 16., receipt_time=first),
            observation("other bucket", "2025-06-02T09:15:00+03:00", 500.),
            observation("same day", "2025-06-03T09:00:12+03:00", 100., session=2),
            observation("boundary", first, 1.2, session=2),
            observation("after", "2025-06-03T09:00:30+03:00", 1.4, session=2)]
    settings = {"window_minutes": 15, "recent_days": 1}
    independent = registry_calendar.reference_matrix(rows, settings, lambda: None)
    production = registry_calendar.fit_matrix(rows, configuration(days=1), lambda: None)
    np.testing.assert_array_equal(independent, production)
    recent = registry_calendar.COLUMNS.index("same_clock_recent_log")
    shift = registry_calendar.COLUMNS.index("same_clock_date_shift")
    assert independent[5, recent] == pytest.approx(log(4.))
    assert independent[5, shift] == pytest.approx(log(4.) - log(2.))
    assert independent[6, recent] == pytest.approx((log(4.) + log(16.)) / 2)


def test_calendar_references_reject_tampered_training_and_scores_without_fitting(tmp_path, monkeypatch):
    _, path, dataset = calendar_fixture(tmp_path)
    _, archive = execute(path, registry_eval.METHOD, dataset, configuration(window=scoring_window()))
    _, rounds = load_dataset(path, dataset["id"])

    def unexpected_fit(*args, **kwargs):
        pytest.fail("Independent calendar replay attempted to call a fitter or its design builder.")

    monkeypatch.setattr(adaptive_time, "smoothed", unexpected_fit)
    monkeypatch.setattr(adaptive_time, "temporal_matrix", unexpected_fit)

    def check(result):
        return registry_eval.references(result["result"]["calculation"], rounds, 2., lambda: None, research=path)

    assert all(row["passed"] for row in check(archive))
    tampered = deepcopy(archive)
    rows = records(tampered)
    gaussian = rows["Calendar Gaussian process"]
    gaussian["parameters"]["weights"][0] += .2
    gaussian["parameter_sha256"] = state_digest(gaussian["parameters"])
    optimizer = gaussian["convergence"]["optimization"]
    stopping = dict(optimizer["stopping"], state_sha256=gaussian["parameter_sha256"])
    gaussian["convergence"]["optimization"] = receipt(optimizer["kind"], optimizer["settings"], stopping)
    coefficients = rows["Time-varying calendar coefficients"]
    coefficients["holdout"]["point_estimates"][0] += .25
    optimizer = coefficients["convergence"]["optimization"]
    optimizer["settings"]["transformed_fit_inputs"]["design"]["values_sha256"] = "0" * 64
    coefficients["convergence"]["optimization"] = receipt(optimizer["kind"], optimizer["settings"], optimizer["stopping"])
    failures = {row["check"] for row in check(tampered) if not row["passed"]}
    assert {"Calendar Gaussian process optimizer evidence and transformed training inputs",
            "Time-varying calendar coefficients optimizer evidence and transformed training inputs",
            "Time-varying calendar coefficients independent numerical reconstruction"} <= failures


def test_calendar_incompatible_groups_and_v6_preserve_the_fixed_contract(tmp_path):
    _, path, dataset = calendar_fixture(tmp_path)
    _, rejected = execute(path, registry_eval.METHOD, dataset, configuration(features=("calendar", "round")))
    assert all(row["status"] == "Unavailable" and "requires Prior multipliers and Istanbul calendar" in row["reason"]
               for row in records(rejected).values())
    _, earlier = execute(path, registry_eval.METHOD, dataset, configuration(version=registry_eval.POINT_SEQUENCE_VERSION))
    assert all(row["status"] == "Unavailable" and "original fixed input" in row["reason"]
               for row in records(earlier).values())

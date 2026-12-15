from contextlib import closing
import json

import pytest

from n_crash import experiments, registry_eval
from n_crash.datasets import create_dataset, load_dataset
from n_crash.registry_history import groups
from n_crash.registry_models import METHODS
from n_crash.registry_window import preview
from n_crash.research_data import microseconds, split_indices, utc_text
from n_crash.storage import connect, save_message
from n_crash.v4_verification import verify
from tests.test_final_formula_integration import execute
from tests.test_v4_registry_evaluation import frozen_registry_fixture


@pytest.mark.parametrize("key", list(METHODS))
def test_extended_contract_reconstructs_archived_outputs(tmp_path, key):
    _, research, dataset, _, _ = frozen_registry_fixture(tmp_path)
    methods = ("offline-research-2" if key.startswith("probability:") else "1")
    groups_used = () if METHODS[key].univariate else ("multipliers", "calendar", "round")
    options = registry_eval.Configuration(((key, methods),), evaluation_version=registry_eval.WINDOW_VERSION,
                                          feature_groups=groups_used)
    job, archive = execute(research, registry_eval.METHOD, dataset, options)
    row, = groups(archive)[METHODS[key].domain]["candidates"]
    assert row["status"] == "Evaluated", row
    assert row["convergence"]["optimization"]["stopping"]["status"]
    assert row["model_objective"]
    assert row["training_inputs"]["training_response"]["shape"]
    assert verify(research, job)["passed"]


def test_frozen_window_filters_only_holdout_and_verifies_selected_clocks(tmp_path):
    _, research, dataset, _, _ = frozen_registry_fixture(tmp_path)
    window = {"timestamp": "receipt", "first_date": "2025-06-01", "last_date": "2025-06-02",
              "dates": ["2025-06-01", "2025-06-03"], "clock": "14:15:02", "tolerance_seconds": 180}
    scope = preview(research, dataset["id"], window)
    assert 2 < scope["matched_rows"] < scope["locked_holdout"]
    config = registry_eval.Configuration((("model:Huber regression", "1"),), evaluation_version=registry_eval.WINDOW_VERSION,
                feature_groups=("multipliers",), evaluation_window=window)
    job, archive = execute(research, registry_eval.METHOD, dataset, config)
    findings = archive["result"]["calculation"]["findings"]
    assert findings["evaluation_window"] == scope
    group = findings["comparisons"]["multiplier"]
    assert len(group["holdout_observations"]) == scope["matched_rows"]
    assert all(item["matched_utc"] != item["started"] and item["timestamp_type"] == "receipt"
               for item in group["holdout_observations"])
    _, rounds = load_dataset(research, dataset["id"])
    train = split_indices(rounds)[0]["train"]
    assert all(item["round_id"] not in {rounds[i].identifier for i in train} for item in group["holdout_observations"])
    assert verify(research, job)["passed"]
    assert preview(research, dataset["id"], {"timestamp": "announcement"})["missing_timestamps"] == scope["locked_holdout"]


def test_announcements_are_frozen_and_older_manifest_never_inherits_live_clocks(tmp_path):
    capture, research, older, _, _ = frozen_registry_fixture(tmp_path)
    started = microseconds("2025-06-01T10:00:00+00:00") + 415 * 12_000_000
    declared = utc_text(started - 500_000)
    payload = json.dumps({"type": 1, "target": "OnStage", "arguments": [{"l": 415, "ts": (started - 500_000)//1000}]})
    with closing(connect(capture)) as db, db:
        message = save_message(db, 1, "registry-test", 3001, declared, "incoming", payload)
        db.execute("""INSERT INTO round_stages(session_id,round_id,server_time,observed,message_id)
                      VALUES(1,'feed-415',?,?,?)""", (declared, declared, message))
    frozen = create_dataset(capture, research)
    old_scope, new_scope = [preview(research, item["id"], {"timestamp": "announcement"}) for item in (older, frozen)]
    assert old_scope["matched_rows"] == 0
    assert new_scope["matched_rows"] == 1 and new_scope["missing_timestamps"] == new_scope["locked_holdout"] - 1
    with closing(connect(capture)) as db, db:
        db.execute("DELETE FROM round_stages WHERE round_id='feed-415'")
    assert preview(research, frozen["id"], {"timestamp": "announcement"}) == new_scope


def test_descriptive_statistics_use_unequal_samples_and_reproducible_controls():
    from datetime import datetime, timedelta, timezone

    from n_crash.historical_diagnostics import diagnose
    rows = []
    for day, count in ((1, 31), (2, 65)):
        today = datetime(2025, 5, day, 12, tzinfo=timezone.utc)
        for index in range(count):
            rows.append({"session_id": day, "round_id": str(index),
                         "started": (today + timedelta(minutes=index)).isoformat(),
                         "multiplier": 1. + ((index % 19) / 5)**3 + day, "date": today.date().isoformat()})
    evidence = diagnose(rows)
    assert evidence == diagnose(list(reversed(rows)))
    assert evidence["distribution"]["used"] == [31, 65]
    assert evidence["distribution"]["reference_agrees"]
    assert evidence["correlations"]["Adjacent selected rounds within a session"]["eligible"] == 94
    assert all(item.get("holm_p", 0) >= item.get("rotation_p", 0) for item in evidence["correlations"].values())
    assert evidence["independent_synthetic_control"]["reference_agrees"]

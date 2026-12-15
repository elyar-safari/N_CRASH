from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from n_crash.comparison_diagnostics import LEGACY_VERSION, build_receipt, export_receipt
from n_crash.model_provenance import state_digest
from n_crash.research import CATALOG_VERSION, save_run
from n_crash.storage import initialize


def test_immutable_filtered_comparison_preserves_tails_and_verifies_export(tmp_path):
    capture = tmp_path / "comparison.sqlite3"
    initialize(capture)
    origin = datetime(2025, 3, 1, tzinfo=timezone.utc)
    rounds = [{"round_id": f"synthetic-{i}", "session_id": 1 + (i >= 9),
               "started": (origin + timedelta(minutes=i)).isoformat(), "actual": 10.}
              for i in range(18)]
    observations = [rounds[index] for index in range(18) if index != 8]
    predictions = [11.] * len(rounds)
    predictions[0], predictions[-1] = 1., 100_010.
    original = save_run(capture, {"status": "completed", "synthetic": True,
                         "dataset": {"sha256": state_digest(rounds), "cutoff": "2025-03-02T00:00:00+00:00"},
                         "holdout_observations": rounds,
                         "holdout_round_ids": [row["round_id"] for row in rounds],
                         "candidates": [
                             {"id": "constant", "holdout": {"point_estimates": [10.] * len(rounds)}},
                             {"id": "tailed", "holdout": {"point_estimates": predictions}},
                             {"id": "constant-error", "holdout": {"point_estimates": [12.] * len(rounds)}},
                         ]}, {}, CATALOG_VERSION)
    before = sha256(capture.read_bytes()).hexdigest()
    selected = [i for i in range(len(rounds)) if i != 8]
    report = build_receipt(capture, original["id"], selected, ["constant", "tailed", "constant-error"], "constant",
                           unit="absolute", limit=0.)
    assert report["source_record_sha256"]
    assert report["source_scope"] == "Synthetic fixture"
    assert report["selected_round_ids"] == [row["round_id"] for row in observations]
    assert report["histogram"]["edges"][0] == -9.
    assert report["histogram"]["edges"][-1] == 100_000.
    assert report["histogram"]["counts"]["tailed"][0] == 16
    assert report["histogram"]["counts"]["tailed"][-1] == 1
    assert all(sum(counts) == 17 for counts in report["histogram"]["counts"].values())
    paired = report["paired_uncertainty"]
    assert paired["session_boundaries_recorded"] and paired["block_count"] == 6
    assert paired["comparisons"]["constant-error"] == {"mae_difference": 2., "interval_95": [2., 2.]}
    assert report["formulas"]["constant"]["coverage"][0]["wilson_95"] == pytest.approx([.815676, 1.], abs=1e-5)
    assert report["formulas"]["tailed"]["coverage"][0]["within"] == 0

    target = tmp_path / "verified.json"
    export_receipt(capture, target, report)
    saved = json.loads(target.read_text(encoding="utf-8"))
    assert saved == report
    assert state_digest({key: value for key, value in saved.items() if key != "receipt_sha256"}) == saved["receipt_sha256"]
    modified = deepcopy(report)
    modified["histogram"]["counts"]["tailed"][0] = 14
    with pytest.raises(ValueError, match="did not reproduce"):
        export_receipt(capture, target.with_name("rejected.json"), modified)
    with pytest.raises(FileExistsError):
        export_receipt(capture, target, report)
    with pytest.raises(ValueError, match="match.*archived"):
        build_receipt(capture, original["id"], [22], ["constant"], "constant", unit="relative", limit=10.)
    assert sha256(capture.read_bytes()).hexdigest() == before


def test_historical_slices_reconcile_dates_multipliers_and_exclusions(tmp_path):
    capture = tmp_path / "historical.sqlite3"
    initialize(capture)
    timestamps = ("2025-03-01T20:59:00+00:00", "2025-03-01T21:00:00+00:00", None,
                  "2025-03-02T00:00:00+00:00", "2025-03-02T01:00:00+00:00", "2025-03-02T02:00:00+00:00")
    outcomes = (1.5, 2., 6., 10., None, 1.9)
    observations = [{"round_id": f"fixture-{index}", "started": started, "actual": actual}
                    for index, (started, actual) in enumerate(zip(timestamps, outcomes, strict=True))]
    forecasts = {"reference": [1.5, 2., 6., 10., None, 1.9], "compared": [1.6, 2.2, 6.05, None, None, 1.9]}
    record = {"status": "completed", "synthetic": True, "holdout_observations": observations,
              "dataset": {"sha256": state_digest(observations), "cutoff": "2025-03-03T00:00:00+00:00"},
              "candidates": [{"id": key, "holdout": {"point_estimates": trace}} for key, trace in forecasts.items()]}
    run = save_run(capture, record, {}, CATALOG_VERSION)
    after_cutoff = save_run(capture, {**record, "dataset": dict(record["dataset"], cutoff="2026-11-28T00:00:00+00:00")},
                            {}, CATALOG_VERSION)
    indices = [0, 2]
    keys = list(forecasts)
    before = sha256(capture.read_bytes()).hexdigest()
    report = build_receipt(capture, run["id"], indices, keys, "reference", unit="relative", limit=5.)
    date = {row["label"]: row for row in report["historical_coverage"]["date"]}
    assert date["2025-03-01"]["selected_indices"] == [0]
    assert date["Date unavailable"]["selected_indices"] == [2]
    assert date["2025-03-02"]["exclusions"] == {"invalid_outcome": 1, "missing_matched_forecast": 1, "outside_view": 2}
    assert date["2025-03-02"]["cohort_sha256"] is None
    multiplier = {row["label"]: row for row in report["historical_coverage"]["multiplier"]}
    assert multiplier["1–2×"]["exclusions"]["outside_view"] == 1
    assert multiplier["1–2×"]["formulas"]["compared"]["within"] == 0
    assert multiplier["5–7×"]["formulas"]["compared"]["coverage"] == 1.
    assert multiplier["10× and above"]["exclusions"]["missing_matched_forecast"] == 1
    assert multiplier["Multiplier unavailable"]["exclusions"]["invalid_outcome"] == 1
    assert multiplier["5–7×"]["cohort_sha256"] == date["Date unavailable"]["cohort_sha256"]
    with pytest.raises(ValueError, match="preregistered evaluation"):
        build_receipt(capture, after_cutoff["id"], indices, keys, "reference", unit="absolute", limit=.5)
    previous = build_receipt(capture, run["id"], indices, keys, "reference", unit="relative", limit=5., version=LEGACY_VERSION)
    assert "historical_coverage" not in previous
    target = tmp_path / "legacy-verified.json"
    export_receipt(capture, target, previous)
    assert json.loads(target.read_text(encoding="utf-8")) == previous
    changed = deepcopy(report)
    changed["historical_coverage"]["date"][0]["exclusions"]["outside_view"] += 1
    with pytest.raises(ValueError, match="did not reproduce"):
        export_receipt(capture, tmp_path / "bad-slices.json", changed)
    assert sha256(capture.read_bytes()).hexdigest() == before

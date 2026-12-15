from contextlib import closing
import json

import pytest

from n_crash import experiments, formula_registry
from n_crash.betting_activity import QUALIFICATION_BLOCKERS, activity_report
from n_crash.diagnostics import application_failure, record_renderer_failure
from n_crash.storage import connect, initialize, utc
from n_crash.v4_health import Health


def test_original_registry_availability_keeps_contracts_and_explains_different_routes():
    records = {key: formula_registry.registry_record(definition)["research_availability"]
               for key, definition in formula_registry.definitions().items()}
    assert len(records) == 180
    assert sum(row["typed_contract"] for row in records.values()) == 86
    assert records["model:Arithmetic mean"]["category"] == "Executable typed Registry contract"
    assert records["legacy:streak-median"]["category"] == "Archived research definition"
    assert records["probability:above-seven-rate"]["category"] == "Display-only definition"
    assert records["probability:time-of-day"]["category"] == "Legacy compatibility definition"
    assert records["probability:prior-onbets-n"]["category"] == "External evidence required"


def test_missing_optional_package_is_distinct_from_a_missing_typed_contract(tmp_path, monkeypatch):
    from n_crash import storage

    monkeypatch.setattr(storage, "ROOT", tmp_path)
    monkeypatch.setattr(formula_registry, "find_spec", lambda package: None)
    record = formula_registry.registry_record(formula_registry.definitions()["probability:lstm"])
    assert record["versioned_feature_contract"]
    assert record["research_availability"] == {
        "category": "Optional dependency unavailable", "typed_contract": True, "dependency": "torch",
        "explanation": "This typed historical evaluator requires torch in the installed numerical runtime.",
    }


def test_review_is_read_only_and_uses_the_same_iso_schedule_as_creation(tmp_path):
    research = tmp_path / "research.sqlite3"
    config = experiments.Configuration(objective="Check calibration", synthetic="shift")
    with pytest.raises(ValueError, match="UTC offset"):
        experiments.validate_draft(research, "Review", "distribution", config=config, scheduled="2026-12-02T18:00")
    review = experiments.validate_draft(research, "Review", "distribution", config=config,
                                        scheduled="2026-12-02T18:00+03:00")
    assert review["scheduled"] == "2026-12-02T15:00:00.000000+00:00"
    assert review["cohort"] == {"kind": "synthetic", "control": "shift"}
    assert review["objective"] == "Check calibration" and "independent" in review["assumption"]
    assert not research.exists()
    identifier = experiments.create(research, "Review", "distribution", config=config, scheduled=review["scheduled"])
    assert experiments.read(research, identifier)["experiment"]["scheduled"] == review["scheduled"]


def test_diagnostics_distinguish_sources_and_keep_raw_detail_out_of_health(tmp_path):
    capture, research = tmp_path / "capture.sqlite3", tmp_path / "research.sqlite3"
    initialize(capture)
    private = "test-only bearer secret /private/local.sqlite"
    with closing(connect(capture)) as db, db:
        db.executemany("INSERT INTO application_errors(observed,detail) VALUES (?,?)",
                       ((utc(), "net::ERR_CONNECTION_RESET. Retrying in 5 seconds."), (utc(), private)))
    record_renderer_failure(capture, "renderer-killed")
    with pytest.raises(ValueError, match="Unknown renderer"):
        record_renderer_failure(capture, private)
    identifier = experiments.create(research, "Recovery control", "simulation")
    experiments.request(research, identifier, "queued")
    assert experiments.claim(research, "interrupted-worker") == identifier
    with closing(connect(research)) as db, db:
        db.execute("UPDATE v4_experiments SET lease=? WHERE id=?", ("2001-01-01T00:00:00+00:00", identifier))
    assert experiments.claim(research, "recovering-worker") == identifier
    experiments._stop(research, identifier, "recovering-worker", MemoryError(private))
    report = Health().sample(capture, research, tmp_path / "backups")
    codes = {row["code"]: row["source"] for row in report["failure_history"]}
    assert codes == {"worker-memory-exhausted": "Worker", "worker-lease-expired": "Worker",
                     "renderer-killed": "Renderer", "collector-browser-retry": "Collector",
                     "application-history": "Application"}
    assert private not in json.dumps(report) and application_failure(None)[1] == "application-history"
    with closing(connect(capture, read_only=True)) as db:
        assert db.execute("SELECT count(*) FROM application_errors WHERE detail=?", (private,)).fetchone()[0] == 1


def test_betting_blockers_are_explicit_even_with_empty_raw_receipt_history(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    report = activity_report(capture)
    assert report["qualification_blockers"] == QUALIFICATION_BLOCKERS
    assert len(report["qualification_blockers"]) == 8
    assert report["target_counts"]["OnBets"] == report["qualified_betting_feature_rows"] == 0

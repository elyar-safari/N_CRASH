from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from collections import Counter

import pytest

from n_crash.datasets import DEVELOPMENT_END, QUALITY, QualityRules, create_dataset, dataset_lineage, load_dataset, quality_report
from n_crash.feed_rounds import LIVE
from n_crash.istanbul import istanbul
from n_crash.model_provenance import state_digest
from n_crash.quality_timeline import build_timeline, select_dates
from n_crash.research_data import Round, microseconds, utc_text
from n_crash.storage import connect, initialize


def test_development_manifest_quality_cutoff_and_immutability(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    sidecar = tmp_path / "research.sqlite3"
    initialize(capture)
    origin = datetime(2026, 11, 27, 20, tzinfo=timezone.utc)

    def time(offset):
        return (origin + timedelta(seconds=offset)).isoformat(timespec="microseconds")

    with closing(connect(capture)) as db, db:
        for session in (1, 2):
            db.execute("INSERT INTO capture_sessions VALUES (?,'live',?,NULL,'complete')", (session, time(0)))
            db.execute("INSERT INTO connections VALUES (?,'socket',NULL,'fixture',?,NULL)", (session, time(0)))

        def add(session, identifier, start, score, receipt):
            key = f"feed-{identifier}"
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                VALUES (?,?,?,?,?,?,?)""", (session, key, time(start), time(start),
                                            time(start + 1) if score is not None else None, score, LIVE))
            if receipt is not None:
                message = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                    VALUES (?,'socket',?,?,'incoming','json')""", (session, identifier, time(receipt))).lastrowid
                db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json','OnCrash',?)",
                           (message, json.dumps({"arguments": [{"l": identifier, "f": score}]})))
                db.execute("INSERT INTO round_events VALUES (?,?,?)", (session, key, message))

        add(1, 1, 10, 1.5, 12)
        add(2, 1, 10, 1.5, 13)
        add(1, 2, 20, 2.5, 22)
        add(2, 2, 20, 3.5, 23)
        add(1, 3, 180, 2, 182)
        add(1, 4, 185, None, None)
        add(1, 5, 190, 10_000_001, None)
        add(1, 6, 200, 2, 200)
        add(1, 7, 3597, 999, 3600)
        add(1, 8, 3601, 999, 3603)
        # Two matching receipts share a timestamp, and the first message has two matching events.
        body = db.execute("SELECT body FROM parsed_events WHERE message_id=1").fetchone()[0]
        db.execute("INSERT INTO parsed_events VALUES (1,2,'signalr-json','OnCrash',?)", (body,))
        duplicate = db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
            VALUES (1,'socket',99,?,'incoming','json')""", (time(12),)).lastrowid
        db.execute("INSERT INTO parsed_events VALUES (?,0,'signalr-json','OnCrash',?)", (duplicate, body))
        db.execute("INSERT INTO round_events VALUES (1,'feed-1',?)", (duplicate,))

    report = quality_report(capture)
    assert report["quality"] == {"verified": 2, "valid with limitations": 0, "incomplete": 1,
                                 "duplicate": 1, "invalid": 1, "quarantined": 3, "unverified": 1}
    assert report["reasons"]["receipt_outside_cutoff"] == 1
    assert report["gaps"][0]["seconds"] == 169
    assert "999" not in json.dumps(report["issues"])
    audit = report["decision_evidence"]
    decisions = audit["round_decisions"]
    assert len(decisions) == audit["round_count"] == report["rows_examined"]
    assert state_digest(decisions) == audit["round_decisions_sha256"]
    assert {row["identifier"] for row in decisions if row["disposition"] == "included"} == {"feed-1", "feed-3"}
    assert all(row["identifier"] != "feed-8" for row in decisions)
    assert "multiplier" not in {key for row in decisions for key in row}
    with pytest.raises(ValueError, match="preregistered"):
        create_dataset(capture, sidecar, time(3601))

    manifest = create_dataset(capture, sidecar, DEVELOPMENT_END)
    assert manifest == create_dataset(capture, sidecar, rules=QualityRules())
    reconstructed, rows = load_dataset(sidecar, manifest["id"])
    assert reconstructed == manifest
    assert [(row.session, row.identifier, row.multiplier) for row in rows] == [(1, "feed-1", 1.5), (1, "feed-3", 2)]
    lineage = dataset_lineage(sidecar, manifest["id"])
    assert lineage["status"] == "recorded"
    assert lineage["feature_schema"] == manifest["feature_schema"]
    assert state_digest(lineage["original_ingress"]) == manifest["ingress_sha256"]
    assert [(item["round_id"], item["message_id"], item["parsed_ordinal"]) for item in lineage["original_ingress"]] == [
        ("feed-1", 1, 0), ("feed-3", 5, 0)]
    assert all("body" not in item and "multiplier" not in item for item in lineage["original_ingress"])
    with closing(connect(sidecar)) as db, db:
        created, saved = db.execute("SELECT created,payload FROM datasets WHERE id=?", (manifest["id"],)).fetchone()
        legacy = json.loads(saved)
        legacy["version"] = 1
        del legacy["ingress"], legacy["ingress_sha256"]
        legacy_id = state_digest(legacy)
        db.execute("INSERT INTO datasets VALUES (?,?,?)", (legacy_id, created, json.dumps(legacy)))
        invalid = json.loads(saved)
        invalid["ingress"][0]["round_id"] = "feed-101"
        invalid["ingress_sha256"] = state_digest(invalid["ingress"])
        invalid_id = state_digest(invalid)
        db.execute("INSERT INTO datasets VALUES (?,?,?)", (invalid_id, created, json.dumps(invalid)))
    old, original = load_dataset(sidecar, legacy_id)
    assert original == rows and "original_ingress" not in old
    previous = dataset_lineage(sidecar, legacy_id)
    assert previous["status"] == "unavailable_legacy" and previous["original_ingress"] is None
    with pytest.raises(ValueError, match="conflicts with the frozen cohort"):
        dataset_lineage(sidecar, invalid_id)
    timeline = report["timeline"]
    verified_days = Counter(istanbul(utc_text(row.start)).date().isoformat() for row in rows)
    assert {entry["date"]: entry["verified"] for entry in timeline["days"]} == verified_days
    selected = select_dates(timeline, "2026-11-27", "2026-11-27")
    assert {key: selected["totals"][key] for key in manifest["quality"]} == manifest["quality"]
    assert selected["totals"]["missing_completions"] == 1
    assert selected["totals"]["timestamp_findings"] == 2
    assert selected["totals"]["gaps_started"] == selected["totals"]["gaps_ended"] == 1
    assert selected["exclusive_cutoff"] == DEVELOPMENT_END
    assert not any(item.get("identifier") == "feed-8" for detail in selected["evidence"].values() for item in detail)

    with closing(connect(capture)) as db, db:
        db.execute("UPDATE rounds SET multiplier=4 WHERE round_id='feed-3'")
    assert load_dataset(sidecar, manifest["id"])[1] == rows
    assert create_dataset(capture, sidecar)["id"] != manifest["id"]

    with closing(connect(sidecar)) as db:
        row = tuple(db.execute("SELECT * FROM datasets WHERE id=?", (manifest["id"],)).fetchone())
        for sql, args in (("UPDATE datasets SET payload=payload", ()), ("DELETE FROM datasets", ()),
                          ("INSERT OR REPLACE INTO datasets VALUES (?,?,?)", row)):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                db.execute(sql, args)
    with pytest.raises(ValueError, match="V4 research database"):
        create_dataset(capture, capture)


def test_timeline_uses_istanbul_midnight_and_observed_session_boundaries():
    start, end = ("2025-01-01T20:59:00+00:00", "2025-01-01T21:02:00+00:00")
    first, second = (microseconds(value) for value in (start, end))
    observations = (Round("feed-1", first - 1, first, first + 1, 2., 1),
                    Round("feed-3", second, second + 1, second + 2, 3., 2))
    missing_timestamp = {"classification": "incomplete", "reason": "missing_provider_timestamps",
                         "identifier": "feed-2", "first_seen": end, "session": 2, "detail": ""}
    boundary = {"previous": "feed-1", "current": "feed-3", "start": start, "end": end,
                "seconds": 180, "cross_session": True}
    timeline = build_timeline(DEVELOPMENT_END, QUALITY, observations, [missing_timestamp], [boundary], [], 0)
    first_day, second_day = timeline["days"]
    assert (first_day["date"], second_day["date"]) == ("2025-01-01", "2025-01-02")
    assert first_day["verified"] == second_day["verified"] == 1
    assert first_day["gaps_started"] == second_day["gaps_ended"] == second_day["session_interruptions"] == 1
    assert second_day["timestamp_findings"] == 1 and second_day["missing_completions"] == 0
    assert {item["kind"] for item in timeline["evidence"]["2025-01-02"]} == {"incomplete", "gaps_ended"}

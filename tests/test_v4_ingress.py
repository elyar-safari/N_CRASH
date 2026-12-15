from contextlib import closing
from hashlib import sha256
import json
import sqlite3

import pytest

from n_crash import storage, tab_capture
from n_crash.datasets import DEVELOPMENT_END, create_dataset, dataset_lineage, export_ingress_receipts, load_dataset, storage_evidence
from n_crash.feed_rounds import LIVE
from n_crash.ingress import VERSION
from n_crash.model_provenance import state_digest


HISTORICAL = "2026-11-27T20:59:57.000000+00:00"


def test_frozen_dataset_pins_exact_normalization_receipt_and_parsed_ordinal(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    sidecar = tmp_path / "research.sqlite3"
    storage.initialize(capture)
    with closing(storage.connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'fixture')", (HISTORICAL,))
        db.execute("INSERT INTO connections VALUES (1,'fixture',NULL,'fixture',?,NULL)", (HISTORICAL,))
        db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                      VALUES (1,'feed-2',?,?,?,4.0,?)""", (HISTORICAL, HISTORICAL, HISTORICAL, LIVE))
        message = storage.save_message(db, 1, "fixture", 2, "2026-11-28T00:59:58+04:00", "incoming",
            'invalid-private-fixture\x1e{"type":1,"target":"OnCrash","arguments":[{"l":2,"f":4.0,"token":"secret"}]}')
        db.execute("INSERT INTO round_events VALUES (1,'feed-2',?)", (message,))
    manifest = create_dataset(capture, sidecar)
    assert manifest["version"] == 3 and manifest["normalization_link_count"] == 1
    lineage = dataset_lineage(sidecar, manifest["id"])
    [observed] = lineage["original_ingress"]
    assert observed["message_id"] == message and observed["parsed_ordinal"] == 1
    assert observed["normalization"] == {"receipt_id": 1, "version": VERSION, "source": "storage",
                                         "decision": "redacted_json"}
    assert state_digest(lineage["original_ingress"]) == manifest["ingress_sha256"]
    assert "private-fixture" not in json.dumps(lineage) and "secret" not in json.dumps(lineage)
    with closing(storage.connect(sidecar)) as db, db:
        created, content = db.execute("SELECT created,payload FROM datasets WHERE id=?", (manifest["id"],)).fetchone()
        damaged = json.loads(content)
        damaged["normalization_link_count"] = 2
        damaged_id = state_digest(damaged)
        db.execute("INSERT INTO datasets VALUES (?,?,?)", (damaged_id, created, json.dumps(damaged)))
    checksum = sha256(sidecar.read_bytes()).hexdigest()
    assert load_dataset(sidecar, manifest["id"])[0] == manifest
    with pytest.raises(ValueError, match="normalization count"):
        dataset_lineage(sidecar, damaged_id)
    assert sha256(sidecar.read_bytes()).hexdigest() == checksum


def test_ingress_receipts_normalize_and_preserve_attempt_order_through_reopen(tmp_path, monkeypatch):
    path = tmp_path / "capture.sqlite3"
    storage.initialize(path)
    with closing(storage.connect(path)) as db, db:
        db.execute("INSERT INTO capture_sessions VALUES (1,'live',?,NULL,'observing')", (HISTORICAL,))
        db.execute("INSERT INTO connections VALUES (1,'source-test-key',NULL,'fixture',?,NULL)", (HISTORICAL,))
        db.execute("""INSERT INTO raw_messages(session_id,connection,seq,observed,direction,format)
                    VALUES (1,'source-test-key',90,'2026-11-28T00:59:55+04:00','incoming','text')""")
        db.execute("INSERT INTO parsed_events VALUES (1,0,'json',NULL,'{}')")
    legacy = storage_evidence(path)
    assert legacy["ingress_normalization"]["status"] == "legacy_receipts_unavailable"
    assert legacy["normalization"]["parsed_before_cutoff"] == 1

    monkeypatch.setattr(storage, "COLLECTOR_CLOCK", "fixture-first-process")
    monkeypatch.setattr(storage, "utc", lambda: HISTORICAL)
    with closing(storage.connect(path)) as db, db:
        accepted = storage.save_message(db, 1, "source-test-key", 1, "2026-11-28T00:59:58+04:00", "incoming",
            '{"type":1,"target":"IgnoredFixture","arguments":[{"token":"test-credential-value"}]}\x1e'
            'malformed-secret-fixture\x1e', arrival_ns=200)
        assert accepted == 2
        assert storage.save_message(db, 1, "source-test-key", 1, HISTORICAL, "incoming", "{}", arrival_ns=201) is None
        assert storage.save_message(db, 1, "source-test-key", 2, HISTORICAL, "outgoing", "[payload withheld]",
                                    source="browser_cdp", retention="withheld by scope", arrival_ns=202) == 3
        assert storage.save_message(db, 1, "secret-connection", 3, HISTORICAL, "incoming", "{}", arrival_ns=203) is None
        assert storage.save_message(db, 1, "source-test-key", 3, "test-invalid-timestamp", "incoming", "{}", arrival_ns=204) is None
        assert storage.save_message(db, 1, "source-test-key", 3, HISTORICAL, "bad-direction", "{}", arrival_ns=205) is None
        assert storage.save_message(db, 1, "source-test-key", 3, HISTORICAL, "incoming", [], arrival_ns=206) is None
        assert storage.save_message(db, 1, "source-test-key", 3, DEVELOPMENT_END, "incoming", "{}", arrival_ns=207) == 4
        assert db.execute("SELECT observed FROM raw_messages WHERE id=2").fetchone()[0] == "2026-11-27T20:59:58.000000+00:00"
    with closing(storage.connect(path)) as db:
        with pytest.raises(RuntimeError, match="fixture rollback"), db:
            storage.save_message(db, 1, "source-test-key", 4, HISTORICAL, "incoming", "{}", arrival_ns=208)
            raise RuntimeError("fixture rollback")
        assert not db.execute("SELECT 1 FROM raw_messages WHERE seq=4").fetchone()
        assert not db.execute("SELECT 1 FROM ingress_normalization WHERE sequence=4").fetchone()
    monkeypatch.setattr(storage, "COLLECTOR_CLOCK", "fixture-second-process")
    with closing(storage.connect(path)) as db, db:
        assert storage.save_message(db, 1, "source-test-key", 1, HISTORICAL, "incoming", "{}", arrival_ns=100) is None
        assert storage.save_message(db, 1, "source-test-key", 4, HISTORICAL, "incoming", b"opaque-secret", arrival_ns=101) == 5
        assert db.execute("PRAGMA user_version").fetchone()[0] == 13
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is None

    before = sha256(path.read_bytes()).hexdigest()
    report = storage_evidence(path)["ingress_normalization"]
    assert report["attempts"] == 9 and report["parsed_messages_without_round_links"] == 3
    rows = list(reversed(report["preview"]))
    assert [row["version"] for row in rows] == [VERSION] * 9
    assert rows[0]["event_decisions"] == [{"parsed_ordinal": 0, "reason": "redacted_json"},
                                          {"parsed_ordinal": 1, "reason": "malformed_withheld"}]
    assert rows[0]["timestamp_status"] == "normalized" and rows[0]["message_has_round_link"] == 0
    assert rows[1]["disposition"] == "duplicate" and rows[1]["message_id"] == rows[0]["message_id"]
    assert rows[1]["observed_utc"] < rows[0]["observed_utc"] and rows[1]["id"] > rows[0]["id"]
    assert rows[-2]["collector_clock"] != rows[0]["collector_clock"] and rows[-2]["message_id"] == accepted
    assert rows[-1]["event_decisions"] == [{"parsed_ordinal": 0, "reason": "binary_withheld"}]
    assert [row["reason"] for row in rows[2:7]] == ["scope_withheld", "unknown_connection",
        "invalid_observed_timestamp", "invalid_message_envelope", "unsupported_payload_type"]
    output = tmp_path / "normalization.jsonl"
    export_ingress_receipts(path, output)
    with pytest.raises(FileExistsError):
        export_ingress_receipts(path, output)
    content = output.read_text(encoding="utf-8")
    assert [json.loads(line) for line in content.splitlines()] == rows
    assert all(secret not in content for secret in ("test-credential-value", "opaque-secret", "source-test-key",
                                                   "secret-connection", "test-invalid-timestamp", "malformed-secret-fixture"))
    assert sha256(path.read_bytes()).hexdigest() == before


def test_authenticated_relay_records_projection_decisions_without_payload(tmp_path, monkeypatch):
    path = tmp_path / "relay.sqlite3"
    storage.initialize(path)
    monkeypatch.setattr(tab_capture, "utc", lambda: HISTORICAL)
    with closing(storage.connect(path)) as db:
        capture = tab_capture.TabCapture(db, lambda status: None)
        assert capture.begin(storage.TARGET) == 204
        assert capture.batch([
            {"kind": "open", "connection": "socket", "frame": "root", "url": "wss://example.invalid/ws"},
            {"kind": "message", "connection": "socket", "seq": 1, "direction": "incoming", "summary": [
                "private-raw-summary-value", {"target": "invalid target", "token": "sensitive-value"},
                {"target": "OnBets", "bid": 2}, {"target": "IgnoredFixture"},
            ]},
            {"kind": "message", "connection": "socket", "seq": 1, "direction": "incoming", "summary": []},
            {"kind": "message", "connection": "invalid identity", "seq": 2, "direction": "incoming"},
        ]) == 204
    rows = list(reversed(storage_evidence(path)["ingress_normalization"]["preview"]))
    assert [row["reason"] for row in rows] == ["projected_message", "duplicate_message_sequence", "invalid_connection_identity"]
    assert [item["parsed_ordinal"] for item in rows[0]["projection_decisions"]] == [None, None, 0, 1]
    assert [item["reason"] for item in rows[0]["projection_decisions"]] == [
        "projection_invalid_record", "projection_invalid_target", "projected_fields", "metadata_only"]
    assert all(row["source"] == "chrome_relay" for row in rows)
    assert not rows[1]["projection_decisions"] and rows[2]["message_id"] is None
    serialized = json.dumps(rows)
    assert all(value not in serialized for value in ("private-raw-summary-value", "sensitive-value", "invalid identity"))

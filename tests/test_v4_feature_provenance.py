from contextlib import closing
from hashlib import sha256
import json

from n_crash.datasets import quality_report
from n_crash.feature_store import materialize
from n_crash.research_data import utc_text
from n_crash.storage import connect, initialize


def test_row_level_feature_quarantine_matches_reference_and_preserves_records(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    with closing(connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions(id,source,started,status) VALUES(1,'recorded',?,'ended')",
                   (utc_text(0),))
        for index in range(5):
            start = utc_text(index * 12_000_000)
            db.execute("""INSERT INTO rounds(session_id,round_id,first_seen,started,crashed,multiplier,evidence)
                          VALUES(1,?,?,?,?,?,'synthetic')""",
                       (f"r{index}", start, start, utc_text(index * 12_000_000 + 3_000_000), 2 + index))
    profile = materialize(capture, cutoff=utc_text(45_000_000), recorded_session=1)["profile"]
    future_profile = materialize(capture, cutoff=utc_text(70_000_000), recorded_session=1, threshold=6)["profile"]
    with closing(connect(capture)) as db, db:
        original = db.execute("""SELECT id,input_digest FROM candidate_features
            WHERE profile=? AND round_id='r2' AND name='lag_1'""", (profile,)).fetchone()
        db.execute("UPDATE candidate_features SET input_digest=?, value=876543.25 WHERE id=?", ("a" * 64, original["id"]))
        db.execute("DELETE FROM candidate_features WHERE profile=? AND round_id='r3' AND name='lag_2'", (profile,))
        db.execute("UPDATE candidate_features SET cutoff='invalid' WHERE profile=? AND round_id='r1' AND name='lag_1'",
                   (profile,))
        db.execute("UPDATE candidate_features SET cutoff=? WHERE profile=? AND round_id='r4' AND name='lag_1'",
                   (utc_text(47_000_000), future_profile))
        db.execute("""INSERT INTO candidate_features(session_id,round_id,name,value)
                      VALUES(1,'r1','legacy_fixture',2)""")
    before = sha256(capture.read_bytes()).hexdigest()
    report = quality_report(capture, utc_text(48_000_000))
    issues = report["feature_issues"]
    replayed = next(row for row in report["feature_profiles"] if row["profile"] == profile)
    assert replayed["reference_status"] == "replayed"
    assert report["features"]["quarantined"] == 3
    tampered = next(row for row in issues if row["id"] == original["id"])
    assert tampered["classification"] == "quarantined"
    assert tampered["profile"] == profile and tampered["cutoff"] == utc_text(24_000_000)
    assert tampered["input_digest"] == "a" * 64 and tampered["expected_input_digest"] == original["input_digest"]
    assert set(tampered["reasons"]) == {"reference_input_digest_mismatch", "reference_value_mismatch"}
    assert tampered["observed"] == tampered["cutoff"]
    assert any(row["id"] is None and row["reasons"] == ["missing_materialized_feature"] for row in issues)
    assert any(row["feature"] == "legacy_fixture" and row["classification"] == "unverified" for row in issues)
    assert any("profile_outside_audit_cutoff" in row["reasons"] for row in issues)
    assert all(row["round"] != "r4" for row in issues)
    assert "876543.25" not in json.dumps(report)
    day = report["timeline"]["days"][0]
    assert (day["date"], day["quarantined_features"]) == ("1970-01-01", 3)
    assert sha256(capture.read_bytes()).hexdigest() == before

def test_sqlite_cache_target_is_local_to_worker_scope(tmp_path):
    from n_crash.storage import connection_cache

    path = tmp_path / "fixture.sqlite3"
    initialize(path)
    with closing(connect(path, read_only=True)) as db:
        original = db.execute("PRAGMA cache_size").fetchone()[0]
    with connection_cache(32768), closing(connect(path, read_only=True)) as db:
        assert db.execute("PRAGMA cache_size").fetchone()[0] == -32768
    with closing(connect(path, read_only=True)) as db:
        assert db.execute("PRAGMA cache_size").fetchone()[0] == original


def test_non_numeric_stored_feature_is_quarantined(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    with closing(connect(capture)) as db, db:
        db.execute("INSERT INTO capture_sessions(id,source,started,status) VALUES(1,'recorded',?,'ended')", (utc_text(0),))
        db.execute("INSERT INTO rounds(session_id,round_id,first_seen,evidence) VALUES(1,'fixture',?,'synthetic')",
                   (utc_text(1_000_000),))
        db.execute("INSERT INTO candidate_features(session_id,round_id,name,value) VALUES(1,'fixture','bad','non-numeric')")
    scanned = quality_report(capture, utc_text(10_000_000))
    assert scanned["features"]["invalid_values"] == scanned["features"]["quarantined"] == 1
    assert "invalid_feature_value" in scanned["feature_issues"][0]["reasons"]
    assert "non-numeric" not in json.dumps(scanned)

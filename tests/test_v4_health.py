from contextlib import closing

import pytest

from n_crash.storage import SCHEMA_VERSION, connect, initialize
from n_crash.v4_health import (Health, create_backup, gpu_status, list_backups, load_resource_profile,
                               maintain_backups, resources, restore, save_resource_profile)
from n_crash.v4_store import initialize as initialize_research


def test_online_backup_restore_and_scheduled_policy(tmp_path):
    capture = tmp_path / "capture.sqlite3"
    research = tmp_path / "research.sqlite3"
    directory = tmp_path / "backups"
    initialize(capture)
    initialize_research(research)
    with closing(connect(capture)) as writer:
        with writer:
            writer.execute("INSERT INTO capture_sessions VALUES (1,'recorded','fixture',NULL,'complete')")
        saved = create_backup(directory, capture, research)
        result = restore(directory, saved["id"], "capture", tmp_path / "restored.sqlite3")
        assert result["schema"] == SCHEMA_VERSION
        with closing(connect(tmp_path / "restored.sqlite3", read_only=True)) as db:
            assert db.execute("SELECT source FROM capture_sessions").fetchone()[0] == "recorded"
        with pytest.raises(FileExistsError):
            restore(directory, saved["id"], "capture", capture)
        assert maintain_backups(directory, capture, research, "Daily") is None
        assert maintain_backups(directory, capture, research, "Weekly") is None
        assert list_backups(directory)[0] == saved
    (directory / saved["id"] / "capture.sqlite3").write_bytes(b"bad")
    with pytest.raises(ValueError, match="fingerprint"):
        restore(directory, saved["id"], "capture", tmp_path / "damaged.sqlite3")


def test_cpu_fallback_and_health_use_real_local_measurement(tmp_path, monkeypatch):
    from n_crash import v4_health

    monkeypatch.setattr(v4_health.shutil, "which", lambda _: None)
    assert gpu_status() == {"available": False, "backend": "CPU"}
    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    data = Health().sample(capture, tmp_path / "research.sqlite3", tmp_path / "backups")
    assert data["database_schema"] == SCHEMA_VERSION and data["database_read_probe_ms"] > 0
    assert data["database_bytes"] > 0 and data["process_rss_bytes"] > 0
    assert not data["gpu"]["available"]
    config = tmp_path / "resources.json"
    profile = resources("Performance")
    save_resource_profile(config, profile)
    assert load_resource_profile(config) == profile


def test_daily_scheduler_retains_verified_snapshots(tmp_path, monkeypatch):
    from n_crash import v4_health

    capture = tmp_path / "capture.sqlite3"
    initialize(capture)
    directory = tmp_path / "managed"
    monkeypatch.setattr(v4_health, "utc", lambda: "2026-11-26T20:59:59.000000+00:00")
    first = maintain_backups(directory, capture, None, "Daily", retain=1)
    monkeypatch.setattr(v4_health, "utc", lambda: "2026-11-26T21:00:00.000000+00:00")
    second = maintain_backups(directory, capture, None, "Daily", retain=1)
    assert first["id"] != second["id"]
    assert list_backups(directory) == [second]
    assert not (directory / first["id"]).exists()
    monkeypatch.setattr(v4_health, "utc", lambda: "2026-12-03T21:00:00.000000+00:00")
    third = maintain_backups(directory, capture, None, "Weekly", retain=2)
    assert [entry["id"] for entry in list_backups(directory)] == [third["id"], second["id"]]

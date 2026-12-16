import sys

import pytest

from n_crash import mobile_runtime, storage
from n_crash.browser_pairing import WindowsPairing


def test_frozen_executable_prefers_its_local_project_binding(tmp_path, monkeypatch):
    installed = tmp_path / "crash_V4"
    bundle = installed / "_internal"
    bundle.mkdir(parents=True)
    database = installed / "data" / "databases" / "capture.sqlite3"
    database.parent.mkdir(parents=True)
    database.touch()
    (bundle / "project-root.txt").write_text(str(tmp_path / "legacy"), encoding="utf-8")
    (bundle / "crash_V4_Standalone.project-root.txt").write_text(".\n", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(sys, "executable", str(installed / "crash_V4_Standalone.exe"))

    assert storage.project_root() == installed
    database.unlink()
    with pytest.raises(RuntimeError, match="project folder"):
        storage.project_root()


def test_mobile_database_is_relative_to_the_project_root(tmp_path, monkeypatch):
    monkeypatch.setattr(mobile_runtime, "ROOT", tmp_path)
    database = tmp_path / "data" / "databases" / "capture.sqlite3"

    assert mobile_runtime.capture_path({"database": "data/databases/capture.sqlite3"}) == database
    assert mobile_runtime.capture_path({"database": str(database)}) == database


def test_chrome_pairing_stays_bound_to_the_original_windows_identity(tmp_path):
    original = WindowsPairing(tmp_path / "original" / "capture.sqlite3")
    database = tmp_path / "capture.sqlite3"
    binding = database.with_suffix(".pairing-id")
    binding.write_text(original.target.rsplit(" ", 1)[-1], encoding="ascii")

    copied = WindowsPairing(database)
    assert (copied.target, copied.port) == (original.target, original.port)

    binding.write_text("invalid", encoding="ascii")
    with pytest.raises(ValueError, match="pairing identity"):
        WindowsPairing(database)

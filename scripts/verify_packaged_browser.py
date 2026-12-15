"""Test the packaged browser and profile across two clean Windows processes."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
from subprocess import run
from tempfile import TemporaryDirectory
from time import perf_counter

from scripts.browser_fixture import browser_fixture


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    bundled = args.package.resolve()
    required = (
        "QtWebEngineProcess.exe", "Qt6WebEngineCore.dll", "Qt6WebEngineWidgets.dll",
        "icudtl.dat", "qtwebengine_resources.pak", "qtwebengine_devtools_resources.pak", "en-US.pak",
    )
    resources = {name: str(next(bundled.rglob(name)).relative_to(bundled)) for name in required}
    with TemporaryDirectory(dir=args.output.parent, ignore_cleanup_errors=True) as work, browser_fixture() as (base, _, _):
        root = Path(work)
        package = root / "dist" / "N_CRASH_Feed"
        copy = run(["robocopy", str(bundled), str(package), "/E", "/MT:8", "/R:1", "/W:1",
                    "/NFL", "/NDL", "/NJH", "/NJS", "/NP"], capture_output=True, timeout=120)
        assert copy.returncode < 8, copy.returncode
        path = root / "data" / "databases" / "capture.sqlite3"
        path.parent.mkdir(parents=True)
        from shutil import copyfile
        copyfile(args.snapshot, path)
        result = {"resources": resources, "runs": []}
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu")
        for route in ("/seed", "/require-profile"):
            start = perf_counter()
            process = run([package / "N_CRASH_Feed.exe", "--smoke-test-browser", base + route], env=env, timeout=35)
            result["runs"].append({"route": route, "exit": process.returncode, "seconds": perf_counter() - start})
            if process.returncode:
                break
        with sqlite3.connect(path) as db:
            result["rounds"] = db.execute("SELECT count(*) FROM rounds").fetchone()[0]
            result["messages"] = db.execute("SELECT count(*) FROM raw_messages").fetchone()[0]
            result["check"] = db.execute("PRAGMA quick_check").fetchone()[0]
            result["schema"] = db.execute("PRAGMA user_version").fetchone()[0]
        result["profile_created"] = (root / "data" / "browser-profile" / "storage").is_dir()
    args.output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    assert [case["exit"] for case in result["runs"]] == [0, 0]
    assert result["check"] == "ok" and result["rounds"] == 14283 and result["messages"] == 350929
    assert result["schema"] == 12 and result["profile_created"]


if __name__ == "__main__":
    main()

"""Exercise the exact candidate executable against disposable Windows fixtures."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import psutil

from scripts.browser_fixture import browser_fixture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    executable = args.executable.resolve(strict=True)
    receipts = args.output.resolve()
    receipts.mkdir(parents=True, exist_ok=True)
    acceptance = receipts / "packaged-acceptance"
    fixture = receipts / "packaged-acceptance-data"
    if acceptance.exists() or fixture.exists():
        parser.error("Use a receipts folder without a previous package run.")
    rows = []

    def launch(name, arguments, data, timeout=90, *, browser=False):
        environment = os.environ.copy()
        environment["N_CRASH_DATA_DIR"] = str(data)
        environment.pop("QTWEBENGINE_DISABLE_SANDBOX", None)
        environment.pop("QTWEBENGINE_CHROMIUM_FLAGS", None)
        environment.pop("QT_QPA_PLATFORM", None)
        now = perf_counter()
        program = [str(executable), *map(str, arguments)]
        renderers = set()
        forbidden_flags = set()
        with subprocess.Popen(program, env=environment, cwd=receipts) as process:
            if browser:
                parent = psutil.Process(process.pid)
                while process.poll() is None and perf_counter() - now < timeout:
                    try:
                        children = parent.children(recursive=True)
                    except psutil.NoSuchProcess:
                        break
                    for child in children:
                        try:
                            if child.name().casefold() != "qtwebengineprocess.exe":
                                continue
                            flags = child.cmdline()
                            if "--type=renderer" not in flags:
                                continue
                            renderers.add(child.pid)
                            forbidden_flags.update({"--no-sandbox", "--disable-seccomp-filter-sandbox"} & set(flags))
                        except psutil.Error:
                            continue
                    sleep(.1)
            try:
                exit_code = process.wait(timeout=max(1., timeout - (perf_counter() - now)))
            except subprocess.TimeoutExpired:
                process.kill()
                exit_code = 124
            if browser and (not renderers or forbidden_flags):
                exit_code = exit_code or 2
        row = {"test": name, "exit_code": exit_code, "seconds": perf_counter() - now}
        if browser:
            row.update({"renderers_observed": len(renderers), "sandbox_disabling_flags": sorted(forbidden_flags)})
        rows.append(row)
        print(f"{name}: exit {exit_code}", flush=True)

    with executable.open("rb") as stream:
        identity = file_digest(stream, "sha256").hexdigest()
    launch("packaged desktop acceptance", ["--audit-studio-v4", acceptance], fixture, timeout=150, browser=True)
    if rows[-1]["exit_code"]:
        raise SystemExit(rows[-1]["exit_code"])
    with TemporaryDirectory(dir=receipts, prefix="frozen-fixture-") as folder:
        scratch = Path(folder)
        for name, command in (
            ("isolated SQLite startup", ["--smoke-test"]),
            ("math and immutable fit reconstruction", ["--smoke-test-math"]),
            ("gplearn adapter", ["--smoke-test-gplearn"]),
            ("filtered Parquet export", ["--smoke-test-parquet", fixture / "databases/capture.sqlite3"]),
            ("Windows chart OCR", ["--smoke-test-chart"]),
        ):
            launch(name, command, scratch)
        with browser_fixture() as (origin, _, _):
            launch("Qt WebEngine loopback WebSocket and error recovery",
                   ["--smoke-test-browser", origin, "--verify-browser-recovery"], scratch, browser=True)
    with (receipts / "packaged-smokes.json").open("x", encoding="utf-8") as stream:
        json.dump({"executable_sha256": identity, "tests": rows}, stream, indent=2)
    if any(row["exit_code"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

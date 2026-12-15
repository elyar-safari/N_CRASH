# Studio V3 stabilization operations

The Windows release uses Python 3.11. From a new Windows virtual environment, apply
the Studio constraints alongside the requirement groups.

    py -3.11 -m venv .venv-studio
    $python = ".\.venv-studio\Scripts\python.exe"
    & $python -m pip install -c requirements-studio-lock.txt -r requirements-audit-extras.txt -r requirements-temporal.txt -r requirements-sequence.txt PyInstaller setuptools
    & $python -m pip check

For an exact replay of the audited Windows x64 installation, use
test_logs/exact-package-constraints.txt from the audit with pip install
--require-hashes -r. It records every resolved wheel, including the local
test WebSocket dependency and the updated packaging bootstrap.

PyTorch uses its separate CPU or CUDA runtime. PySR requires source Python with
a compatible local Julia stack provisioned in advance. A missing or failed
symbolic adapter falls back to Native and reports the reason. The frozen
gplearn adapter starts a second copy of the executable in worker mode and
passes its candidate expression through the same causal validation as Native.

## Source utilities

The Windows build starts from main.py and freezes its application dependency
graph. The following standalone CLI modules have no desktop import path and
run separately with source Python. The companion emits a local JSON snapshot
without starting a service. Feature verification opens the database read-only.
The profile is a value from feature_materializations.profile in the database
being verified.

    & $python -m n_crash.companion "C:\path\to\fixture.sqlite3" --limit 3
    & $python -m n_crash.feature_store "C:\path\to\capture.sqlite3" --verify "$profile"

## Observation-only reliability

Launch the application with --observe-reliability to enable a 20 ms GUI
heartbeat and background sampling about once a minute. Source launch accepts
the same flag using python main.py --observe-reliability. The flag leaves
collector startup and research scheduling to the operator. If an operator
starts observation through an existing collector, its regular controls apply.

The data root contains one atomic JSON report per process and Istanbul date
under reliability. Reports include process uptime, net additions of completed
SQLite rows relative to the initial sample, started rows without a result,
repeated completed live IDs, collector disconnects, database/worker errors,
rolling GUI heartbeat p95, process CPU/RSS and the latest supported research
record's digest status. Reporting at process termination and day boundaries
is limited by the sampling interval. Process CPU/RSS covers Studio's process
and threads. Browser child processes have separate resource usage. Concurrent
processes watching the same database can count the same completed rows.

    & $python -m n_crash.reliability 2026-11-27 --directory "C:\path\to\data\reliability"

The daily command aggregates observations, disconnects and errors by process.
It reports maxima of the latest per-process resource and heartbeat readings
and counts the latest artifact integrity states. JSON reports omit round
identifiers, URLs, payloads, user/account fields and pairing credentials.

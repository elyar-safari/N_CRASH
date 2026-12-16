# N_CRASH

A Windows desktop workbench for observing the specified 1xBet Crash route and analyzing completed-round records. Python 3.11+, PySide6, Playwright, Google Chrome, and SQLite.

## Source distribution
Builds, browser profiles, databases, device credentials and historical verification outputs stay local. Some engineering reports reference evidence files that are intentionally absent from this checkout. The SQL file under PROJECT_AUDIT_EXPORT documents an earlier schema. The application initializes and upgrades its own database.

Run the ordinary tests with `python -m pytest` from the project root. Recorded-data checks require a separate local capture. For exact recorded assertions, point N_CRASH_TIME_TEST_DATABASE to the read-only SQLite capture and N_CRASH_TEST_EXPECTATIONS to the matching recorded-tests.private.json file. Both inputs are private. Tests that need them skip when they are unavailable.

## iPhone companion

The Studio V3 PWA runs from the Windows project over private HTTPS. Open **Settings → Mobile Companion** in Windows Studio to manage the service, pairing, and device authorization. [Windows setup and Safari installation](docs/MOBILE_INSTALL.md) · [Mobile security](docs/MOBILE_SECURITY.md)

### Standalone Windows folder

Keep the release executable, `_internal`, and `data` in the same Windows folder. Set `_internal/<executable-stem>.project-root.txt` to `.` to resolve the project root beside that executable. When transferring an active capture database, use SQLite's backup API so the copy includes committed WAL transactions. The release uses the copy at `data/databases/capture.sqlite3`.

For the mobile companion, include `mobile/dist`, the `n_crash` Python package, and an interpreter with the companion dependencies at `runtime/mobile-python/python.exe`. Set the companion configuration's `source` to `.` and its `database` to `data/databases/capture.sqlite3`. The existing Windows Tailscale connection serves private HTTPS. The Chromium capture extension can be loaded from the release's `chrome_extension` folder.

## Start

From PowerShell in the project directory:

```powershell
python -m pip install -r requirements.txt
python -B main.py
```

Install `requirements-research.txt` to run **Research Lab**. Start a run from **Benchmark** and compare results in **Models**, **Validation**, or **Calibration**. The default benchmark uses CPU models. Enable optional trees in **Advanced options** or pass `--optional-trees` on the CLI to include locally installed CatBoost, LightGBM and XGBoost.

In **Research Lab**, open **Phase 2** for blocked signal tests, feature ablation, SHAP, Bayesian and conformal research, and saved experiment comparison. **Event Replay** plays stored WebSocket observations at an adjustable rate and supports simulated capture faults. See the [Phase 2 implementation report](PHASE2_IMPLEMENTATION_REPORT.md) for CLI commands, validation results, and assumptions.

Under **Research Lab → Benchmark → Advanced options**, select **Sequence models on CPU** or **Sequence models on CUDA**, then click **Run offline benchmark**. The LSTM, GRU, temporal convolutional network and temporal Transformer use PyTorch. The hidden Markov model uses hmmlearn and runs on CPU in either mode. The four neural models train for four epochs on 16-round windows. The CLI option is `--sequence-device cpu` or `--sequence-device cuda`. Optional packages can be installed in the project’s `research-runtime` directory with Python 3.11. [PyTorch installation packages](https://pytorch.org/get-started/previous-versions/)

Use the optional **Start date and time** field under **Benchmark → Advanced options** to benchmark an indexed range. **Benchmark → Statistics** includes simulated power curves, and **Diagnostics → Model drift** lists sustained calibration and Brier-loss changes. Their evidence is saved with each benchmark.

New V4 benchmarks and Formula Laboratory runs use the [registered development window](docs/STABILIZATION_RESEARCH_PROTOCOL.md). The upper cutoff is exclusive. Saved runs remain available for review and replay against their archived cohort.

In **Formula Builder → Browse registry → Historical evaluation**, select one or more formula versions and a frozen development dataset. Configure the evaluation settings and any authored coefficients, then run the evaluation or save a draft in Experiment Manager. The registry separates matched multiplier and probability results. Open a completed result in Formula Comparison or Scientific Verification to inspect the archived evidence.

Reload the unpacked Chrome extension to use capture version **1.4.0**. **Research Lab → Diagnostics → System** shows retention totals, observable round stages, and counts of missing frames within reported capture boundaries.

The **Provably-Fair Verifier** can associate a digest check with a captured round. **Import round proofs** accepts a local JSON array with `round_id`, `commitment`, `revealed`, and optional `key` fields. The history stores the digest result and observed multiplier. A digest match and the provider’s round-generation formula are separate evidence.

Open **Prediction Research → Time comparison** or click **Compare times** on the dashboard. Enter an Istanbul time in `HH:mm:ss` format. **All dates** groups matching scores by date, newest first. **Match one second** compares an exact second across dates. **Match one minute** defaults to `18:33:00`. Use **Custom window** to set your own end time, or turn on **Show daily summary** for totals and the median. **History by time** groups verified results with selectable trailing windows.

**Research Lab → Audit** loads the completion matrix and shows evidence for a selected feature. **Settings and Logs** can run a read-only database integrity check or select Microsoft Edge for a separate-profile CDP session. Google Chrome is the default, and **Use existing Chrome tab** uses the Chrome relay.

Install `requirements-audit-extras.txt` for PyArrow export, the Optuna mode in Phase 2, and the optional CPU tree models. The [completion report](reports/FINAL_COMPLETION_REPORT.md) documents the verification scope and remaining limitations.

```powershell
python -m pip install -r requirements-research.txt
python -B -m n_crash.research --threshold 2 --seed 42
```

Research runs record a fixed input cutoff and dataset hash. The four chronological partitions fit models, select candidates, fit calibration and evaluate a final holdout. Repeat runs over the same captured dates reuse that evidence. SQLite creates a consistent backup beside the database before migrating an existing schema.

### Use your regular Chrome profile

If the game works in a Chrome tab you already opened, use that tab's browser session.

1. In that Chrome profile, open `chrome://extensions`. Turn on **Developer mode**, click **Load unpacked**, and select this project's `chrome_extension` folder.
2. In N_CRASH, select **Start Chrome capture** and click **Copy code**.
3. Return to your working Canadian 1xBet Crash tab. Open **N_CRASH Tab Capture** from Chrome's Extensions menu, paste the code, and click **Connect this tab**. Chrome displays its debugger banner while capture is active.
4. If the popup says it is waiting for the game feed, click **Reload Crash tab** while it is safe to reload the page. Round Tracker reads the history sent in `OnRegistration.fs` and new final scores in `OnCrash`, when present. Each entry uses the game's round ID. `OnStart` and `OnCrash` can provide server timestamps.
5. If the game feed exposes no round results, expand **Optional capture methods** and choose **Pick history area**, then click the visible list of completed multipliers on the page. The picker highlights groups with at least three standalone results. If it selects an embedded game frame, click the list inside the frame next.
6. Reopen the extension and choose **Test selection** to preview the detected values. Leave history order at **Auto-detect**, or choose which end receives new results. Values already displayed at setup become a baseline. New entries, including repeated multipliers, are sent to the desktop as they appear. **Round Tracker** and **Statistics** refresh automatically.
7. If the site only shows the moving chart or the **GEÇMİŞ** table lists personal bets, choose **Use live chart instead** and mark the large multiplier. Select the chart area in each pairing that uses chart capture. Click **Stop capture** or **Disconnect tab** when finished.

If you already installed the unpacked extension, click its reload icon in `chrome://extensions` to get version 1.4.0 before you pair again. Refresh the game after pairing when you also want to observe WebSockets opened at page load.

N_CRASH moves the paired Crash tab into its own Chrome window. Keep that window visible beside your other apps. Use **Show Crash window**, **Reload Crash page**, or **Stop capture** from the desktop app. The dashboard shows when the game connection closes or goes quiet. The extension asks Chrome to keep the paired tab in memory and retries temporary desktop relay interruptions.

For unattended capture, turn on **Recover game feed automatically** in the Dashboard. If the game socket stays closed for 20 seconds, N_CRASH can reload the visible Crash tab once for that outage, after checking whether a new socket is opening. On reconnect, recent scores returned by the game fill missing round results. Recovered results retain their history evidence label.

Visible-history results use the time they were observed and have no provider-issued round ID or start/crash time. The chart fallback sends the selected crop to N_CRASH over the existing authenticated loopback link. The reader checks the displayed digits in memory and saves a result after it observes a rise, a repeated peak, and the next low reset. Both data sources populate descriptive statistics with their evidence labels. Prediction experiments require verified round timing. The extension delivers to the paired app, and its popup shows acknowledged feed rounds and the latest feed result. The optional history section shows its own sent and pending counts.

The extension accepts the Turkish, English, or French Crash path on `ca.1xbet.com`. It detaches when the tab leaves those paths. The relay listens only on the loopback interface and requires the pairing code. In this mode the Live Monitor shows WebSocket origin, direction, SignalR invocation names, and the numeric `OnBets` fields `bid` and `n` when present. The WebSocket relay receives only projected event summaries. For chart mode, select just the multiplier to keep account details outside the crop. Existing sockets opened before pairing require a page refresh or reconnection to appear. Keep Chrome DevTools closed during pairing so the extension can attach.

### Launch an isolated Chrome profile

Choose **Open separate Chrome profile** for the original anonymous collector. It uses `data/chrome-profile`. The live monitor can pause its display while capture continues. Use Settings and Logs to back up the database. Exports and backups refuse to overwrite existing files.

The collector uses CDP Network events on the main page target and on separately attachable iframe targets. A same-process iframe can share its parent target, so a connection's stored frame is the instrumented target association. Target discovery polls once per second. A short-lived child target or an early socket can escape observation. Browser closure or a navigation error triggers retry while capture remains enabled. Queue overflow, instrumentation failures, and frame errors are recorded. Page resource metadata stores method-independent request counts, status codes, and script paths for allowed hosts.

Connection metadata is collected from the monitored page's targets. Inbound JSON is retained for the target hostname and any explicitly configured public hostname. Common sensitive keys are redacted and URL queries are removed. Other inbound payloads, binary bytes, outgoing bodies, and malformed bodies are withheld in live capture. Inspect data for provider-specific identifiers before sharing it. Keep the browser profile private.

## Imported rounds

From **Round Tracker**, choose either recorded or synthetic import. Imports are transactional and have distinct source labels. Use offset-aware timestamps and a short provenance reference for each row.

```csv
round_id,started,crashed,multiplier,evidence
fixture-1,2026-11-19T09:00:00Z,2026-11-19T09:00:05Z,1.42,synthetic fixture
```

Choose a session and optional time bounds in Round Tracker, then open **Statistics** or **Prediction Research**. The experiment compares a previous-round threshold indicator to a smoothed expanding base rate. It rejects overlapping or tied availability, trains chronologically, stores per-round predictions, and reports calibration and classification scores. The paired block-bootstrap interval is exploratory and requires at least 40 held-out predictions. Imported timestamps and provenance are supplied by the dataset author. Results from different sessions are evaluated independently.

## Verify

```powershell
python -B -m pytest -q
python -m pip install websockets
$env:N_CRASH_CHROME_TEST='1'
python -B -m pytest -q
Remove-Item Env:N_CRASH_CHROME_TEST
```

The opt-in integration tests cover local nested frames, the authenticated loopback relay, and the Chrome extension with a synthetic Crash tab. For a separate live probe:

```powershell
python -B -u -m scripts.probe --seconds 30
python -B -u -m scripts.inspect_page
```

## Package

```powershell
python -m pip install PyInstaller==6.22.3
$env:N_CRASH_BUILD_EDITION = 'V4'
python -m PyInstaller --noconfirm --workpath build/studio-v4/pyinstaller --distpath dist-studio-v4 N_CRASH_STUDIO_V3.spec
.\dist-studio-v4\N_CRASH_RESEARCH_STUDIO_V4\N_CRASH_RESEARCH_STUDIO_V4.exe
```

To build the legacy edition in a separate directory:

```powershell
$env:N_CRASH_BUILD_EDITION = 'V3'
python -m PyInstaller --noconfirm --workpath build/studio-v3/pyinstaller --distpath dist-studio-v3 N_CRASH_STUDIO_V3.spec
.\dist-studio-v3\N_CRASH_STUDIO_FINAL\N_CRASH_STUDIO_FINAL.exe
```

Run the build from the project directory with the application dependencies installed. Keep the generated application folder and its `_internal` directory together. The in-app browser ships with the package. Existing-tab capture requires Google Chrome and version 1.4.0 of the project's unpacked extension. Separate-profile CDP capture requires the selected Chrome or Edge installation. Optional PyTorch sequence training uses the external `research-runtime` directory.

## Live evidence and scope

The exact target is `https://ca.1xbet.com/tr/games/crash`. In the earlier Edge probe on 2026-11-19, the browser received HTTP 200, then rendered a Turkish page-not-found screen. The collector found twelve frame records and zero WebSockets, messages, or completed rounds in the initial 30-second run. A separate Playwright inspection found nested `about:blank` frames and no page WebSocket; the loaded document, scripts, styles and XHR/fetch activity describe the site shell. This is direct evidence for the tested environment. Regional routing and anonymous-session availability remain unverified explanations for the page.

[1xBet Azerbaijan’s Crash page](https://aze.1xbet.com/en/games/crash) identifies 1xGames for that listing. [1xBet Pakistan’s Crash page](https://pk.1xbet.com/en/games/crash) mentions provably fair verification. These regional pages leave the exact target provider, client implementation, seed procedure and result formula unconfirmed. A commitment can support later verification when a provider publishes the required inputs and algorithm.

The attached `OnBets` example is compatible with a SignalR JSON invocation envelope. `OnProfits` and `OnTops` are names reported in the brief. The event meanings, round transitions, multiplier field, pre-round availability, in-round survival effects, reconstruction accuracy, and verification algorithm remain unverified. The workbench supports screen-inferred observations and imported completed rounds while these dependencies are open. The experiment has synthetic test coverage and zero live evaluations.

See [development progress](docs/PROGRESS.md) for verification and open items.

## Project layout

- `main.py` starts the Qt desktop. `n_crash/gui.py` connects the application services to the Studio shell and pages in `n_crash/studio/`.
- `n_crash/browser.py` owns the Playwright capture worker and CDP instrumentation.
- `n_crash/storage.py` contains protocol parsing and SQLite storage.
- `n_crash/analysis.py` contains source-labeled imports, descriptive statistics and walk-forward evaluation.
- `n_crash/gui.py` and `n_crash/exporting.py` provide the desktop and CSV/JSON export.
- `scripts/` contains live diagnostics and `tests/` contains the offline tests and opt-in Chrome integration.

The Chrome verification probe also reached HTTP 200 and displayed the same page-not-found screen. It recorded 12 frame entries and zero WebSockets, messages, or rounds.

### Live research and offline forecasts

**Temporal Analysis → Time research → Live research** shows the newest verified receipt, its freshness, and historical summaries. **Patterns** analyzes saved results on demand. From **Backtest**, use **Test Istanbul time features** to compare chronological holdout performance with and without time features. **Diagnostics** shows recent full-precision offline outputs and feature fingerprints. **Show saved forecast history** opens prior forecasts and their pre-start or late timing. [Frozen prediction diagnosis](reports/FROZEN_PREDICTION_ROOT_CAUSE.md)

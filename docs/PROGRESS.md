# Development progress

## Audit and plan

The workspace had no visible or hidden entries at inspection. There was no application, database, capture, or test suite to migrate. The timestamped snapshot under backups records the empty starting tree. Python 3.11, Edge, PySide6, Playwright and pytest were installed.

Implementation order is Edge capture, SQLite and protocol inspection, evidence-gated round tracking, then desktop and offline analysis. The Canadian Turkish route is the only live target.

## Edge and protocol

A direct headless Edge navigation succeeded at the HTTP layer. A 30-second real-target capture observed 12 frame records, zero sockets, zero messages, and zero rounds. A second Edge inspection confirmed the Turkish page-not-found screen, nested blank browser frames, ordinary site-shell resources, and no Playwright page WebSockets. The application reports this screen when detected.

The parser stores eligible redacted inbound text, unknown-event metadata, fingerprints of field paths and types, and occurrence counts. SQLite uses WAL, foreign keys, ordered schema upgrades, connection-local message sequence deduplication, and transactionally saved events. Live lifecycle rules and cryptographic verification await exact-target evidence.

## Desktop and analysis

Nine PySide6 pages expose capture status, searchable events, source-labeled round imports, schema observations, filtering, statistics, experiment results, and SQLite errors. SQLite reads, exports, and analysis run on a worker. A separate worker owns Edge and capture writes. The prediction candidate evaluates the previous completed result in walk-forward order against the expanding base rate. The desktop shows unsupported research status where exact-target evidence is required.

## Verification

The default pytest suite covers parser behavior, storage, backup, exports, transactional imports, timestamps, statistics, timing leakage checks, and offscreen Qt startup. The opt-in Edge test captured the expected fixture envelope twice across two isolated browser contexts, including a cross-site nested frame. A restart of the full monitor retry loop and extended capture reliability still require verification. The controlled fixture proves nested target capture on that layout.

The next live research dependency is a successful render of the exact target game. Once available, correlate socket events with the displayed lifecycle and collect labeled historical rounds before evaluating candidate fields or implementing a provider verifier.

The final 30-second live probe displayed the in-app page-not-found status and stored one diagnostic, two frame entries, zero sockets, zero messages, and zero rounds. A synthetic parser-and-SQLite benchmark stored 20,000 messages in 0.82 seconds (24,382 messages per second). This benchmark excludes Edge, GUI, and network overhead. Seven default tests passed, and the final opt-in Edge integration passed separately.

On a deliberately alternating 40-round synthetic dataset, the experiment evaluated 19 rounds at 2x. Brier scores were 0.00413 for the previous-round candidate and 0.25800 for the expanding base rate. Alternation was built into the fixture. It provides no evidence about the live game.

## Windows packaging

PyInstaller 6.22.3 built the one-directory distribution at `dist/N_CRASH`. The package includes the Playwright driver. The Windows executable passed the offscreen Qt and SQLite startup smoke test with exit code 0. Keep its accompanying `_internal` directory in place.

## Chrome migration

The app, diagnostics, and browser integration test now use the installed Google Chrome stable channel and a dedicated `data/chrome-profile`. The previous Edge profile and capture database were preserved. Seven default tests passed and the Chrome nested-frame integration passed separately. Chrome reached the exact target with HTTP 200, then detected the Turkish page-not-found screen. The 30-second probe observed 12 frame records, zero WebSocket connections and zero rounds. The Windows distribution was rebuilt.

## Canadian route follow-up

Chrome also tested the official English and French Canadian Crash URLs. Both returned HTTP 200, rendered localized page-not-found screens, and exposed no page WebSockets. The Canadian English 1xGames lobby loaded, but Chrome found no visible Crash link in the rendered lobby. No working Canadian route was verified.

## Existing Chrome tab capture

The reported Chrome profile can render Crash while N_CRASH's isolated profile sees the site 404. The exact cause of the server's different responses has not been established. N_CRASH now offers **Use existing Chrome tab**. A user-installed Chrome extension attaches only to the selected Canadian Crash tab after the user enters a desktop pairing code. The loopback relay stores socket metadata and projected SignalR event summaries; the browser profile and account data are not copied.

The end-to-end test loaded the unpacked extension in disposable Chrome, opened the extension toolbar popup, paired to the local relay, captured a synthetic OnBets frame in SQLite, and disconnected. The rebuilt Windows app passed the packaged startup smoke test (exit code 0). Live capture inside the user's regular Chrome profile remains to be verified after one-time setup.

## Screen-based round capture

The supplied screenshot confirms the exact Turkish route can render in the user's regular Chrome and shows a large `1.52x` chart readout. The empty bet history would provide no rounds for a spectator. Windows OCR recognized the multiplier as 1.52x in a crop of the supplied screenshot.

Chrome extension version 1.1.0 supports selecting that chart area once and remembering it for the same viewport. Cropped PNGs are processed in memory through the existing local relay. The tracker requires a rise, a repeated peak, and a subsequent low reset. Round Tracker, the Dashboard count and last result, and Statistics use the recorded screen observations. Visual results have incomplete coverage and approximate timestamps. Provider-issued round IDs, exact timing, and prediction eligibility remain unverified.

All 16 Python tests passed with Windows OCR and Chrome integration enabled. The end-to-end fixture selected a crop in a disposable Chrome profile, forwarded the changing chart PNGs, and stored a 1.52x round in SQLite. Qt verified that Statistics refreshes from the stored result. The packaged `dist/N_CRASH_Chart/N_CRASH_Chart.exe` passed offscreen desktop and chart recognition smoke tests with exit code 0. Live multi-round capture still needs verification in the user's Chrome profile after the extension is reloaded and the chart region is selected.

## Visible-history workflow

The user provided the CrashLab extension as a reference. N_CRASH version 1.2.0 adds a picker for a visible list of completed multipliers and tests the saved DOM selection. The extension establishes a baseline from the existing list and emits only newly observed entries. Stable nodes distinguish equal consecutive multipliers; list overlap handles DOM rerenders. The user can specify history order when needed. History observations go through the existing scoped and authenticated relay and appear in Round Tracker and Statistics. The existing screen-based chart reader is available when there is no completed-results list.

Verification covered 18 Python tests, including the disposable Chrome history picker, a repeated multiplier arriving as a distinct round, the preview button, and delivery to SQLite. Four JavaScript tests passed. Live use still depends on a completed multiplier list being visible in the user's game tab.

## Game feed results

Chrome extension 1.3.0 passes the round ID, final multiplier, and server timestamp fields from selected incoming game events. Round Tracker uses the registration snapshot to fill recent history and records new completed rounds from the crash events. Missing times remain blank. A replay of the saved Crash v2 capture through the extension projection and desktop relay stored ten historical scores and three crash results with two matching starts. Repeating the replay produced thirteen unique rows.

Extension 1.3.1 starts each pairing in automatic feed mode. History and chart capture are offered under Optional capture methods. Round Tracker displays the feed waiting state with the refresh instruction.

Extension 1.3.2 accepts recognized game results from WebSockets whose opening event was missed. The popup offers Reload Crash tab while waiting. A disposable Chrome test opened a socket before pairing and confirmed its subsequent score reached SQLite. The full Python suite passed 19 tests. The updated Windows executable is under `dist-1.3.2/N_CRASH_Feed` because Windows held the previous executable open.

The user's live Chrome session 11 delivered ten completed scores in its registration message. The optional history picker still displayed zero because it counted only that capture method. Extension 1.3.3 shows the feed total and latest result after desktop acknowledgement. The live session data inspected included a round start and no final result for that round. Both Chrome feed fixtures verified the new counters, and all 19 Python tests passed.

## Next-round estimate

Prediction Research refreshes a next-round threshold estimate while the page is open. The default threshold is 2x. It uses completed game-feed records and the local Crash v2 archive when available, deduplicates provider round IDs, and excludes observations with future timestamps. The previous-round candidate is tested chronologically on the archive. The historical rate is displayed when the candidate's 95% improvement interval does not establish a gain.

At 2x the archived walk-forward check covered 3,979 rounds. The learned model's Brier score was 0.250523 and the baseline's was 0.250180. The current estimate from 4,026 unique completed rounds was 48.78%.

## Learning from each completed round

Prediction Research updates the learned model and its walk-forward evaluation when new unique completed game-feed rounds arrive. It replays the archive and saved feed results in provider round ID order, scoring each round before using that result to train. Both the overall and latest 100 scores are shown. The app uses the historical rate if the learned model fails to demonstrate improvement overall or scores worse over the recent window.

Current data contained 4,026 unique completed rounds and 4,005 scored forecasts after warm-up. At the default 2x threshold, the historical estimate was 48.78%. The learned model's overall Brier score was 0.250536 and the baseline's was 0.250192.

## Desktop interface refresh

The desktop now uses a unified dark theme with a persistent workspace sidebar and capture status. The dashboard has runtime metrics, a logarithmic trace of recent completed multipliers, and the latest recorded results. Prediction Research displays the threshold estimate plus Brier scores for overall and recent rounds. Statistics presents summary cards and the distribution chart, with detailed data available on demand. Round Tracker and Live Monitor prioritize readable UTC times, primary columns, and message inspection.

The populated pages were rendered offscreen from the local capture database. Compact dashboard and pairing layouts were checked at 960 × 640. The updated distribution is under `dist-modern/N_CRASH_Feed`.

## Walk-forward experiment fix

The Prediction Research button uses the timed Crash v2 archive and matching live feed rounds by default. It deduplicates provider IDs, excludes observations without valid start and crash times, and scores eligible observations in chronological order. A separate choice runs the experiment on the session and time filters from Round Tracker. Progress, errors, and saved results appear beneath the button.

Experiment 1 ran on the local database at 2x using 4,000 archive rounds and 11 timed live rounds. It evaluated 3,990 rounds after warm-up. The GUI regression test runs the default experiment with no Round Tracker session selected.

## Automatic pre-round forecasts

Extension 1.3.4 forwards the game round ID from `OnStage`. The Chrome relay creates one forecast for that ID using only earlier completed rounds and the selected threshold. It avoids creating a forecast if a start or completion was already observed. The forecast, its creation time, the reported start time, and the final multiplier are stored in SQLite. The UI reports the recorded lead time after `OnStart`. Predictions delayed past the reported start are labeled accordingly. The captured Crash v2 sample showed roughly eight seconds between `OnStage` and `OnStart` for its complete rounds. Timing in the user's live Chrome session still needs verification.

## Estimated multiplier

Automatic round forecasts now save a single estimated multiplier at the same time as the threshold probability. The multiplier is the median of completed rounds available before the target round. Prediction Research shows the saved estimate and the eventual actual result for that round. Existing saved forecasts without a multiplier show a blank estimate.

## Multiplier forecast history and learning

Prediction Research shows the latest 30 saved multiplier forecasts, actual results, signed errors, model names, and timing checks. The app reports mean absolute error for completed forecasts that were recorded before the reported start. It also stores the historical median that was available at forecast time for a fair comparison.

The multiplier learner compares the historical median with a median conditioned on the previous completed round. Each replay prediction is scored before the new result updates the model. The learned estimate is used when the estimated improvement is positive overall and the learned model also improves on the median over the latest 100 scored rounds. On the local replay of 4,044 evaluated rounds, mean absolute error was 2.63145x for the learned model and 2.63038x for the median, so the median remains the current estimate.

## High-multiplier evaluation

Prediction Research reports the observed frequency of 5x, 10x and 20x results in timed live feed rounds. The timing model uses the number of preceding rounds below each cutoff and resets that sequence after a gap longer than 60 seconds. It is scored before each update on the final 30% of the ordered data.

In the local November 24 sample, 2,363 of 12,302 rounds reached 5x, 1,211 reached 10x, and 573 reached 20x. Across 3,690 later rounds, the streak model scored slightly worse than the expanding historical rate at every cutoff. Each paired confidence interval included zero.

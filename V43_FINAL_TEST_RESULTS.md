# N_CRASH V4.3 final test results

## 2026-12-16 · acceptance follow-up at `eb1f678b73adede9a07fac1b353327ae7690f585`

| Run | Passed | Failed | Skipped | Time |
| --- | ---: | ---: | ---: | ---: |
| Focused occurrence, migration, historical comparison, Formula Lab and dataset regression selection | 74 | 0 | 11 | 54.93 seconds |
| Captured-window check on the existing disposable recording copy | 1 | 0 | 0 | 9.38 seconds |
| Independent XLSX and legacy-cohort fixture probe | 1 | 0 | 0 | 8.74 seconds wall time |
| Focused mobile API selection | 11 | 0 | 0 | 48.80 seconds |

The independent workbook check verified distinct occurrence keys for the reference and result with one shared provider ID. Its fixture had two occurrence rows and one Formula Lab loader row. The fixture database digest stayed unchanged during reading. The prior full and opt-in suites below belong to the earlier executable acceptance snapshot, whose runtime source now matches the audited commit. The follow-up selected relevant suites. One of the focused run's skips passed on the disposable recording rerun, leaving ten private expectations cases in that selection. The mobile API rerun used the existing locked dependency overlay after a desktop-only environment failed to collect the suite because FastAPI was absent. The passing selection deselected 12 other mobile API cases and emitted one dependency warning. [Legacy compatibility matrix](V43_LEGACY_COMPATIBILITY_MATRIX.md)

The new regular Chrome observation reconciled ten consecutive lifecycles on the installed schema 13 build. The private companion HTTPS endpoint passed from Windows. Neither result substitutes for live use of the schema 15 candidate or physical iPhone testing. Receipts are `occurrence-compatibility.junit.xml`, `occurrence-xlsx-contract.json`, `captured-clock-recording.junit.xml`, `mobile-api-with-lock.junit.xml`, `live-capture-aggregate.json`, and `windows-companion-https.json`. [Acceptance matrix](V43_FINAL_ACCEPTANCE_MATRIX.md)

Earlier receipts are in `acceptance-evidence` in the local acceptance distribution. This follow-up's receipts are under `acceptance-evidence/final-gap-closure`.

## Earlier schema 15 package run · test scope

That run used the local `main` checkout based on `93a0caea888eb247b818d54471ef5af1cc2e3dee` including the integrity fixes and the occurrence-view and reconnection follow-up. The repository suite runs the `tests` collection in `pyproject.toml`. Browser acceptance explicitly enables `N_CRASH_CHROME_TEST=1`. The companion suite runs `mobile/tests` against a production-mode Vite build made from the existing lock and served from a disposable directory. Node executes the relay, spool, projection and history tests. The exact packaged executable is tested in a separate distribution with disposable data.

The executable and migration receipts are in the [Windows packaged report](V43_WINDOWS_PACKAGED_ACCEPTANCE_REPORT.md) and [data integrity repair report](V43_DATA_INTEGRITY_REPAIR_REPORT.md). The copied recording contained 85,700 original round rows, 2,109,975 original raw messages, 2,110,155 parsed events, 166,745 round-event links, 15,602 legacy forecasts, and 67,807 research runs. Counts and the round-row digest were checked against the generated schema 13 rollback copy. Capture and prediction-specific sources and evidence are in the [reconnection report](V43_CAPTURE_RECONNECTION_REPORT.md) and [timing report](V43_PREDICTION_TIMING_REPORT.md).

## Earlier package run receipts

- The complete repository suite had **911 passed, 37 skipped, 0 failed**, and 20 warnings in **215.25 seconds**. All 948 default-collected cases reached a terminal result. The declared skips comprised 15 tests gated on private recordings or expectations, 12 Chrome or Edge cases requiring the opt-in switch, nine cases requiring the optional PyTorch runtime, and one Qt WebEngine opt-in. The separate capture run exercised the 12 browser and relay cases. Repository JUnit receipt (`repository-corrected.junit.xml`)
- Source Chrome, Edge, relay and occurrence regressions passed **38 tests** in **137.74 seconds** after the old-spool attachment race was corrected. Browser JUnit receipt (`chrome-final.junit.xml`)
- The recorded-data and Qt WebEngine follow-up passed **20 tests** in **57.45 seconds**, including five previously gated read-only recording checks and the local Chromium integration. Recorded data and Qt JUnit receipt (`recorded-and-qt.junit.xml`)
- All **9** of the default-skipped PyTorch tests passed against the existing external runtime in **143.51 seconds**. Optional PyTorch JUnit receipt (`optional-torch.junit.xml`)
- Across the default repository suite and separate opt-in reruns, **938 of the 948 default-collected tests passed**, with **10** cases still gated on the matching private expectations file. No failures were converted to skips.
- Node passed **9 tests**, with zero failures and zero skips, in **0.305 seconds**. The TypeScript and Vite build succeeded from the pinned mobile lock. Node receipt (`node-tests.tap`)
- The companion suite passed **34 tests**, skipped **8**, and had **0 failures** in **235.57 seconds**. Seven exact-recording checks required the private expectations file. The Windows settings pairing test skipped because the active companion was preserved. Companion JUnit receipt (`companion-final.junit.xml`)
- The seven native source fixture checks passed, including Round Explorer, Round Tracker, Dashboard, the comparison service, export and Prediction Research. That source run is separate from packaged acceptance. Source native checks (`source-native-checks.json`)
- An intermediate companion run found three failures, involving completion-date display of an ambiguous start, a legacy forecast fixture without occurrence proof, and an exact response assertion predating the new occurrence key. The completion-date view preserves the corroborated score with an unavailable start. The forecast test now covers the legacy archive and the independent occurrence-verified score. All three focused reruns passed. The earlier Chrome failure reproduced the now-corrected attachment race.

- The corrected package passed seven native GUI checks, the restart and migrated-recording smoke tests, the Qt WebEngine loopback check, and the real Chrome extension fixture. Chrome pairing, persisted credentials and one-time replay of the offline round were verified in **43.58 seconds**. [Windows packaged report](V43_WINDOWS_PACKAGED_ACCEPTANCE_REPORT.md)
- The checkout includes the original integrity changes and the current occurrence projection and reconnection follow-up. Changed-file inventory (`changed-files.txt`)

## Remaining checks

Exact-recording tests still require the matching private expectations file. The browser fixtures exercise local Chrome or Edge and simulated iPhone Chromium or WebKit viewports. They provide no evidence for physical iPhone behavior, live-provider continuity, or an actual remote network outage.

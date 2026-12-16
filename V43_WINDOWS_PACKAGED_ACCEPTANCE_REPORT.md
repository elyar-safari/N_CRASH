# N_CRASH V4.3 Windows packaged acceptance

## 2026-12-16 · final package attribution

The existing separate executable counts as the schema **15** engineering candidate. Its manifest recorded build-time base revision `93a0caea888eb247b818d54471ef5af1cc2e3dee`. All 239 manifest source files and 12 shipped extension files were rehashed against `eb1f678b73adede9a07fac1b353327ae7690f585` and matched. This follow-up reused the verified executable and left the installed standalone in place. The migrated-copy smoke test used a schema 15 copy originally captured under schema 13. [Source and package identity](V43_SOURCE_AND_PACKAGE_IDENTITY.md)

The packaged checks below used disposable data or intercepted local Chrome fixtures. The later live run recorded the regular Chrome relay operating with the older installed executable and a schema 13 capture database. Candidate live-provider and physical iPhone acceptance remain BLOCKED. [Live acceptance](V43_LIVE_CAPTURE_ACCEPTANCE.md) · [Mobile acceptance](V43_MOBILE_ACCEPTANCE.md)

The named evidence files are in the local acceptance distribution under `acceptance-evidence`.

## Executable identity

This unsigned engineering candidate was built with the existing onedir `N_CRASH_STUDIO_V3.spec` and `N_CRASH_BUILD_EDITION=V4`. It runs in a separate distribution. The inspected main revision is `93a0caea888eb247b818d54471ef5af1cc2e3dee` plus the local integrity and acceptance changes. The packaged source manifest lists 239 modules, and 233 bundled application modules matched fresh compilation of the local source. The build used the existing dependency environment, with the locked ReportLab and charset-normalizer in an isolated overlay. Required Qt WebEngine binaries, resources, locale, guides and PySR protocol and source files were verified. Machine-readable verification (`package-final-checks.json`)

| Identity | SHA-256 |
| --- | --- |
| Acceptance executable | `9121e79124c2225b9afa1da6e9da3b5f5231b08da7099648e3450ec02e65179e` |
| Source manifest | `5e20b975a55ac0487e5c51ecddb164d4d7e4a1ef56a1c0ce4874df85f2ff6b04` |
| Build manifest | `0dd0390f335f02b6b42414c8e2cd5198dda688c80d48e96d91bd76d116715c12` |
| Preserved production executable | `CB91B40F11607A35A97E3813680B29069CCFFC6A86D0B8A2413D3613C2F0C1D4` |
| Preserved Explorer rollback | `4E47B24065AC1B481451E54500513EFBFE9D4BE1A132BC7A849DF17F97676715` |

The first packaged GUI exposed an ambiguous SQLite `started` column in the Dashboard join. The correction in `n_crash/gui.py` qualifies the capture-session timestamp. `n_crash/studio/v43_acceptance.py` and `tests/test_v43_occurrence_history.py` require real aggregate results. The corrected package reused the production spec's dependency graph and recompiled the archived modules. The two changed Python files kept their import instruction sequences. The final package bytecode and manifests were verified after the rebuild.

## Verified on the exact executable

| Check | Result |
| --- | --- |
| Native Dashboard, Round Explorer, Round Tracker, cross-date results, CSV export, Prediction Research and SQLite | Seven passed in 34.37 seconds |
| Normal shutdown and restart with the same fixture | Passed in 9.07 seconds |
| Packaged startup with the migrated schema 13 recording copy | Passed in 25.01 seconds |
| Bundled Qt WebEngine page recovery and loopback WebSocket | Passed in 16.99 seconds |
| Packaged GUI with the shipped Chrome extension, persisted pairing, and queued delivery after restart | Passed in 43.58 seconds |

The fixture gave the Dashboard two completed occurrences and a latest score of 4.25×. Round Tracker and Round Explorer showed both occurrences of the repeated provider ID. Cross-date comparison and CSV retained both scores and their occurrence IDs. The migrated recording contained 85,700 original round rows. The original data and schema 13 rollback copy were checked separately. Native receipts (`native-checks.json`) · Round Explorer screenshot (`round-explorer.png`) · Prediction Research screenshot (`prediction-research.png`) · Fixture CSV (`comparison.csv`) · [Migration verification](V43_DATA_INTEGRITY_REPAIR_REPORT.md)

The shipped extension paired from the normal Windows UI on a disposable Chrome profile. A valid signed heartbeat followed attachment. The first round reached SQLite. A second round sent while the desktop was closed was absent until restart. The original credential recovered capture without another invitation, and both fixture rounds were present exactly once. SQLite quick check returned `ok`. The new session retained incomplete continuity status after interruption. Early attempts exposed transient popup targets and repeated fixture sends in the harness. The passing run waited for the relay heartbeat and sent each fixture round once. Chrome receipts (`packaged-chrome-checks.json`) · Redacted status trace (`packaged-chrome-transitions.json`)

## Launch on isolated data

Run in PowerShell. This starts the acceptance distribution with data inside its own folder.

```powershell
$candidate = Join-Path ([Environment]::GetFolderPath('Desktop')) 'N_CRASH_V43_Acceptance_20261216'
$env:N_CRASH_DATA_DIR = Join-Path $candidate 'launch-test-data'
& (Join-Path $candidate 'dist\N_CRASH_RESEARCH_STUDIO_V4\N_CRASH_RESEARCH_STUDIO_V4.exe')
```

To inspect older data in this build, use a SQLite backup copy. The older executable uses the schema 13 rollback copy. The production database, executables and shortcuts were preserved.

## Acceptance boundaries

No actual live-provider session or physical iPhone was exercised. Local Chrome and the companion browser suite use disposable fixtures. The real-recording smoke test opened a disposable copy only. [Reconnection report](V43_CAPTURE_RECONNECTION_REPORT.md) · [Full test results](V43_FINAL_TEST_RESULTS.md)

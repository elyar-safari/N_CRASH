# N_CRASH V4.3 test results

Source baseline `93a0caea888eb247b818d54471ef5af1cc2e3dee`. Tests ran on Windows against disposable SQLite databases and temporary browser profiles. The desktop and browser test processes ran from the source checkout. The existing production executable and its live session were preserved.

| Run | Result | Scope |
| --- | --- | --- |
| Targeted Python regression | 143 passed, 17 skipped, 48.61 s | Capture, pairing, queues, ingress, schema migration, GUI, formula fitting and forecasting, performance charts, historical Explorer and comparison, and time research |
| Opt-in Chrome extension tests | 9 passed, 69.82 s | Installed Chrome, unpacked extension, intercepted page and loopback feed. Includes persisted pairing, relay restart, Chrome restart, worker reload, rediscovery, own-window capture and desktop controls |
| Opt-in direct browser and relay tests | 10 passed, 31.28 s | Chrome and Edge CDP collectors against nested local fixtures, plus loopback relay and stage-forecast regressions |
| Dedicated V4.3 integrity tests | 13 passed, 5.82 s | Includes revision invalidation after the receipt and session change while the displayed score stays fixed |
| Node tests | 9 passed | Signed relay acknowledgements, retry cancellation, scoped telemetry, bounded spool and local-storage rehydration |
| Working diff | Passed | `git -c core.whitespace=cr-at-eol diff --check` preserves the repository's existing CRLF files |

## Full-suite evidence

The broad run completed with 900 passed, 37 skipped, and seven failures on an earlier working snapshot. The failures covered forecast UI and fixture expectations, two tests hard-coding schema 13, and the missing locked ReportLab wheel. All seven passed on the latest source in a focused rerun in 6.67 seconds. ReportLab 5.1.2 came from the existing lock and was available from the pip cache. It was installed into a temporary test overlay, with the application environment and dependency lock preserved. The full suite has not been rerun end to end on the final working snapshot.

## Independent evidence

- The signed relay test committed 513 events, dropped the client's view of an acknowledgement, replayed 100 deliveries, delayed an earlier range behind a later range, and advertised five absent positions. It verified 513 accepted events and 513 browser-confirmed acknowledgements, kept the five missing positions, and recorded the altered replay as a conflict without changing the original result.
- The storage tests verified exact original start and crash provenance, two dates with the same provider ID, repeated IDs on the same socket, capture-session and connection isolation, same-occurrence duplicate rejection, conflict quarantine, crash-before-start delivery order, and one score receipt per prediction.
- Timing tests cover one millisecond before start, exact equality and one millisecond after start. The equality and later cases were excluded. Full-row fingerprint and cutoff controls perturbed future multipliers, timestamp fields, collector receipt, and capture session. Earlier estimates and inputs remained fixed when future rows changed. Registration receipt exactly at or after the cutoff did not qualify.
- A separate schema-13 fixture verified migration integrity and reopened the generated pre-migration backup. Old rounds, forecasts and research archives were compared row by row. The existing production databases were examined only through read-only aggregate queries.

## Outstanding acceptance

| Category | Pending evidence |
| --- | --- |
| Authorized live provider | Sustained live capture, provider-specific event timing and completeness, and behavior during actual provider or network interruption |
| Physical hardware | Closing and reopening the user's Chrome and desktop sessions on their normal profile, device sleep or network changes, and any physical-device companion checks |
| Packaged Windows executable | Source-only changes for this phase. No new executable was built, installed or exercised. The accepted executable and its rollback remain available |
| Historical occurrence migration | Existing archives remain intact. An evidence-qualified backfill and older Explorer presentation for same-session repeats are separate work |

See the [data integrity report](V43_DATA_INTEGRITY_REPORT.md), [capture reliability report](V43_CAPTURE_RELIABILITY_REPORT.md), [timing report](V43_PREDICTION_TIMING_REPORT.md), and [migration and modified files](V43_MIGRATION_AND_COMPATIBILITY_REPORT.md).

# Desktop Round History audit

## Findings before changes

1. In V4, gui.Window constructs StudioShell and ResearchDesktop. workspace_changed calls ResearchDesktop.enter. Historical Comparison buttons and Explorer.use_reference opened the existing Same start time tab under Mathematics → Time Research. The legacy gui.py prediction comparison is a separate feature.
2. feed_rounds projects incoming starts and results. RoundComparison calls browse and compare through TimeResearch.work. Explorer calls history. Round IDs uses lookup for exact identifiers and preserves sessions. Mobile and CSV/Excel share the comparison backend. compare_captured_dates supplies separate window statistics and reserve_boundary protects research cohorts.
3. The seven modes covered same start time, closest reference, literal clock, time window, chronology, same clock and custom filters. Dates included lists, ranges, presets and all captured dates. The default was ±30 seconds. Zero required custom input. Score mode forced closest within each date and hid all sort controls.
4. The backend already returned individual records, inclusive tolerance bounds, signed microsecond differences, multiple matches and unmatched dates. Explorer used [start, end), including a round ending after the window. Its date/time, ID, score, shortcuts, sort and pagination controls were present.
5. Existing comparison tests exercised linked events, midnight, tolerance, duplicates, protection, paging and export. Explorer acceptance relied on private data. Desktop tests covered a mocked Apply path and a short window. The initial focused run had 16 passes, 11 skips and one failure. The 700-pixel comparison window expanded to 942 pixels.
6. The five-column score view omitted stop, duration, absolute difference and status. Exclusions disappeared on successful dates. Pending edits could be overwritten by paging or an outstanding request. The Round History shortcut left the workspace.

## Completed desktop flow

1. Open **Round History → Explorer**. Show filters, choose the two Istanbul dates and times, and click **Apply**. The applied interval and page appear below the controls. The end is exclusive. Today, Yesterday, Last 24 hours and Last 7 days use the same clock. Edits disable paging and reference selection until applied. Refresh reads a new snapshot and Clear filters returns to the last 24 hours.
2. Choose a completed row and click **Use selected as reference**, or open **Round History → Same start time** directly. Choose a verified reference or type a clock time. Editing the reference date or time clears the selected ID. Pick separate dates or an inclusive date range. Choose zero, ±5, ±10, ±15, ±30, ±60, ±120, ±300 or custom seconds and click **Compare rounds**. The default is ±30 seconds.
3. Compare all eligible starts. Round ID identifies a reference and never restricts other dates in this mode. Signed seconds are candidate minus reference. Negative numbers are earlier. Zero tolerance preserves exact stored precision, including fractions. A target of 13:00:30.125 includes 13:00:25.125 at ±5 seconds and excludes 13:00:25.124.
4. The first four columns stay in view while scrolling sideways. Click a populated row to inspect the underlying capture session, original event timestamps, score, duration, verification and separate collector receipt. No Match marks dates without qualifying records. Unavailable indicates missing evidence or an inaccessible period. Identical copies are counted and collapsed for comparison. Conflicting IDs and events are excluded. Explorer keeps original sessions separate.
5. Sort by closest clock time, either date direction, highest or lowest score, numeric Round ID or signed difference. The main score view orders across selected dates before paging. CSV and Excel use that ordering. The original grouped ordering remains available to existing clients. The separate advanced analysis modes retain their within-date sorts.

### Screenshots from a synthetic capture

![Explorer with an exclusive end and Apply visible](docs/round-history/explorer.png)

![Selected reference, comparison dates, tolerance and sort controls](docs/round-history/options.png)

![Verified individual matches, unavailable stop, signed and absolute differences, No Match and exclusions](docs/round-history/matches.png)

## Changed files

| File | Purpose |
| --- | --- |
| n_crash/round_comparison.py | Keep the existing event matcher, respect historical receipt cutoffs, expose exclusion metadata and absolute differences, and order across dates before pagination and export. |
| n_crash/round_explorer.py | Require a matching incoming crash score for timed outcomes and stop evidence. Show repeated IDs, protected scope and reasons for empty pages. |
| n_crash/studio/shell.py | Add a Same start time tab inside the existing Round History workspace. |
| n_crash/studio/v4_desktop.py | Route comparison actions into Round History and share one widget between both entry points. |
| n_crash/studio/v4_time_research.py | Retain the original Time Research tab and callbacks when returning from Round History. |
| n_crash/studio/v4_round_id_history.py | Preserve navigation between IDs and the shared clock comparison. |
| n_crash/studio/v4_round_comparison.py | Add precision and sort controls, pinned columns, record clicks, explicit status and protection counts. Invalidate stale results and lock edits during requests. |
| n_crash/studio/v4_round_explorer.py | Keep Apply outside the scrolling area, protect pending edits, and show the interval, empty reasons and repeated captures. |
| tests/test_round_comparison.py | Add synthetic evidence, boundary, date, sorting, export and full V4 desktop interaction tests. |
| tests/test_v4_gui.py | Check the route inventory, filter edits, Apply, Refresh, reset and paging. |
| ROUND_HISTORY_DESKTOP_AUDIT.md | Document the inspection, behavior, verification and limits. |
| docs/round-history/explorer.png, options.png and matches.png | Capture the actual Qt desktop using only synthetic records. |

## Verification on Windows

The first default-environment run could not collect the GUI tests because Matplotlib was missing. The existing isolated Python 3.11 environment included the desktop dependencies. The initial recorded run caught an advanced sort leaking into score mode. The implementation now keeps the desktop score ordering separate. The original recorded assertion was retained.

| Executed test scope | Result |
| --- | --- |
| Seven files below with private inputs unset | 52 passed, 15 recording-dependent tests skipped |
| Same seven files with local recorded inputs available read-only | 67 passed, 0 skipped in 53.58 seconds |
| Mobile comparison and CSV/Excel compatibility test using synthetic data | 1 passed |

The desktop and backend suite covered tests/test_round_comparison.py, tests/test_round_explorer.py, tests/test_round_id_history.py, tests/test_captured_clock_comparison.py, tests/test_v4_gui.py, tests/test_time_research.py and tests/test_round_id_research.py. The separate compatibility test was mobile/tests/test_mobile_api.py::test_private_round_comparison_matches_desktop_and_supports_export.

The desktop interaction test used Qt offscreen with a temporary synthetic capture. It exercised the real V4 window, worker callbacks, reference selection, zero tolerance, missing stops, conflict reporting, row activation, navigation and filter invalidation. The existing short-window test now passes at 700 × 360. The screenshots were inspected at 1300 × 910. Recorded checks used the existing SQLite mode=ro path. No recordings, expected-value files or private screenshots are included.

## Limits

- This is a source update. Existing packaged executables have not been rebuilt. The GUI checks used the offscreen Windows Qt platform. The wider project suite and a live capture session were outside the test scope.
- Clock tolerances are clipped to the selected Istanbul calendar day. Use Explorer with the next date as the exclusive end to span midnight. Missing starts cannot be placed on a clock timeline. Exact Round ID lookup remains available for untimed history.
- Protected dates count selected windows overlapping the protected period. Reserved sessions count the sessions held back by the reserve proof. Neither figure estimates how many outcomes were hidden.
- Ordering across all dates requires scanning eligible matches before returning a page. Large custom windows and all-date exports may take longer. Existing cancellation remains available.
- No collector, prediction engine, schema, migration or API endpoint was added or changed.

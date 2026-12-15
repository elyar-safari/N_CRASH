# N_CRASH V4 engineering gap audit

16 December 2026 · [Audited main tree](https://github.com/elyar-safari/N_CRASH/tree/6272dce98fac2e9630732fcb0fdbed2f0647f13e) · Windows

## Executive summary

Keep the seven workspaces. All 28 route targets opened in a synthetic desktop probe. The strongest evidence is for history queries, controlled replay and local browser integration. The most consequential gaps concern losing events during interruptions, attributing predictions to the right occurrence of an ID and knowing which source actually shipped. The newest local executable inspected lacks the new comparison interface. Do not promote this build or claim predictive improvement on this evidence.

The inventory includes 75 requirement rows across eight matrices. The private GitHub branch had two commits at inspection, `bc6adef` (sanitized import) and `6272dce` (desktop history and comparison). Local publication HEAD and remote main agreed. The longer private development history, distribution directory and personal data are outside the published tree. The four audit documents are subsequent work. No product, dependency, configuration, stored data or release migration is part of this review.

### Ten decisions in priority order

1. Measure relay loss and duplicate delivery on restarts and queue overflow before trusting continuous coverage.
2. Reconcile identity across sessions. A forecast key uses the provider ID alone. There were 47 repeated IDs in stored crash evidence.
3. Prove publication time, input availability and scoring cardinality. The time screen flagged 324 current-format records at or after a linked start and 280 without a usable start.
4. Separate Auto, historical median and legacy forecasts in interpretation. The median can legitimately win a tie. Constant-looking values alone cannot diagnose a bug.
5. Bind the packaged executable to the source and locked environment. The attempted isolated V4 build failed.
6. Resolve ordinary-suite failures before declaring a clean checkout reproducible. See the [run ledger](PROJECT_TEST_RESULTS.md).
7. Fix the impossible Missing IDs filter without relaxing the requirements for trusted starts.
8. Provide explicit adjacent-date comparison and specify desktop versus mobile export and ordering parity.
9. Verify revocation, startup and offline exposure on a physical iPhone over private HTTPS.
10. Require an independently witnessed protected evaluation before elevating any candidate. Keep provider output and old release reports separate from measured evidence.

### How to read the evidence

[Tests](PROJECT_TEST_RESULTS.md) records results including every skip and retry. [Documentation review](PROJECT_DOCUMENTATION_CONSISTENCY.md) catalogs other artifacts and cleanup risks. [Roadmap](PROJECT_COMPLETION_ROADMAP.md) gives acceptance gates. Source paths in tables are under `n_crash/` unless a repository root path is evident. Test shorthand `test_X` means `tests/test_X.py`. Scope is the named behavior in each row. VERIFIED requires implementation and a matching successful check. IMPLEMENTED_UNVERIFIED lacks adequate execution. PARTIAL has a material limitation. BROKEN has a demonstrable failure. MISSING has no implementation found. BLOCKED needs external access or evidence. OBSOLETE names a superseded requirement. P0–P3 follow the roadmap.

Every tracked file was inventoried. The source appendix records static inspection, including conditional imports. Targeted code tracing, tests, offscreen navigation and aggregate SQL provide deeper evidence. A parsed file, reachable import or connected signal cannot establish full semantic correctness. No line coverage percentage or exhaustive manual interaction claim is made.

## Desktop route and control matrix

`main.py → gui.main → Window(v4=True) → studio/shell.py → gui.workspace_changed → studio/v4_desktop.py:146`. The probe waited for readiness with the background experiment launcher suppressed, navigated each route and checked current page plus visibility. It found 333 labeled QPushButton observations including nested widgets. All had a receiver on at least one of clicked, pressed, released or toggled. No confirmed dead button or whole-workspace placeholder. Hidden tabs, icons, menus, disabled states, downstream exceptions and persistence need separate action tests. Counts by route appear in the test ledger.

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Observation and status cards | Dashboard | PARTIAL | gui.py, studio/dashboard.py, studio/v4_desktop.py | Live snapshot plus health and research jobs populate cards and shortcuts | Route opened, preparation text at desktop:103, live refresh at gui:1142 | No bound on stale cards after worker failure or proven synchronized cutoff across cards | P1 | Capture and health jobs | Display and test independent freshness and last error
Round Tracker, Live Monitor | Live Monitor | PARTIAL | gui.py, live_times.py, feed_rounds.py | Session events update completed list and live state through change notifications and polling | Qt routes and test_tab_capture, recorded events below | Continuous provider-to-paint timing and gap visibility unmeasured | P0 | Relay, SQLite | Trace one occurrence to both displays after interruption
Built-in Browser, Protocol Explorer | Live Monitor | PARTIAL | embedded_browser.py, embedded_engine.py, browser.py, gui.py | Embedded navigation and separate diagnostic frame/message inspection | test_embedded_browser, test_chrome, Protocol Explorer mounted with no named push button | Provider rendering, nested target failures and long-running refresh unproven | P1 | Qt WebEngine, Chrome | Exercise detach, error and empty models with live diagnostics
Database Intelligence, Calendar | Round History | PARTIAL | database_intelligence_ui.py, database_intelligence.py, gui.py, studio/archive.py | Archive queries, calendar and counts coexist with V4 quality views | Both routes opened, SQL indices below | Different eligibility rules can yield different totals, no universal freshness contract | P2 | Active capture | Show cutoff, eligibility and refresh time for each total
Historical Comparison, Round Explorer, Round Comparison | Round History | VERIFIED | studio/v4_desktop.py:78–98,146–155, studio/v4_time_research.py | Reference selection, ID dialog and shared comparison widget reachable | All three opened and 52 targeted tests passed | No missing route in this scope, limitations below | P2 | Time Research | Preserve shared state on route changes
Research Lab, Research Coordinator, Experiment Manager, V4 Data Intelligence | Mathematics | PARTIAL | research_ui.py, studio/v4_coordinator.py, studio/v4_experiments.py, studio/v4_data.py | Tabs, quality datasets, queues and saved runs | Mounted, refresh on entry and selected polling at v4_desktop:461 | Multiple archives, no single guarantee of equivalent rerun across engines | P1 | Worker and sidecar | Link source run, dataset and rerun receipt
Formula Comparison, Formula Builder, Leaderboard, Statistics | Mathematics | PARTIAL | formula_comparison_ui.py, formula_builder.py, studio/leaderboard.py, gui.py | Compare, author, rank and display summary data | Mounted, ranking link at v4_desktop:73 | No demonstrated parity of ranking universe or missing metric states across panels | P2 | Formula versions | Compare identical inputs and label population and metric
Time Research, Round ID Research | Mathematics | PARTIAL | studio/v4_time_research.py, studio/v4_round_id_research.py | Time studies, shared comparison, identifier studies | Mounted, recorded time and exact-ID queries tested | Exact lookup and statistical association easy to confuse, no verified benefit | P2 | Eligible rounds | Keep lookup separate and show sample restrictions
Prediction Research, Pre-Round Research, Formula Forecast | Mathematics | PARTIAL | gui.py, formula_forecast_ui.py, analysis.py, feed_model.py | Retrospective and active information coexist | All opened, Pre-Round has no labeled push button, live snapshot trace below | Legacy label hides active use, readout refresh during capture loss unproven | P1 | Capture state | Label method, issue time and inactive state explicitly
AI Assistant | Codex AI | PARTIAL | studio/v4_services.py:23–57, studio/v4_ai_research.py | Research and Advanced endpoint tabs initialized lazily | Mounted, both cancel paths wired | External provider interactions and billing evidence missing | P2 | Optional providers | Verify each channel separately
Scientific Verification, Provably-Fair Verifier | Verification | PARTIAL | studio/v4_experiments.py:798+, v4_verification.py, fairness.py, gui.py | Numerical replay and separate supplied-input verifier | Both mounted, test_v4_verification | No provider disclosure chain demonstrated, model replay cannot verify game fairness | P1 | Saved inputs, authentic disclosures | Preserve distinct verdicts and insufficient-evidence states
Settings and Logs, System Health | Settings | PARTIAL | gui.py, mobile_settings.py, studio/v4_services.py:262+, v4_health.py | Logs, service controls, profile, integrity, snapshots and restore | Mounted, Windows pairing test skipped on running instance | Restart and restore drill with independent services missing | P1 | Windows, spare directory | Test on an isolated instance without interrupting collection

The two views without labeled push buttons are inspection surfaces. An empty count does not prove missing functionality. Loading text and worker callbacks exist, as do query validation, empty results and explicit forecast waiting states. No uniform assertion covers first-use empty data, exceptions, cancellation, retry, page reentry and frozen data after disconnection for every route. Historical pages intentionally retain applied parameters and snapshot time. A frozen result set should be identified before a user interprets it as live.

## Live-capture evidence matrix

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Selection and site scope | Live Monitor | VERIFIED | chrome_extension/manifest.json, popup.html, popup.css, popup.js, background.js | MV3 1.5.0, Chrome minimum 125, scoped game site, selected tab and controls | Real Chrome with intercepted synthetic page, scoped and own-window cases | Provider behavior outside this test remains open | P1 | Unpacked extension | Retain host and tab isolation tests
Pairing and expiry | Settings | PARTIAL | browser_pairing.py, chrome_extension/relay.mjs, tab_capture.py:425+ | Short invitation, persisted client, signed hello and authenticated messages | 300 s invitation, 90-day credentials, 60 s skew checks, restart fixture | Operational expiry during outage and clock changes unproven | P1 | Windows credential store | Exercise expiry, revocation, retry and explicit re-pair only when needed
Frames, child targets and socket open | Live Monitor | VERIFIED | chrome_extension/background.js:210,452–483, telemetry.mjs, browser.py | Flattened CDP attachment, child frame and worker events, scoped socket map, late discovery from recognized payload | Real Chrome already-open case and Chrome/Edge nested tests, synthetic feed | No reconstruction of missing frames before attachment | P1 | CDP | Keep pre-attachment interval unknown
Registration and recovery | Live Monitor | PARTIAL | feed_rounds.py, tab_capture.py, storage.py | Registration history can recover results for known starts and retain history provenance | 713 parsed registrations, 4,660 history rows, recovery test | 4,640 history rows have no start and all lack crash time | P1 | Registration payload | Keep unknown times null, track recovered versus observed
Stage and start | Live Monitor | PARTIAL | feed_rounds.py, formula_forecast.py, round_explorer.py:24–37 | Stage announces target, start binds integer provider ID and event timestamp | 79,084 stage and 79,100 start events, 65,061 stage records | Counts do not imply one-to-one coverage, missing and repeated phases unexplained | P0 | Incoming messages | Reconcile by session, occurrence and receipt
Crash, multiplier and receipt | Live Monitor | PARTIAL | feed_rounds.py, storage.py, round_explorer.py:38–44 | Event score and stop corroborated separately from collector observation | 79,112 parsed crashes, 79,435 crash-labeled rows, 356 without start, 323 without crash time | Row label alone insufficient for exact attribution | P0 | Raw linkage | Report incomplete links and never substitute receipt time for an event
Non-provider observations | Live Monitor | PARTIAL | chrome_extension/chart.mjs, history.mjs, history_page.mjs, history_diff.mjs, chart_rounds.py, chart_ocr.py, chart_digits.py | Visible list differences and chart samples use separate evidence, local screen identity and inferred timing | Node history checks and browser history fixture, no separate screen class in aggregate sample | Real OCR and repeated or reordered scores not established | P1 | Visible UI, OCR | Label inference and preserve missing provider ID and timestamps
Malformed, duplicate and missing messages | Live Monitor | PARTIAL | telemetry.mjs, tab_capture.py:69+, ingress.py, storage.py | Bounded projections and validation, per-connection sequencing, normalization and gap tracking | Node telemetry tests, SQL shows 47 repeated IDs across rows | No durable end-to-end uniqueness proof under ambiguous retries | P0 | Socket and session identity | Inject malformed, duplicated and reordered batches
Acknowledgement and backpressure | Live Monitor | PARTIAL | chrome_extension/background.js:59–187, relay.mjs, capture_controls.py, tab_capture.py:454–491 | Up to 512 queued events, 100 per batch, 128 frames and 1,024 sockets, response and control acknowledgement, replay announcements | Relay and desktop-controls tests, overflow and disconnect branches in code | Memory queue cannot restore evicted events or prove durable commit on lost response | P0 | Relay and SQLite | Surface gap counts and test loss immediately before and after commit
Restart without needless pairing | Live Monitor | VERIFIED | chrome_extension/background.js:512–521,636+, relay.mjs, browser_pairing.py | Reuses saved pairing, reattaches and reannounces after reconnect | Real Chrome test_paired_chrome_recovers_after_relay_and_browser_restarts passed on synthetic content | No guarantee of uninterrupted provider stream | P1 | Valid saved pair | Retain signed recovery and expire invalid pairs
Current live end-to-end run | Dashboard | BLOCKED | gui.py:1697+, live_times.py, tab_capture.py | Selected-tab listener and separate isolated monitor feed SQLite, then live snapshots | Recorded database plus real browser fixtures only | No witnessed live provider run, restart or simultaneous display reconciliation | P0 | Authorized live session | Collect redacted counts and latency, no account snapshots

The isolated browser.py CDP route, Qt embedded browser and the selected regular-tab extension have separate lifecycles. The diagnostics surface is not another background collector. For a regular tab the popup selects scope, background.js attaches CDP targets, telemetry.mjs projects allowed incoming SignalR fields, relay.mjs sends an authenticated batch and tab_capture.py dispatches the events. feed_rounds.py updates session records in storage.py, then gui.py requests LiveRounds snapshots for display. Registration is historical context, OnStage announces an upcoming ID, OnStart establishes an actual start and OnCrash supplies outcome evidence. An event timestamp is usable only when the event supplies it and the link checks succeed.

The extension sends bounded telemetry to the desktop rather than a browser profile. The loopback POST handler accepts `/pair` (enroll), `/hello` (authenticate), `/start` (session), `/waiting` (idle), `/events` (batch and commands), `/history` (visible results), `/chart` (samples) and `/stop` (final sequences). Body bounds, allowed origin and authentication branches precede capture dispatch. Signed transport success, control command acknowledgement and durable event persistence are three different checks. Chart and history acquisition can pause during retries. Nested and missed-open fixtures show recovery after a recognizable event, with no proof that earlier events were observed. The other CDP and embedded paths cannot be used as evidence for the extension path.

## Round History

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Historical Explorer | Round History | VERIFIED | round_explorer.py:24–177, studio/v4_round_explorer.py | Istanbul local dates, quick periods, inclusive start and exclusive end, including a real overnight range | test_round_explorer:35,55,80 with recordings and test_round_comparison:355 | No gap for tested windows | P2 | Corroborated OnStart | Keep boundary fixtures
ID search, sort, paging and detail | Round History | VERIFIED | round_explorer.py, studio/v4_round_explorer.py, round_id_history.py, studio/v4_round_id_history.py | Numeric ID, partial and exact search, six sorts, page default 50, applied snapshot, detail and history drill-through | test_round_comparison:388 plus recorded Explorer and ID cases | Cross-page duplicates need dataset-level visibility beyond page highlighting | P2 | Stable snapshot | Regression-test tied sorts under new ingest
Missing IDs option | Round History | BROKEN | round_explorer.py:24–37,116,142, studio/v4_round_explorer.py:91, mobile_api.py:279 | Filter demands null or blank ID while mandatory start joins require equality to feed- plus an integer | Predicates mutually exclusive even if corrupt rows exist | No valid return path for requested data | P1 | Admission policy | Disable with reason or provide separate diagnostic list outside trusted results
Event time and provenance | Round History | VERIFIED | round_explorer.py:24–44, round_comparison.py:163–270 | Original IDs, starts, crash instant, multiplier and receipt remain distinct. Missing stops can remain unavailable | test_round_comparison:97,195,487,502 | No invented stop or new ID required | P1 | Event links and as-of | Preserve cross-score negative tests
Clock comparison and No Match | Round History | VERIFIED | round_comparison.py:76–107,304–426, studio/v4_round_comparison.py | Literal clock or actual reference, different IDs across dates, zero through 86,400 whole seconds, signed deltas, multiple rows and No Match | test_round_comparison:83,219,254,301 plus desktop flow | Unavailable and excluded counts must stay distinct from a true empty match | P1 | Reference and permitted dates | Preserve original time precision
Repeated and conflicting records | Round History | PARTIAL | round_comparison.py:189–222, round_explorer.py:108–153 | Comparison collapses duplicate captures and suppresses conflicts. Explorer flags repeat evidence | Conflict and receipt negatives passed, 47 repeated IDs in aggregate | Repeated display and canonical comparison have different semantics | P1 | Identity policy | Show reason and count on both surfaces
Ordering, export and details | Round History | VERIFIED | round_comparison.py, round_comparison_export.py, studio/v4_round_comparison.py | Score mode can order across dates before paging. Advanced modes retain ordering rules. CSV and XLSX include selection and identity | test_round_comparison:117,135,167,334,388 | No missing comparison export in exercised scope | P2 | Same query and cutoff | Preserve ordering across pages and downloads
Standalone Explorer export | Round History | MISSING | studio/v4_round_explorer.py, mobile/src/round-explorer.tsx, mobile_api.py | Explorer can supply a comparison reference, export is scoped to comparison | No direct Explorer export action or endpoint found | Download exact Explorer filters and sort, if intended | P2 | Agreed scope and exposure policy | Distinguish dataset in UI before adding an export
Adjacent-date tolerance | Round History | MISSING | round_comparison.py:105,304–311 | Clock tolerance clips to one day. Window mode requires increasing times within that day | Bounds use max with zero and min with DAY, test_round_comparison:301 | No opt-in traversal to neighboring dates | P1 | Protected interval checks | Add explicitly named mode only after boundary tests
Mobile parity | Round History | PARTIAL | mobile_api.py, mobile/src/round-comparison.tsx, mobile/src/round-explorer.tsx | Shared Python queries and comparison downloads, mobile paging | 320 and 430 pixel recorded browser tests passed | Request lacks independent desktop score_order, physical file handling unknown | P2 | PWA contract | Compare row keys and download sequence across clients

### Midnight decision

Support adjacent dates as a **separate opt-in**. The existing clock question is meaningful. At 00:00:05 with ±10 seconds it excludes 23:59:55 on the preceding day. Explorer already supports a continuous range across that midnight. A crash after midnight does not move a round to its finish date.

For each selected anchor date combine the verified reference clock or explicit clock with the Istanbul zone. Convert that real instant to UTC integer microseconds. Use a closed ±tolerance interval represented by a half-open upper bound plus one microsecond. Resolve nonexistent or ambiguous local wall times explicitly. Split at actual local date boundaries and enforce cutoff, session reserve, as-of and receipt eligibility **before reading outcomes on every piece**. Mark inaccessible pieces unavailable, including when only part of a window is visible. Never wrap a clock using modulo arithmetic. Keep anchor date, actual event date, original ID, session occurrence, signed difference and absolute difference. Deduplicate within each anchor, state whether overlapping anchors repeat a round, and exclude a reference by occurrence only when requested. Apply one deterministic ordering before pagination and export. Test ±0, exact endpoints, fractional seconds, month and year rollover, overlaps, protected neighbors, conflicting IDs and late receipts on both clients.

## Prediction and evaluation

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Legacy stage estimator | Mathematics | PARTIAL | tab_capture.py:319–400, analysis.py:358+, feed_model.py, forecast_records.py | Optional forecast_threshold branch reads completed history and stores round_forecasts | gui.py:1697 selected-tab call omits threshold, parameterized capture tests exercise it | Other callers and saved history still support historical median and ID-only updates | P1 | Caller options | Keep legacy rows labeled and test default desktop never invokes writer
Live snapshot writer | Mathematics | VERIFIED | gui.py:1142, live_times.py:229, formula_forecast.py:380–472 | Active worker enables stage-driven freeze into research_runs. Preview and saved current are distinct | test_formula_forecast, stored version round-formula-forecast-1 | Specific tests do not identify which executable wrote historical records | P1 | Eligible stage and history | Keep version and source label visible
Historical, recent, geometric, weighted, same-hour and same-minute | Mathematics | PARTIAL | formula_forecast.py:63–153,380+, formula_forecast_ui.py | Baseline median up to 2,000 completed observations plus rolling, log, weighted and Istanbul clock alternatives | Formulas in calculate and clock history, stored baseline counts below | Method availability varies by sample, forecast and summary can look alike | P1 | Prior eligible rounds | Show method, n, evaluation cutoff and insufficient data
Fitted candidates and symbolic trees | Mathematics | IMPLEMENTED_UNVERIFIED | live_formula_models.py:15–24,133–261, formula_library.py, time_research_formulas.py | Training bank includes library and time methods, saved or discovered trees. Some distributions yield fitted constants | 120 minimum, up to 4,000 fitting rows and 20,000 context, refit interval 16, test_live_formula_models | Exact active methods and fitting success on a fresh live run not measured | P1 | Optional libraries, history, saved plans | Record method availability, constant-output reason and version by target
Auto, consensus and high threshold | Mathematics | PARTIAL | formula_performance.py:47–69, formula_forecast.py:415–441, high_threshold.py | Auto selects eligible common-round wins, consensus is median of available estimates, high forecast checks prior qualification | Ties favor historical, no positive wins gives no choice, qualified trial must predate announcement | No guarantee median can never return, high probability is a different target | P1 | Recent scored rows and prior trial | Test forced ties, cold start, missing models and fallback labeling
Timing and stale state | Live Monitor | PARTIAL | formula_forecast.py:158–247,443–448, live_times.py | Immediate transaction rechecks latest stage within 20 s and known phase. Late excluded, missing start unverified after window, pre-start result wait up to 120 s, current gated by activity | test_formula_forecast and timing counts below | Saved time precedes commit, does not prove display before start or clock alignment | P0 | Clock sync, worker scheduling | Measure receipt, publish, commit and paint versus provider time
Target identity and exactly-once scoring | Mathematics | PARTIAL | formula_forecast.py:134–135,209–247,312–365, tab_capture.py:340+, formula_performance.py | Hash of version and ID limits duplicate writes. Scoring is recomputed against observed state | Repeated IDs, unlinked rows and unique run counts below | Unique run does not imply correct session, immutable outcome adjudication or one score for every completion | P0 | Canonical occurrence and receipt | Test ID reuse, competing sessions, late corrections and repeated replay
Paired baseline and selection | Mathematics | VERIFIED | formula_performance.py:90+, formula_forecast.py:63–80 | Valid positive predictions on Scored · pre-start rows, paired absolute errors against stored historical median and separate common set | test_formula_performance and explicit eligibility branch | No statistical superiority implied by round wins or rank | P1 | Same targets and units | Preserve common denominator and coverage
Availability and leakage | Verification | PARTIAL | research_data.py, feature_provenance.py, leakage.py, live_formula_models.py:151+, datasets.py | Availability and temporal proofs, development boundary, input fingerprints, staged training | test_v4_feature_provenance, test_v4_development_boundary and benchmark controls | Not every legacy feature, cache, manual rerun or prior model choice independently reconstructed | P0 | Timestamped snapshots and provenance | Rebuild inputs strictly as of issue time, perturb future data
Protected evaluation | Verification | PARTIAL | datasets.py:25,79, captured_clock_comparison.py:97–122, round_comparison.py:122–138, phase2_models.py:207+ | Development cap and separate primary and replication reserves. Phase 2 selects using validation | test_round_comparison:153 checks protected reference and export, reserve uses two batches of 5,000 with session exclusions | This is scoped protection. Live tracking, general browsing and unrestricted historical analyses cannot be treated as blind final evaluation | P0 | Sealed manifest, independent evaluator | Audit every candidate input and access log before one frozen evaluation
Reliable predictive improvement | Verification | BLOCKED | research.py, phase2.py, formula_performance.py, v4_verification.py | Benchmarks, replay and retrospective diagnostics available | No independent prospective superiority result established in this audit | Precommitted criterion, interval, replication and complete eligibility ledger | P1 | Untouched cohort and locked model | Report inconclusive until independently replicated

### What the user actually sees

The Live research card in gui.py:1146-1175 shows the most recently verified multiplier and receipt time. A separate Historical median card is explicitly descriptive. The same snapshot also updates Formula Forecast. In formula_forecast_ui.py:550-589 that view uses saved current formulas when eligible, otherwise preview values. Auto with no current target displays no upcoming value. Manual selection can show a historical preview. Current estimates, consensus and waiting states have distinct captions. The remaining concern is the method a user thinks was selected and the age of the last successful refresh when the worker stops. The source has explicit overdue, gap, overlap, future-date and clock warnings. Their existence alone cannot prove prompt invalidation after a stalled callback.

### The 1.94× issue and actual outcomes

In one read-only sample, 15,598 of 15,602 legacy records named Historical median. All 10,409 estimates equal to 1.94 had that label. 15,517 contained an actual. An ID plus session left join found 53 unmatched records and two missing actuals with a non-null matching result. No differing non-null joined actual was found. A Julian-day screen found 15,452 earlier, 93 at or after start, and 57 without a start. These checks establish a real legacy concentration. They do not prove a hard-coded value.

For valid JSON outputs of `round-formula-forecast-1`, a first screen found 62,411 distinct IDs in 62,411 rows, 235 without any crash-labeled ID match, 47 with multiple matching rows and 61,969 with a non-null multiplier somewhere in that ID group. A later independent read found 62,423 rows, 61,819 created before the earliest linked start, 324 at or after and 280 lacking a linked start. The latter comparison parsed full ISO instants. In that read 3,196 historical cells equaled 1.94. Of 60,398 non-null `automatic_formula.key` fields, zero named `historical`. No current Auto selection of that named baseline was observed. Other models can equal it, and `closest_order` explicitly prefers historical on tied wins. A guarantee against silent recurrence would be unjustified. These are aggregate diagnostic joins by ID, not the application's scoring algorithm or a count of proven errors. The live file changed between reads. No model fitting or holdout selection was performed on these counts.

### Mathematics and research matrix

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Laboratory, formula research and discovery | Mathematics | PARTIAL | research_ui.py:33–167, formula_ui.py, formula_lab.py, studio/v4_discovery.py | Research Lab tabs host benchmark, diagnostics, research, discovery and adaptive search | Mounted, test_formula_lab and test_automatic_discovery | Optional external engines and failure recovery not exercised end to end | P2 | Native and optional engines | Verify engine receipt and cancellation per backend
Builder and Registry | Mathematics | PARTIAL | formula_builder.py, formula_expression.py, formula_registry.py, studio/registry.py, registry_eval.py | Versioned expressions and catalog inspection or evaluation in Lab and advanced tools | test_v4_formula_builder, registry contract and evaluation tests | Catalog entry alone does not prove execution, successful fit or live availability | P1 | Compatible inputs and engine | Produce per-entry input, method, UI and failure receipts
Formula Comparison and historical evaluation | Mathematics | PARTIAL | formula_comparison_ui.py, comparison_diagnostics.py, studio/registry_rankings.py, studio/registry_study.py | Saved outcomes and registry rankings expose different eligible sets | test_v4_comparison_diagnostics, route probe | No universal comparable cohort across archives | P1 | Sample, target and metric identity | Reject incompatible comparisons with visible reason
Experiment Manager and Coordinator | Mathematics | PARTIAL | studio/v4_experiments.py:118–131,392,779–792, experiments.py, experiment_worker.py, research_plans.py | Draft, queue, status changes, open, compare, export, plan jobs and separate scientific replay | test_v4_experiments except PDF, test_v4_3_research_plans | No proof every historical engine can replay on clean machine, no universal one-click clone demonstrated | P1 | Dataset, runtime and sidecar | Reopen after restart and compare fingerprints across formats
Experiment PDF | Mathematics | BROKEN | v4_reports.py:95, v4_pdf.py:34–42 | ReportLab renderer selected by extension | test_archived_visuals_and_pdf_export failed in available environment | ReportLab unavailable | P1 | Locked ReportLab | Retest clean package and source with declared dependency
Time and ID studies | Mathematics | PARTIAL | time_research.py, round_id_research.py, temporal_research.py, studio/v4_time_research.py | Descriptive windows and identifier features separate from exact-ID history | Recorded tests and test_round_id_research | Statistical association across sessions not demonstrated prospectively | P2 | Representative data | Test clock nulls and reordered ID controls
Phase 2 and Event Replay | Mathematics | PARTIAL | research_ui.py:144–146, phase2_ui.py:23–40,203–205, phase2.py, replay.py | Run, load, compare, replicate and export Phase 2. Replay supports load, pause and resume | test_phase2, wiring in UI | Replay is offline, actual restart under partial or interrupted capture unverified | P2 | Retained inputs | Exercise failed load, pause and equivalent replay after restart
Benchmark, calibration and intervals | Mathematics | PARTIAL | research.py, research_ui.py:108–123, research_statistics.py, phase2_statistics.py, reliability.py | Offline models, separate calibration view, score and interval diagnostics | test_research, test_v4_calibration_context, test_v4_statistical_references | Nominal coverage under dependence and real calibration stability unestablished | P1 | Prospective predictions and sufficient support | Report counts, reliability bins, held-out scores and time-block uncertainty
Drift and temporal ablation | Mathematics | PARTIAL | drift_monitor.py, temporal_ablation.py, v4_math.py, phase2_models.py:207–230 | Research diagnostics and matched feature comparisons with adjusted selection | Mathematical methods and Phase 2 output, temporal tests | No continuously monitored live response policy demonstrated | P2 | Time blocks and method selection | Expose run scope, detection delays and false alarms
Bayesian and conformal | Mathematics | PARTIAL | bayesian_predictive.py, bayesian_bands.py, hierarchical_bayes_sampling.py, phase2_statistics.py:65–141, phase2.py:206–258 | Prior-dependent estimates and log-scale split conformal bounds, calibration fingerprint and Wilson coverage diagnostic | Bayesian tests, test_phase2 and reference tests | Exchangeability, prior sensitivity and independent interval coverage on field data unproven | P1 | Disjoint training, calibration and evaluation | Stress regime shifts and sparse bands, expose assumptions
SHAP explanations | Mathematics | PARTIAL | phase2_models.py:237–253, phase2_ui.py:73, phase2.py | Centered standardized logistic contributions in log odds, missing indicators clustered, additivity error checked | Explainable AI tab and reconstruction equation | Not general SHAP for arbitrary nonlinear models or causal evidence | P2 | Logistic fit and training background | Label scale and model support, test correlated inputs
Scientific verification | Verification | VERIFIED | studio/v4_experiments.py:801–831, v4_verification.py:170–519 | Verify selected experiment, read receipt, run references and negative controls | test_v4_verification and independent reference tests | Scope limited to supported saved calculations | P1 | Exact archived evidence | Preserve unsupported and inconclusive verdicts

The protected development boundary is `2026-11-27T21:00:00Z`, midnight in Istanbul. Reserve discovery uses timing witnesses before allowing later descriptive comparisons. No inference about the contents of reserved outcomes is needed. A sealed evaluation must additionally restrict selection, repeated inspection and information carried through other screens. A model trained for live exploration and an independently locked test candidate have different evidentiary roles. No wagering workflow was enabled.

## Codex AI

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Research provider configuration | Codex AI | PARTIAL | studio/v4_services.py:23–57, studio/v4_ai_research.py:412–484, research_providers.py:467+ | Codex and Claude CLI discovery, authentication probes and provider settings, executable and memory controls | test_v4_1_ai_research, test_v4_1_provider_memory and event-stream cases | A successful probe cannot establish usable paid execution or model access | P2 | External CLIs and authorized accounts | Run an approved minimal synthetic request separately per provider
Advanced endpoint and local model | Codex AI | IMPLEMENTED_UNVERIFIED | ai_assistant.py:37–78,318+, studio/v4_services.py:109–243 | OpenAI-compatible discovery and selection, loopback HTTP, remote HTTPS, Windows credential operations and stream previews | test_v4_ai and endpoint validation, no hosted model started | Running local model, timeout behavior on blocked sockets and compatibility unverified | P2 | Existing server and model | Use controlled streaming service to check cancel and blocked reads
Approval and billing | Codex AI | PARTIAL | studio/v4_ai_research.py:426–437,521–578, ai_research.py:346+, ai_assistant.py:323,407 | Research uses a prepared digest and explicit check. Advanced endpoint consumes authorization for external discovery or ask | Gate checks in code and AI tests | Loopback exempt even if forwarding to paid service. Advanced consent is a flag, not bound to exact payload. No cost cap demonstrated | P1 | Provider cost and trust policy | Test edited destination and prompt, local proxies and one-shot authorization
Context, tokens and termination | Codex AI | PARTIAL | ai_assistant.py:41–51,349–474, research_providers.py:134–207, studio/v4_ai_research.py:622–647 | Endpoint 1,000–50,000 context characters, 32–4,096 requested output tokens, 2–120 s timeout. CLI cancellation, deadlines, usage parsing and unavailable label | Code paths and mocked provider tests | Character limit does not guarantee tokenizer fit. Unavailable usage cannot be reconciled to billing | P2 | Provider events and tokenizer | Check truncated stream, malformed usage, delayed terminal response and cancellation
Archive and independent checks | Codex AI | PARTIAL | ai_research.py:355–442,568–622, studio/v4_ai_research.py:627–684 | Research sessions, attempts, events, report history, export and supported independent expression checks | Archive and offline research tests | Advanced answer display has no equivalent durable chat transcript demonstrated. Local checks cannot verify arbitrary prose | P2 | Archive and supported claim type | Show unsupported claims and keep transcript scope explicit
Project and experiment access | Codex AI | PARTIAL | research_review.py:69–136, research_tools.py, research_mcp.py, research_providers.py:510+, studio/v4_source_review.py | Git revision and blob identities bind approved source reviews. Restricted tools supply selected summaries and experiment evidence | Review test failed in archive, passed in Git clone. Codex CLI uses ephemeral read-only sandbox | No general repository inspection through attached evidence. Historical Git objects may be absent from sanitized branch | P1 | Git checkout, approved evidence and ACL | Verify missing revisions and tampered review fail closed, never send working tree by default

The CLI research path and the optional endpoint have distinct trust boundaries. The CLI's noninteractive flags do not replace application authorization. Source-review receipts identify the reviewed material. Their existence is not evidence a model read every file. The application’s local arithmetic, replay and reference checks should be cited separately from generated text. No paid inference, credentials or provider content were needed here.

## Mobile companion

Windows Settings → `mobile_settings.py` → `mobile_runtime.py` → `mobile_api.py` → `StudioData` in `mobile_data.py:143` with `LiveRounds(read_only=True)` → existing capture and selected research projections. `mobile_tls.py` and Tailscale Serve configuration support private HTTPS. `mobile/src/main.tsx` consumes HTTP projections and `connection.ts` observes revisions. Pairing and report publication write to dedicated stores. No second capture database is required by this architecture.

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Pair, device identity and revoke | Settings | PARTIAL | mobile_auth.py:10–82, mobile_api.py:193–230, mobile_settings.py | Origin-bound single-use 300 s ticket, hashed device token, 30-day Secure HttpOnly Strict cookie, revoke and logout | API tests, transactionally consumes ticket, 24 attempts per minute, 1 KiB pairing body | Active Windows service prevented isolated Settings test | P1 | Spare Windows instance | Pair and revoke through Settings, verify old cookie and socket rejected
API authorization and exposure | Settings | PARTIAL | mobile_api.py:149–425, mobile_data.py, mobile_reports.py | Host and origin checks, device dependency, scoped fields, separate approved report projection, OpenAPI disabled | API tests and route inventory below | No independent field-by-field field-device privacy review or external topology verification | P0 | Private origin and synthetic canaries | Verify no raw events, account fields, secrets or unapproved reports leave Windows
Synchronization and offline use | Settings | PARTIAL | mobile/src/connection.ts:31–168, mobile/src/cache.ts, mobile/public/sw.js | Revision socket, stale close after 14 s, backoff 1–15 s plus jitter, resume, invalid-session purge, shell and bounded view caches | Browser offline, retry and AI withdrawal tests | Offline device cannot learn immediate revocation. Cache can remain available until local expiration or contact | P1 | Device storage and connectivity | Test locked, expired, revoked, offline and owner-change states
Daily and historical data | Round History | VERIFIED | mobile/src/daily-scores.tsx, round-explorer.tsx, round-id-history.tsx, round-comparison.tsx under mobile/src | Exact ID, custom dates, time filters, multi-date results, navigation and paging | Recorded viewport cases and Windows daily-score parity retry passed | Limited to automated browser coverage | P2 | Shared capture queries | Retain recorded tests with private inputs external
Export and device layout | Round History | PARTIAL | mobile_api.py:322–339, mobile/src/round-comparison.tsx:154–177, style.css | CSV and XLSX streamed from server, UI download controls and responsive shell | TypeScript, production assets, Chromium and WebKit fixtures | Safari Files download, safe areas and installed-app lifecycle unobserved | P2 | Physical iPhone | Verify file contents, rotation and interruption
Private route and Windows restart | Settings | BLOCKED | mobile_runtime.py:86–199,217–289, mobile_tls.py, Setup_N_CRASH_Mobile.ps1, Start_N_CRASH_Mobile.ps1 | Explicit start and stop, route diagnostics including public-route detection | Runtime code and local tests only | Actual tailnet path, power cycle, startup policy and physical iPhone reconnect not witnessed | P1 | Test PC, private tailnet and iPhone | Run private-only restart drill and verify correct database and no unintended public access

IndexedDB has a one-day age bound, 20 entries, 192,000 bytes per view and 1,000,000 total bytes. These are application retention rules. They do not establish secure erasure or encryption. The service worker caches shell assets. Approved AI reports have a separate no-cache test.

### HTTP and WebSocket inventory

All paths below are defined in `mobile_api.py:189–425`. Device routes use a valid origin-bound device, with additional same-origin checks on writes. Tests exercise the API and browser flows, without a complete success and denial matrix per path on physical hardware.

Method and path | Permission | Source and purpose
---|---|---
GET /healthz | Health exception under host rules | Service and current UTC
GET / and static mount / | Shell | Built index, manifest, icons, application assets and service worker
POST /api/pair | Origin and valid ticket | Devices.claim, sets cookie
GET /api/session | Device | Device projection, revision and time
POST /api/logout | Device and origin | Revoke and clear cookie
GET /api/collector | Device | Collector status projection
GET /api/overview | Device | Windowed summary
GET /api/rounds | Device | Bounded round list and search
GET /api/daily-scores | Device | Filtered daily results and cursor
GET /api/round-explorer | Device | Shared Explorer query and page
GET /api/round-id-history | Device | Exact ID records
GET /api/round-comparison/reference | Device | Reference candidates
POST /api/round-comparison | Device and origin | Shared comparison selection, offset and cutoff
POST /api/round-comparison/export/{kind} | Device and origin | CSV or XLSX streamed in 64 KiB chunks
GET /api/database | Device | Database inventory
GET /api/registry | Device | Formula library projection
GET /api/research | Device | Research archive page
GET /api/verified-studies | Device | Verified study summaries
GET /api/ai-reports | Device | Explicit publication store
GET /api/estimates | Device | Estimate history
GET /api/legacy | Device | Earlier forecast pages
GET /api/comparison | Device | Formula or archive comparison, separate from time matching
WS /api/sync | Origin and device rechecked | Revision notifications, closes on invalid device or unexpected traffic

Other surfaces include authenticated loopback capture POSTs listed earlier, client-side CDP and inference requests, local MCP tools and the fixture HTTP handlers in `studio/v4_acceptance.py`. Those fixture handlers are outside the companion server. No game-control endpoint is required for this audit.

## Storage, migration and recovery

Feature | Workspace | Status | Source | Existing behavior | Evidence | Missing work | Severity | Dependencies | Next action
---|---|---|---|---|---|---|---|---|---
Capture schema and migration | Settings | PARTIAL | storage.py:190–371, ingress.py:57 | Foreign keys on connect, WAL, pre-upgrade backup for existing older versions, immediate transaction, rejects future versions | v13 observed with zero quick-check or foreign-key findings | Every historical upgrade and disk-full interruption not replayed | P0 | Sanitized predecessor fixtures | Crash-test upgrades on copies, compare data and startup recovery
Versioned research and auxiliary stores | Mathematics | PARTIAL | v4_store.py, research_plans.py, ai_research.py, research_coordinator.py, mobile_auth.py | Separate research lifecycle and data-access boundaries | v4 sidecar passed read-only checks. Other store DDL inspected | No unified recovery contract covering all ancillary state | P1 | Manifest and secure key handling | Inventory required files and exclusions by restore purpose
Identity, time and retention | Round History | PARTIAL | storage.py, ingress.py, feed_rounds.py, istanbul.py, research_data.py | Session-scoped event links, normalized UTC, Istanbul display, separate observed and provider clocks | SQL counts, timing screen and recorded comparisons | ID-only consumers remain, no bounded retention of capture demonstrated | P0 | Source provenance and storage capacity | Track gaps and growth without automatic pruning
Growth and query cost | Settings | PARTIAL | storage.py, round_explorer.py, round_comparison.py, v4_health.py | Range index, paging, validation subqueries and health sampling | 4,612,272,128-byte capture at sample, 2,068,687 raw rows, index used for simple start range | No concurrent tail-latency or long-read WAL growth measurement | P3 | Representative copy and disk headroom | Profile filtered queries, deep pages and exports under concurrent load
Managed snapshots and restore | Settings | PARTIAL | v4_health.py:136–229, studio/v4_desktop.py:229–232,309–314, studio/v4_services.py:422–446 | SQLite backup API, hash manifest, schema check and separate restore target. Default cadence Off, retention five | test_v4_health, code inspection | Two snapshots may reflect different instants. No real recovery drill, no evidence the user has a current backup | P0 | Secure separate volume and quiesced copy | Rehearse restoration and verify cross-store fingerprints before cutover
Clean build and binary identity | Settings | BROKEN | N_CRASH_STUDIO_V3.spec, requirements-studio-lock.txt, studio/shell.py | V4 build branch with metadata and identity | PyInstaller failure and four missing embedded markers in test report | Current source absent from inspected distribution | P1 | Locked environment | Build in separate directory, bind hash and revision, smoke test
Legacy release as current proof | Settings | OBSOLETE | reports/FINAL_COMPLETION_REPORT.md, PROJECT_AUDIT_EXPORT/DATABASE_SCHEMA.sql | Historical snapshot and example schema | Current commit, migration chain and executable differ | Existing provenance must be retained | P3 | Documentation index | Label historical scope and point to current evidence

### Schema ledger

Version | Capture changes from storage.py
---|---
1 | Sessions, frames, connections, raw messages, parsed events, rounds, event links, protocol evidence, errors, experiments, predictions and verification base plus the original candidate_features table
2 | Resource observations
3 | Legacy round forecasts
4 | Estimated multiplier
5 | Baseline and multiplier method fields
6 | High-threshold and streak context
7 | Chart evidence fields
8 | Context fields
9 | Feed context
10 | Message arrival, research runs, reveal checks and append-only safeguards
11 | Further research immutability guard
12 | Capture receipts and watermarks, round stages, reveal links and lookup indexes
13 | Feature materializations and candidate feature table transition

`ingress.py` also provisions normalization on demand. `v4_store.py` applies datasets (1), formula versions (2), experiments, events and results (3), verification receipts (4). `research_plans.py` adds plan, job and event tables. `authored_formula_evidence.py` and `discovery_archive.py` have lazy evaluation and discovery tables. Their absence from a particular store does not prove a failed upgrade. `ai_research.py` uses application identity and transactional schema creation for sessions, events, attempts, reports and approved source receipts. `research_coordinator.py` defines hypotheses and assessments. `mobile_auth.py` owns pairing and devices. `mobile_reports.py` owns publications.

`storage.project_root` distinguishes frozen bindings from source and `N_CRASH_DATA_DIR` can select a different root. Starting another checkout with defaults can create or select another capture. Confirm resolved path and identity first. The normal `capture.research-v4.sqlite3` is distinct from raw capture. `ai-research.sqlite3`, `hypotheses.sqlite3`, `devices.sqlite3` and `ai-report-publications.sqlite3` have distinct purposes. No gratuitous second raw database was established. Managed backups cover capture and optional research sidecar. Treat auxiliary archives separately, especially credentials, device revocation and published material. Do not assume restoring a device store is safe. A backup should never be tested by replacing the only live database.

## Preserve and verify

Keep the existing seven-workspace shell, shared comparison widget, exact ID history, corroborated Explorer windows, CSV/XLSX comparison implementation, synthetic authenticated Chrome restart fixtures, paired-error scorer, independent replay receipts and bounded mobile views. Their tested scopes already work. Rebuilding them would add regression risk.

**External blockers** include a controlled live provider session, verified desktop and collector clock relationship, an isolated Windows companion, physical iPhone and authorized private HTTPS path, matching locked Windows packaging environment including ReportLab, optional real AI endpoints and authorized requests, authentic provider fairness disclosures, independently sealed evaluation material and historical receipts absent from the sanitized repository. The optional Torch runtime was available on retry. No installation was performed.

**Final evidence boundary.** Source has broad functioning paths plus concrete gaps. Tests have a remaining PDF failure and an active-service skip. Real browsers passed controlled local scenarios. Current live-provider continuity remains unverified. The inspected Windows executable predates current functionality and the isolated build failed. Physical iPhone behavior remains unverified. There is no demonstrated reliable out-of-sample predictive advantage.

## Source inspection index

Static inspection at the baseline. Each row gives the source, size, number of class and function definitions including nested definitions, a sample top-level symbol, potential reachability via D (desktop main), M (mobile API or runtime), T (test modules), S (scripts) and number of test files directly importing the module. Conditional references count. Dynamic loading, indirect tests, package initializers and actual execution cannot be inferred solely from this table. All 234 package modules compiled. 227 lie in the desktop import closure and 189 have direct test imports. See the test ledger for actual execution and the documentation catalog for other scripts.

Path | Lines | Definitions | Example symbol | Roots | Direct tests
---|---:|---:|---|---|---:
`main.py` | 98 | 0 | - | D | 0
`n_crash/__init__.py` | 0 | 0 | - | DMTS | 85
`n_crash/adaptive_time.py` | 350 | 15 | `clock_position` | DMTS | 14
`n_crash/ai_assistant.py` | 478 | 29 | `Endpoint` | DMTS | 6
`n_crash/ai_research.py` | 769 | 31 | `Task` | DMTS | 12
`n_crash/analysis.py` | 874 | 35 | `timestamp` | DMTS | 3
`n_crash/audit_view.py` | 111 | 6 | `completion` | DTS | 1
`n_crash/authored_formula_evidence.py` | 158 | 5 | `scalar_value` | DMTS | 1
`n_crash/automatic_discovery.py` | 391 | 19 | `Configuration` | DMTS | 3
`n_crash/bayesian_band_references.py` | 122 | 6 | `metric` | DMTS | 1
`n_crash/bayesian_bands.py` | 145 | 6 | `training_purge` | DMTS | 1
`n_crash/bayesian_predictive.py` | 167 | 8 | `fitted_posterior` | DMTS | 1
`n_crash/benchmark_features.py` | 139 | 4 | `training_receipt` | DMTS | 2
`n_crash/benchmark_replay.py` | 375 | 23 | `vector` | DMTS | 6
`n_crash/betting_activity.py` | 229 | 7 | `Phase` | DTS | 2
`n_crash/betting_features.py` | 184 | 8 | `Snapshot` | DTS | 1
`n_crash/browser.py` | 298 | 20 | `BrowserLauncher` | DTS | 4
`n_crash/browser_pairing.py` | 162 | 20 | `sign` | DTS | 3
`n_crash/calendar_features.py` | 81 | 4 | `local_start` | DMTS | 1
`n_crash/capture_controls.py` | 189 | 18 | `ChromeLink` | DTS | 4
`n_crash/captured_clock_comparison.py` | 160 | 5 | `window` | DMTS | 2
`n_crash/chart_digits.py` | 98 | 6 | `mask_for` | DTS | 1
`n_crash/chart_ocr.py` | 50 | 5 | `ChartReader` | DTS | 1
`n_crash/chart_patterns.py` | 43 | 1 | `log_chart_shapes` | DMTS | 0
`n_crash/chart_rounds.py` | 85 | 6 | `multiplier_from_text` | DMTS | 4
`n_crash/companion.py` | 58 | 2 | `snapshot` | T | 1
`n_crash/comparison_diagnostics.py` | 236 | 7 | `residual_histograms` | DTS | 1
`n_crash/context_model.py` | 421 | 14 | `Outcomes` | DMTS | 1
`n_crash/database_intelligence.py` | 48 | 1 | `inventory` | DMTS | 3
`n_crash/database_intelligence_ui.py` | 240 | 11 | `display_time` | DTS | 0
`n_crash/dataset_qualification.py` | 114 | 2 | `qualify` | DMTS | 1
`n_crash/datasets.py` | 495 | 19 | `QualityRules` | DMTS | 54
`n_crash/dependence_references.py` | 137 | 8 | `linear_reference` | DMTS | 2
`n_crash/desktop_workers.py` | 107 | 17 | `DesktopJobs` | DTS | 2
`n_crash/diagnostics.py` | 261 | 22 | `Failure` | DMTS | 7
`n_crash/discovery_archive.py` | 244 | 6 | `scalar_value` | DMTS | 3
`n_crash/drift_monitor.py` | 43 | 1 | `drift_alerts` | DMTS | 1
`n_crash/embedded_browser.py` | 610 | 41 | `external_executable` | DTS | 1
`n_crash/embedded_engine.py` | 111 | 11 | `web_url` | DTS | 1
`n_crash/experiment_worker.py` | 22 | 1 | `run_worker` | DTS | 2
`n_crash/experiments.py` | 706 | 22 | `Configuration` | DMTS | 39
`n_crash/export_io.py` | 31 | 2 | `ExportWriteError` | DMTS | 1
`n_crash/exporting.py` | 154 | 8 | `public_origin` | DTS | 6
`n_crash/extreme_references.py` | 327 | 17 | `numeric` | DMTS | 1
`n_crash/extreme_values.py` | 216 | 9 | `sample_l_moments` | DMTS | 1
`n_crash/fairness.py` | 86 | 5 | `verify_reveal` | DTS | 3
`n_crash/feature_provenance.py` | 200 | 8 | `timestamp` | DMTS | 0
`n_crash/feature_reference.py` | 46 | 2 | `reference_fingerprint` | DMTS | 0
`n_crash/feature_store.py` | 175 | 8 | `configuration` | DMTS | 5
`n_crash/feed_features.py` | 145 | 8 | `RoundActivity` | DMTS | 0
`n_crash/feed_model.py` | 158 | 5 | `verified_feed_inputs` | DMTS | 1
`n_crash/feed_rounds.py` | 173 | 9 | `round_id` | DMTS | 20
`n_crash/fitted_replay.py` | 329 | 15 | `present_number` | DMTS | 5
`n_crash/forecast_records.py` | 134 | 5 | `classify_candidate` | DMTS | 5
`n_crash/formula_builder.py` | 438 | 24 | `Parameter` | DMTS | 7
`n_crash/formula_catalog.py` | 62 | 2 | `replay_quick_formulas` | DMTS | 3
`n_crash/formula_comparison_ui.py` | 446 | 23 | `score_text` | DTS | 3
`n_crash/formula_contracts.py` | 506 | 14 | `parameter` | DMTS | 0
`n_crash/formula_expression.py` | 227 | 12 | `complexity` | DMTS | 6
`n_crash/formula_forecast.py` | 479 | 24 | `calculate` | DMTS | 4
`n_crash/formula_forecast_ui.py` | 671 | 34 | `multiplier` | DTS | 2
`n_crash/formula_lab.py` | 809 | 32 | `Configuration` | DMTS | 18
`n_crash/formula_library.py` | 618 | 32 | `write_library_features` | DMTS | 20
`n_crash/formula_performance.py` | 162 | 12 | `valid_point` | DMTS | 2
`n_crash/formula_performance_ui.py` | 438 | 16 | `comparison_caption` | DTS | 2
`n_crash/formula_provenance.py` | 107 | 3 | `library_row` | DMTS | 1
`n_crash/formula_reference.py` | 94 | 3 | `preview_reference_rows` | DMTS | 1
`n_crash/formula_registry.py` | 665 | 16 | `FormulaDefinition` | DMTS | 13
`n_crash/formula_search.py` | 321 | 6 | `ranked_expressions` | DMTS | 1
`n_crash/formula_shortlist_ui.py` | 167 | 8 | `round_label` | DTS | 1
`n_crash/formula_ui.py` | 384 | 23 | `FormulaLab` | DTS | 0
`n_crash/gaussian_mixture_distribution.py` | 104 | 3 | `fit` | DMTS | 1
`n_crash/gaussian_mixture_references.py` | 178 | 5 | `step` | DMTS | 1
`n_crash/gui.py` | 2004 | 109 | `describe_streak` | DTS | 7
`n_crash/hierarchical_bayes_references.py` | 166 | 6 | `exact_case` | DMTS | 1
`n_crash/hierarchical_bayes_sampling.py` | 117 | 4 | `instruments` | DMTS | 0
`n_crash/high_threshold.py` | 183 | 7 | `is_high` | DMTS | 2
`n_crash/historical_coverage.py` | 157 | 3 | `moving_block_coverage` | DMTS | 2
`n_crash/historical_coverage_references.py` | 166 | 6 | `order_statistic_interval` | DMTS | 2
`n_crash/historical_diagnostics.py` | 151 | 9 | `sample` | DTS | 3
`n_crash/historical_regimes.py` | 302 | 16 | `boundaries` | DMTS | 2
`n_crash/historical_temporal.py` | 269 | 15 | `Observation` | DMTS | 2
`n_crash/information_metrics.py` | 67 | 3 | `directed_kl` | DMTS | 1
`n_crash/ingress.py` | 121 | 8 | `normalize_timestamp` | DMTS | 1
`n_crash/istanbul.py` | 34 | 4 | `istanbul` | DMTS | 8
`n_crash/leakage.py` | 105 | 5 | `canonical` | DMTS | 22
`n_crash/linear_fit_references.py` | 127 | 5 | `huber_objective` | DMTS | 1
`n_crash/live_formula_models.py` | 359 | 14 | `ModelBank` | DMTS | 2
`n_crash/live_times.py` | 274 | 11 | `keys` | DMTS | 3
`n_crash/mobile_api.py` | 426 | 39 | `PairRequest` | MTS | 2
`n_crash/mobile_auth.py` | 84 | 9 | `digest` | MTS | 3
`n_crash/mobile_data.py` | 485 | 21 | `fields` | MTS | 3
`n_crash/mobile_reports.py` | 158 | 6 | `encoded` | DMTS | 2
`n_crash/mobile_runtime.py` | 343 | 17 | `read_json` | MTS | 2
`n_crash/mobile_settings.py` | 220 | 16 | `MobileSettings` | DTS | 1
`n_crash/mobile_tls.py` | 51 | 2 | `private_ipv4` | MTS | 2
`n_crash/model_provenance.py` | 136 | 8 | `legacy_fit_id` | DMTS | 49
`n_crash/numerical_references.py` | 297 | 14 | `check` | DMTS | 1
`n_crash/observation_likelihood.py` | 257 | 15 | `fixture` | DMTS | 2
`n_crash/observation_likelihood_references.py` | 276 | 12 | `reference` | DMTS | 1
`n_crash/optimizer_evidence.py` | 395 | 18 | `receipt` | DMTS | 10
`n_crash/parametric_copula.py` | 151 | 9 | `instruments` | DMTS | 0
`n_crash/parametric_copula_references.py` | 148 | 8 | `student_survival` | DMTS | 1
`n_crash/phase2.py` | 306 | 8 | `hash_json` | DTS | 5
`n_crash/phase2_models.py` | 299 | 9 | `Phase2SearchCancelled` | DTS | 4
`n_crash/phase2_optimizer.py` | 194 | 4 | `logistic_fit` | DTS | 1
`n_crash/phase2_statistics.py` | 146 | 8 | `conditional_information` | DMTS | 2
`n_crash/phase2_synthetic.py` | 58 | 1 | `synthetic_report` | DTS | 0
`n_crash/phase2_ui.py` | 281 | 21 | `Phase2View` | DTS | 0
`n_crash/point_tolerance.py` | 253 | 14 | `replay_points` | DMTS | 6
`n_crash/positive_distribution_references.py` | 200 | 12 | `digamma_reference` | DMTS | 1
`n_crash/positive_distributions.py` | 85 | 7 | `profile_equations` | DMTS | 1
`n_crash/power_study.py` | 179 | 12 | `_serial` | DMTS | 2
`n_crash/provider_resources.py` | 78 | 10 | `host_available_mib` | DMTS | 1
`n_crash/pysr_source.py` | 287 | 14 | `local_path` | DMTS | 1
`n_crash/pysr_worker.py` | 101 | 3 | `fit` | DMTS | 0
`n_crash/quality_timeline.py` | 70 | 4 | `day_for` | DMTS | 1
`n_crash/recurrence_references.py` | 132 | 5 | `recurrence_reference` | DMTS | 1
`n_crash/recurrence_study.py` | 126 | 7 | `instruments` | DMTS | 1
`n_crash/regime_quality.py` | 61 | 2 | `collection_evidence` | DMTS | 1
`n_crash/regime_references.py` | 264 | 12 | `near` | DMTS | 1
`n_crash/registry_adaptive_bayes.py` | 99 | 4 | `archive_holdout` | DMTS | 1
`n_crash/registry_benchmark.py` | 190 | 10 | `required_groups` | DMTS | 1
`n_crash/registry_booster_reference.py` | 94 | 5 | `catboost_reference` | DMTS | 0
`n_crash/registry_calendar.py` | 282 | 11 | `model_groups` | DMTS | 4
`n_crash/registry_conditionals.py` | 102 | 6 | `incompatibility` | DMTS | 1
`n_crash/registry_context.py` | 114 | 7 | `required_groups` | DMTS | 1
`n_crash/registry_eval.py` | 779 | 24 | `Configuration` | DMTS | 20
`n_crash/registry_features.py` | 407 | 12 | `Contract` | DMTS | 1
`n_crash/registry_history.py` | 123 | 8 | `jobs` | DTS | 17
`n_crash/registry_lab_fixed.py` | 155 | 8 | `required_groups` | DMTS | 1
`n_crash/registry_level.py` | 118 | 8 | `incompatibility` | DMTS | 1
`n_crash/registry_models.py` | 190 | 5 | `Method` | DMTS | 1
`n_crash/registry_point_sequences.py` | 233 | 14 | `incompatibility` | DMTS | 2
`n_crash/registry_preview.py` | 62 | 6 | `required_groups` | DMTS | 1
`n_crash/registry_rolling.py` | 231 | 11 | `incompatibility` | DMTS | 6
`n_crash/registry_sequences.py` | 305 | 17 | `incompatibility` | DMTS | 1
`n_crash/registry_time_validation.py` | 152 | 8 | `required_groups` | DMTS | 1
`n_crash/registry_window.py` | 68 | 4 | `settings` | DMTS | 1
`n_crash/reliability.py` | 225 | 13 | `database_health` | DMTS | 4
`n_crash/replay.py` | 120 | 11 | `ReplayEvent` | DTS | 1
`n_crash/research.py` | 204 | 10 | `dependency_versions` | DMTS | 28
`n_crash/research_control.py` | 7 | 2 | `ResearchCancelled` | DMTS | 14
`n_crash/research_coordinator.py` | 236 | 12 | `_write` | DTS | 2
`n_crash/research_data.py` | 240 | 12 | `Round` | DMTS | 62
`n_crash/research_diagnostics.py` | 109 | 3 | `event_timing` | DMTS | 2
`n_crash/research_fixtures.py` | 102 | 2 | `Fixture` | DMTS | 0
`n_crash/research_mcp.py` | 176 | 8 | `catalog` | DMTS | 1
`n_crash/research_models.py` | 486 | 14 | `probability_logit` | DMTS | 16
`n_crash/research_plans.py` | 398 | 26 | `available` | DMTS | 2
`n_crash/research_providers.py` | 715 | 35 | `ProviderError` | DMTS | 9
`n_crash/research_redaction.py` | 14 | 1 | `redact` | DMTS | 0
`n_crash/research_review.py` | 144 | 11 | `read_json` | DMTS | 1
`n_crash/research_statistics.py` | 191 | 8 | `randomness_limitations` | DMTS | 4
`n_crash/research_tools.py` | 284 | 8 | `resolve` | DMTS | 4
`n_crash/research_ui.py` | 343 | 17 | `ResearchPanel` | DTS | 1
`n_crash/robust_covariance.py` | 108 | 5 | `covariance_reference` | DTS | 1
`n_crash/round_comparison.py` | 444 | 29 | `clock_us` | DMTS | 3
`n_crash/round_comparison_export.py` | 97 | 6 | `numeric_seconds` | DMTS | 1
`n_crash/round_context.py` | 149 | 6 | `announcement_features` | DMTS | 5
`n_crash/round_explorer.py` | 182 | 4 | `parse_local` | DMTS | 2
`n_crash/round_id_history.py` | 148 | 4 | `identifiers` | DMTS | 1
`n_crash/round_id_research.py` | 583 | 27 | `Timing` | DMTS | 1
`n_crash/scientific_verification.py` | 63 | 4 | `_passes` | DTS | 1
`n_crash/sequence_models.py` | 314 | 23 | `enable_optional_runtime` | DMTS | 9
`n_crash/sequence_references.py` | 187 | 7 | `levinson_durbin` | DMTS | 2
`n_crash/sequence_replay.py` | 114 | 9 | `SequenceInputs` | DMTS | 0
`n_crash/stationarity_references.py` | 145 | 6 | `mackinnon_probability` | DTS | 1
`n_crash/statistical_estimators.py` | 6 | 1 | `shrunk_rate` | DMTS | 0
`n_crash/statistical_references.py` | 568 | 22 | `probability` | DMTS | 4
`n_crash/storage.py` | 486 | 15 | `project_root` | DMTS | 83
`n_crash/student_distribution.py` | 95 | 2 | `fit` | DMTS | 1
`n_crash/student_distribution_references.py` | 161 | 5 | `distribution_probability` | DMTS | 1
`n_crash/studio/__init__.py` | 1 | 0 | - | T | 2
`n_crash/studio/archive.py` | 36 | 2 | `load_archive` | DMTS | 2
`n_crash/studio/charts.py` | 194 | 14 | `TraceChart` | DTS | 0
`n_crash/studio/comparison.py` | 404 | 18 | `FormulaComparison` | DTS | 2
`n_crash/studio/components.py` | 79 | 13 | `heading` | DTS | 0
`n_crash/studio/dashboard.py` | 135 | 2 | `build_dashboard` | DTS | 0
`n_crash/studio/leaderboard.py` | 176 | 8 | `Leaderboard` | DTS | 2
`n_crash/studio/registry.py` | 93 | 5 | `Registry` | DTS | 0
`n_crash/studio/registry_rankings.py` | 120 | 10 | `RegistryRankings` | DTS | 0
`n_crash/studio/registry_study.py` | 610 | 41 | `RegistryStudy` | DTS | 0
`n_crash/studio/registry_window.py` | 95 | 8 | `WindowPicker` | DTS | 0
`n_crash/studio/shell.py` | 293 | 11 | `icon` | DTS | 1
`n_crash/studio/temporal.py` | 193 | 9 | `CalendarView` | DTS | 0
`n_crash/studio/theme.py` | 64 | 0 | - | DTS | 1
`n_crash/studio/v4_acceptance.py` | 1888 | 31 | `entire_diagnostic_visible` | DTS | 0
`n_crash/studio/v4_ai_research.py` | 827 | 82 | `ResearchCenter` | DTS | 0
`n_crash/studio/v4_betting.py` | 159 | 7 | `BettingActivity` | DTS | 0
`n_crash/studio/v4_coordinator.py` | 374 | 32 | `version_key` | DTS | 0
`n_crash/studio/v4_data.py` | 734 | 58 | `FormulaBuilder` | DTS | 0
`n_crash/studio/v4_desktop.py` | 479 | 31 | `ResearchDesktop` | DTS | 2
`n_crash/studio/v4_discovery.py` | 486 | 36 | `formatted` | DTS | 0
`n_crash/studio/v4_discovery_acceptance.py` | 309 | 10 | `run` | DTS | 0
`n_crash/studio/v4_experiments.py` | 864 | 60 | `job_choices` | DTS | 0
`n_crash/studio/v4_final_acceptance.py` | 363 | 7 | `run` | DTS | 0
`n_crash/studio/v4_quality.py` | 116 | 7 | `caption` | DTS | 0
`n_crash/studio/v4_regime_acceptance.py` | 477 | 12 | `seed` | DTS | 4
`n_crash/studio/v4_research_intelligence.py` | 548 | 36 | `display_number` | DTS | 0
`n_crash/studio/v4_research_plans.py` | 206 | 15 | `Plans` | DTS | 0
`n_crash/studio/v4_round_comparison.py` | 775 | 43 | `date_picker` | DTS | 2
`n_crash/studio/v4_round_explorer.py` | 325 | 23 | `editor` | DTS | 1
`n_crash/studio/v4_round_id_history.py` | 204 | 13 | `clock` | DTS | 0
`n_crash/studio/v4_round_id_research.py` | 188 | 12 | `RoundIDResearch` | DTS | 0
`n_crash/studio/v4_services.py` | 449 | 43 | `CodexWorkspace` | DTS | 0
`n_crash/studio/v4_source_review.py` | 181 | 18 | `SourceReview` | DTS | 0
`n_crash/studio/v4_stress.py` | 579 | 14 | `research_workload` | DS | 0
`n_crash/studio/v4_temporal.py` | 695 | 50 | `Rows` | DTS | 0
`n_crash/studio/v4_time_research.py` | 990 | 68 | `results_table` | DTS | 1
`n_crash/studio/v4_tls_acceptance.py` | 82 | 4 | `loaded_library` | D | 0
`n_crash/studio/v4_widgets.py` | 336 | 25 | `textbox` | DTS | 1
`n_crash/symbolic_reference.py` | 74 | 3 | `review` | DMTS | 1
`n_crash/tab_capture.py` | 706 | 32 | `game_url` | DTS | 12
`n_crash/tail_uncertainty.py` | 127 | 8 | `settings` | DMTS | 1
`n_crash/tail_uncertainty_references.py` | 80 | 4 | `scalar_draws` | DMTS | 1
`n_crash/temporal_ablation.py` | 129 | 4 | `prepare` | DMTS | 1
`n_crash/temporal_diagnostics.py` | 207 | 9 | `period_metrics` | DMTS | 2
`n_crash/temporal_research.py` | 511 | 25 | `Study` | DMTS | 3
`n_crash/temporal_research_references.py` | 159 | 3 | `references` | DMTS | 1
`n_crash/temporal_stability.py` | 69 | 2 | `rerun` | DTS | 1
`n_crash/time_research.py` | 483 | 23 | `local_time` | DMTS | 2
`n_crash/time_research_formulas.py` | 136 | 4 | `archives` | DTS | 1
`n_crash/time_validation.py` | 235 | 4 | `replay_trace` | DMTS | 2
`n_crash/ui_theme.py` | 180 | 8 | `ensure_theme_fonts` | DTS | 1
`n_crash/v4_diagnostics.py` | 483 | 17 | `cusum` | DMTS | 6
`n_crash/v4_health.py` | 255 | 19 | `Resources` | DMTS | 5
`n_crash/v4_math.py` | 315 | 10 | `Method` | DMTS | 12
`n_crash/v4_pdf.py` | 113 | 6 | `display_value` | DMTS | 0
`n_crash/v4_reports.py` | 99 | 4 | `_fields` | DMTS | 12
`n_crash/v4_simulation.py` | 87 | 5 | `_alternative_probability` | DMTS | 1
`n_crash/v4_store.py` | 107 | 3 | `research_path` | DMTS | 5
`n_crash/v4_verification.py` | 530 | 9 | `verification_summary` | DMTS | 47
`n_crash/v4_visuals.py` | 277 | 12 | `saved_series` | DMTS | 4
`n_crash/windows_job.py` | 155 | 13 | `BasicLimit` | DMTS | 1

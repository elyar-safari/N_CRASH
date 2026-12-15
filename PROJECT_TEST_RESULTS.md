# N_CRASH V4 test and release evidence

16 December 2026 · Windows · [6272dce98fac2e9630732fcb0fdbed2f0647f13e](https://github.com/elyar-safari/N_CRASH/tree/6272dce98fac2e9630732fcb0fdbed2f0647f13e)

## Result

**The full ordinary run failed.** Its 931 cases included 892 passes, 37 skips and 2 failures. Across targeted follow-ups all 37 skips and the Git-dependent failure passed. PDF export still failed. This is evidence across different runs and environments, not one passing suite. The separate mobile retry passed 41 of 42 with one active-service guard. No test was edited, suppressed after failure, or converted to a skip.

Run | Evidence class and scope | Passed | Failed | Skipped | Wall time
---|---|---:|---:|---:|---
ordinary | Root pytest, synthetic and local integration, offscreen Qt, SQLite, models, replay, safety and packaging checks | 892 | 2 | 37 | 618.10 s
browsers | Real Chrome, Edge, embedded Qt and loopback with synthetic content plus related unit cases | 21 | 0 | 0 | 109.97 s
recorded | Five modules, read-only recordings plus synthetic cases | 52 | 0 | 0 | 79.41 s
retry | Git clone and existing optional runtime, two failures and six model modules | 40 | 2 | 0 | 59.97 s
cli | Replay CLI with optional runtime inherited by subprocess | 1 | 0 | 0 | 16.65 s
mobile | Initial automated browser, API and Windows checks without recordings | 33 | 1 | 8 | 103.38 s
mobile2 | Real browser engines, synthetic and recorded data, Windows parity | 41 | 0 | 1 | 193.36 s
Node | Synthetic relay acknowledgement, retries, stale request, two history-diff and two scoped telemetry cases | 7 | 0 | 0 | 0.17 s

These rows overlap. Matching the JUnit class and case name across the seven Python runs yielded 973 distinct cases. Taking only the last observation of each case gives 971 passes, one PDF failure and one guarded Windows skip. Keep the initial failed run visible when assessing release readiness. No physical iPhone or live-provider test was run. A test with a real browser rendering a synthetic page remains synthetic as to the provider. Real recorded data establishes past observations only.

### Failure investigation

- `test_v4_1_advanced_math_completion.py::test_approved_source_review_projection_is_bound_without_source_content` reached `research_review.py:71`. Git revision resolution exited 128 because an exported archive lacks .git. The same test passed from a clean clone at the same commit. Document this Git dependency.
- `test_v4_experiments.py::test_archived_visuals_and_pdf_export` reached `v4_reports.py:95 → v4_pdf.py:34–42` and raised the ReportLab installation error. It failed twice. The dependency is declared but absent locally. The renderer's correctness with the dependency installed remains open.
- `test_v4_sequence_replay.py::test_sequence_benchmark_replay_cli_uses_archived_capture` initially skipped for Torch, then produced child exit 2 on the retry with a parent-only library path. It passed after supplying the same paths through PYTHONPATH to both processes. This isolates an environment sensitivity. CPU and CUDA benchmark and replay cases ran.
- `mobile/tests/test_mobile_windows.py::test_daily_scores_agrees_with_windows_completed_rounds` failed importing Matplotlib through desktop code. It passed with existing Studio libraries available. The separate Windows pair/revoke test intentionally declined to interfere with an active companion in both runs.
- Ordinary pytest emitted 20 warnings, retry 11 and CLI 1. They include reduced IsolationForest sample size, imputation with entirely missing columns and likelihood non-convergence. Inspect solver status and feature support before accepting a fitted result. A successful assertion does not settle numerical validity.

## Reproduction notes

Use a disposable Windows checkout of the commit above and a fresh data directory. For the initial ordinary run a Git archive was extracted to an empty directory. The package and Git-sensitive retry used a separate local clone without hardlinks. No installed modules were altered. Logs, JUnit XML, browser profiles and generated distribution files stayed outside the repository.

Python 3.11.0, pytest 9.2.0 in the Studio environment, PySide6 6.11.3, Matplotlib 3.11.2, PyInstaller 6.22.3, Playwright 1.65.1, Chrome 159.0.8154.58, Edge 159.0.4402.55, Node 24.24.0 and optional Torch 2.8.0+cu126 with CUDA available. Mobile used the existing system Python plus the local research runtime. The second mobile run added Studio site-packages at the end of sys.path. The two private variables were absent by default. Use matching private inputs only for the recorded runs. Do not put paths or recordings in version control.

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:PYTEST_ADDOPTS = '-p no:cacheprovider'
$env:QT_QPA_PLATFORM = 'offscreen'
$env:PIP_NO_INDEX = '1'
$env:N_CRASH_DATA_DIR = Join-Path $PWD 'data'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m pytest -q -ra --tb=short
node --test tests/test_chrome_relay.mjs tests/test_history_diff.mjs tests/test_tab_telemetry.mjs
$env:N_CRASH_CHROME_TEST = '1'
$env:N_CRASH_BROWSER_TEST = '1'
python -m pytest -vv --tb=short tests/test_chrome.py tests/test_chrome_extension.py tests/test_embedded_browser.py tests/test_tab_capture.py
Remove-Item Env:N_CRASH_CHROME_TEST, Env:N_CRASH_BROWSER_TEST
```

Run groups separately. `pyproject.toml` sets testpaths to tests and disables the asyncio plugin. Mobile, Node and standalone engineering scripts are outside ordinary pytest discovery. The commands below show the equivalent selections. Add `--junitxml` with a separate local file per run to reconstruct the appendices. The retry first used sys.path.append for the optional runtime, then an inherited PYTHONPATH for the isolated CLI case.

```powershell
# Run in a clone with a resolvable HEAD and the optional runtime available.
python -m pytest -q -ra --tb=short tests/test_v4_1_advanced_math_completion.py::test_approved_source_review_projection_is_bound_without_source_content tests/test_v4_experiments.py::test_archived_visuals_and_pdf_export tests/test_fit_reconstruction.py tests/test_registry_sequence_contracts.py tests/test_sequence_models.py tests/test_v4_optimizer_evidence.py tests/test_v4_requirement_closure.py tests/test_v4_sequence_replay.py
python -m pytest -q tests/test_v4_sequence_replay.py::test_sequence_benchmark_replay_cli_uses_archived_capture
# From mobile with existing dependencies. No npm install was run.
Push-Location mobile
node node_modules/typescript/bin/tsc --noEmit
node node_modules/vite/bin/vite.js build
node build-worker.mjs
Pop-Location
python -m pytest -q -ra --tb=short mobile/tests
# For the next two runs only, supply N_CRASH_TIME_TEST_DATABASE and
# N_CRASH_TEST_EXPECTATIONS locally to the recorded-data test readers.
python -m pytest -q --tb=no tests/test_round_comparison.py tests/test_round_id_history.py tests/test_round_explorer.py tests/test_captured_clock_comparison.py tests/test_time_research.py
python -m pytest -q --tb=no mobile/tests
```

The mobile build reused existing node_modules in the isolated copy. npm was unavailable. TypeScript no-emit, Vite 7.3.8 production build (34 modules) and worker generation each exited zero. No clean dependency installation or physical installation was attempted. The browser suites used temporary or test contexts, local servers, synthetic WebSockets and intercepted game content. They exercised nested frames, already-open sockets, scope, desktop commands, background recovery, relay restart, browser restart, history and embedded navigation. Mobile browser coverage included Chromium and WebKit, offline recovery, AI report withdrawal, custom daily filters, date transitions, recorded exact IDs, comparisons and Explorer at widths 320 and 430. The viewport sizes are CSS pixels.

## Storage and source checks

The private capture and companion research file were opened using SQLite file URIs with `mode=ro` and `PRAGMA query_only=ON`. No migration, checkpoint, repair, vacuum, restore or database mutation was requested. Counts were taken in separate reads while the underlying application could continue collecting. Database sizes exclude WAL. No account values, raw messages, IDs or private expectations are included.

Check | Capture | Research sidecar
---|---:|---:
File bytes | 4,612,272,128 | 8,433,664
user_version | 13 | 4
Journal and page size | WAL, 4096 | WAL, 4096
Tables / indexes including automatic / triggers | 24 / 29 / 3 | 9 / 10 / 23
Free pages | 0 | 0
quick_check findings | 0 in 8.328 s | 0 in 0.016 s
foreign_key_check rows | 0 in 4.953 s | 0 in under 0.001 s

A simple half-open start range ordered by start with limit 50 used `rounds_by_started`. This does not benchmark event-correlated Explorer SQL. A crash-evidence grouping found 79,435 rows and 79,388 distinct provider IDs with 47 repeated groups. Zero groups had divergent non-null starts or stops in that screen. That test cannot prove result equivalence. The [gap audit](COMPLETE_PROJECT_GAP_AUDIT.md) includes timing and linkage counts. For reproducibility, group the crash evidence by ID and count distinct non-null start and crash fields. For current timing, select JSON-valid `research_runs` of version `round-formula-forecast-1`, extract only round_id, method fields and created, left join the earliest crash-evidence start per ID and compare parsed ISO instants. Treat unresolved IDs separately. The application uses stricter evidence rules than this diagnostic.

All 700 tracked baseline files were read. Python AST and in-memory compilation covered 525 .py files, including 234 package modules, plus compilation of all four spec files. JSON, web manifest, CSV and PNG signatures were checked. All eight PowerShell scripts parsed without parser errors. The 13 JS/MJS files passed Node module syntax checks through standard input. These checks do not execute setup or release scripts.

## Windows packaging

`N_CRASH_STUDIO_V3.spec` is shared. It defaults to V3. Setting V4 selects `N_CRASH_RESEARCH_STUDIO_V4`, adds distribution metadata and guides, and builds an identity. Hidden imports cover Qt WebEngine and optional estimators. Playwright and WinRT resources are collected. Torch is an external optional runtime. Existing installed-package consistency passed pip check, which cannot detect every missing top-level lock requirement.

Package | Local | Lock
---|---|---
charset-normalizer | absent | 3.5.3
reportlab | absent | 5.1.2
PySide6, PySide6_Addons, PySide6_Essentials, shiboken6 | 6.11.3 | 6.12.1
PySide6_Pdf and PySide6_WebEngine distributions | absent | 6.12.1.140

An older Qt distribution can expose modules even when newer distribution metadata is absent. The build stopped at `copy_metadata` for charset-normalizer, before later dependencies could be tested. Use fresh work and distribution paths outside any installed folder. The following reproduces the command selection in a disposable Git clone.

```powershell
$env:N_CRASH_BUILD_EDITION = 'V4'
$buildRoot = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
python -m PyInstaller --workpath (Join-Path $buildRoot 'work') --distpath (Join-Path $buildRoot 'dist') N_CRASH_STUDIO_V3.spec
```

**Exit 1. No new package was accepted.** The most recently modified executable inspected in the supplied distribution was `crash_V4_Explorer_Filters.exe` dated 15 December 2026 22:50:40 local, 50,678,431 bytes. Its SHA-256 was `4e47b24065ac1b481451e54500513efbfe9d4be1a132bc7a849df17f97676715`. PyInstaller archive inspection without launching it found none of these expected markers in the corresponding embedded modules.

Module | Missing marker
---|---
n_crash.studio.v4_round_comparison | ScoreTable
n_crash.studio.shell | Round Comparison
n_crash.round_comparison | score_order
n_crash.studio.v4_round_explorer | repeated_ids_on_page

A separate invocation of scripts/audit_windows_package.py against that executable and a temporary JSON output exited zero. This means the comparison completed. Its strict code-object check found 9 matches, 226 differences and 0 absent modules among 235. It retains line tables. A sensitivity check recursively removed filename, first line and line tables from both code objects at optimization level zero, increasing matches to 202. The other 33 differences cannot all be attributed to functional edits from this comparison alone. For the four markers above, recursive inspection of names and string constants confirmed each present in compiled source and absent in the corresponding packaged code.

The shared build identity had no revision and ten of 235 recorded module fingerprints differed from the audited tree. Raw hash differences can include serialization or publication changes. The ten source-digest differences were model_provenance.py, round_comparison.py, round_explorer.py, round_id_history.py and the studio files shell.py, v4_desktop.py, v4_round_comparison.py, v4_round_explorer.py, v4_round_id_history.py and v4_time_research.py. The embedded markers give stronger evidence that this installed candidate lacks the latest desktop changes. No executable was replaced or promoted. Boot, packaged browser resources, portable data binding and packaged PDF export on the current source remain unverified.

## Complete skip ledger

Every skip instance is listed, including repeats. Outcomes refer to the identical pytest class and case in a later run. Failures are retained above.

Run | Test | Skip reason | Follow-up
---|---|---|---
ordinary | `tests/test_captured_clock_comparison.py::test_requested_windows_and_populated_control_on_real_capture` | Set N_CRASH_TIME_TEST_DATABASE to verify the real captured windows. | Passed in recorded
ordinary | `tests/test_chrome.py::test_nested_capture_and_restart[chrome]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome.py::test_nested_capture_and_restart[msedge]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[False]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[True]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[history]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[already-open]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[background-recovery]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[own-window]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[desktop-controls]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_existing_chrome_tab_sends_scoped_capture[auto-recovery]` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_chrome_extension.py::test_paired_chrome_recovers_after_relay_and_browser_restarts` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_embedded_browser.py::test_browser_navigation_persistence_and_recovery` | Enable Qt Chromium and loopback integration explicitly | Passed in browsers
ordinary | `tests/test_fit_reconstruction.py::test_reconstruct_each_sequence_architecture_and_hmm` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_registry_sequence_contracts.py::test_cpu_neural_models_restore_the_archived_fit_without_refitting` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_round_comparison.py::test_real_captured_rounds_match_sqlite_and_game_events` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_comparison.py::test_score_mode_uses_literal_clock_until_an_actual_reference_is_selected` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_comparison.py::test_selected_round_matches_other_ids_across_previous_dates` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_explorer.py::test_actual_midnight_window_uses_start_and_excludes_exact_end` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_explorer.py::test_single_day_pagination_and_multiday_sort` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_explorer.py::test_original_ids_filters_and_rolling_window_clock` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_id_history.py::test_multiple_original_ids_exact_score_lookup_and_pagination` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_id_history.py::test_duplicate_capture_remains_separate_without_inventing_its_date` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_id_history.py::test_dates_missing_start_and_ordering_against_recorded_ids` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_round_id_history.py::test_protected_id_cannot_be_read_and_no_verified_cross_date_repeat_in_capture` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in recorded
ordinary | `tests/test_sequence_models.py::test_optional_sequence_benchmark_scores_each_model_on_holdout[cpu]` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_sequence_models.py::test_optional_sequence_benchmark_scores_each_model_on_holdout[cuda]` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_tab_capture.py::test_tab_relay_preserves_scope_and_projects_events` | Enable the local Chrome integration explicitly | Passed in browsers
ordinary | `tests/test_time_research.py::test_real_same_hour_against_indexed_database_values_and_paged_timestamps` | Set N_CRASH_TIME_TEST_DATABASE to the existing captured round archive for read-only acceptance. | Passed in recorded
ordinary | `tests/test_time_research.py::test_real_large_immutable_scope_cache_and_archive_baseline` | Set N_CRASH_TIME_TEST_DATABASE to the existing captured round archive for read-only acceptance. | Passed in recorded
ordinary | `tests/test_time_research.py::test_pre_cancelled_read_releases_without_results` | Set N_CRASH_TIME_TEST_DATABASE to the existing captured round archive for read-only acceptance. | Passed in recorded
ordinary | `tests/test_time_research.py::test_real_overlap_is_visible_even_between_nonreference_periods` | Set N_CRASH_TIME_TEST_DATABASE to the existing captured round archive for read-only acceptance. | Passed in recorded
ordinary | `tests/test_v4_optimizer_evidence.py::test_verified_optimizer_and_stopping_evidence_preserves_legacy_archive` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_v4_requirement_closure.py::test_cuda_allocation_refusal_retries_on_cpu_with_actual_device_recorded` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_v4_sequence_replay.py::test_archived_neural_benchmark_replays_exact_holdout[cpu]` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_v4_sequence_replay.py::test_archived_neural_benchmark_replays_exact_holdout[cuda]` | could not import 'torch': No module named 'torch' | Passed in retry
ordinary | `tests/test_v4_sequence_replay.py::test_sequence_benchmark_replay_cli_uses_archived_capture` | could not import 'torch': No module named 'torch' | Passed in cli
mobile | `mobile/tests/test_mobile_browser.py::test_recorded_round_comparison_on_iphone_viewport[320]` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in mobile2
mobile | `mobile/tests/test_mobile_browser.py::test_recorded_round_comparison_on_iphone_viewport[430]` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in mobile2
mobile | `mobile/tests/test_mobile_browser.py::test_original_round_ids_on_iphone_viewport[320]` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in mobile2
mobile | `mobile/tests/test_mobile_browser.py::test_original_round_ids_on_iphone_viewport[430]` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in mobile2
mobile | `mobile/tests/test_mobile_browser.py::test_same_start_time_default_compares_multiple_dates` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in mobile2
mobile | `mobile/tests/test_mobile_browser.py::test_round_explorer_midnight_and_same_time_reference[320]` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in mobile2
mobile | `mobile/tests/test_mobile_browser.py::test_round_explorer_midnight_and_same_time_reference[430]` | Set N_CRASH_TIME_TEST_DATABASE and N_CRASH_TEST_EXPECTATIONS for private recordings. | Passed in mobile2
mobile | `mobile/tests/test_mobile_windows.py::test_windows_settings_pair_and_revoke` | Stop the active Windows companion before the isolated settings test. | Still skipped, service left active
mobile2 | `mobile/tests/test_mobile_windows.py::test_windows_settings_pair_and_revoke` | Stop the active Windows companion before the isolated settings test. | Still skipped, service left active

## Module ledger

Counts are pass / failure / skip from JUnit XML. A dash means the module was not selected. Fixtures include `tests/relay_client.py` and `mobile/tests/conftest.py`.

Module | ordinary | browsers | recorded | retry | cli | mobile | mobile2
---|---|---|---|---|---|---|---
`mobile/tests/test_mobile_api.py` | - | - | - | - | - | 23/0/0 | 23/0/0
`mobile/tests/test_mobile_browser.py` | - | - | - | - | - | 10/0/7 | 17/0/0
`mobile/tests/test_mobile_windows.py` | - | - | - | - | - | 0/1/1 | 1/0/1
`tests/test_adaptive_time.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_automatic_discovery.py` | 24/0/0 | - | - | - | - | - | -
`tests/test_browser.py` | 1/0/0 | - | - | - | - | - | -
`tests/test_browser_pairing.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_capture_controls.py` | 1/0/0 | - | - | - | - | - | -
`tests/test_captured_clock_comparison.py` | 2/0/1 | - | 3/0/0 | - | - | - | -
`tests/test_chart_rounds.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_chrome.py` | 0/0/2 | 2/0/0 | - | - | - | - | -
`tests/test_chrome_extension.py` | 0/0/9 | 9/0/0 | - | - | - | - | -
`tests/test_context_model.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_core.py` | 13/0/0 | - | - | - | - | - | -
`tests/test_corrective.py` | 9/0/0 | - | - | - | - | - | -
`tests/test_embedded_browser.py` | 1/0/1 | 2/0/0 | - | - | - | - | -
`tests/test_final_formula_integration.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_fit_reconstruction.py` | 18/0/1 | - | - | 19/0/0 | - | - | -
`tests/test_formula_catalog.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_formula_forecast.py` | 16/0/0 | - | - | - | - | - | -
`tests/test_formula_lab.py` | 20/0/0 | - | - | - | - | - | -
`tests/test_formula_performance.py` | 9/0/0 | - | - | - | - | - | -
`tests/test_gui.py` | 9/0/0 | - | - | - | - | - | -
`tests/test_high_threshold.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_implementation_audit.py` | 11/0/0 | - | - | - | - | - | -
`tests/test_independent_scientific_audit.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_istanbul_upgrade.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_live_formula_models.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_phase2.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_point_tolerance.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_pysr_source.py` | 14/0/0 | - | - | - | - | - | -
`tests/test_registry_adaptive_bayes.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_registry_calendar.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_registry_calendar_affine.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_registry_calendar_level.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_registry_conditionals.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_registry_damped_trend.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_registry_direct.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_registry_fixed_lab.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_registry_geometric_block.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_registry_medians.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_registry_point_sequences.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_registry_retrospective.py` | 7/0/0 | - | - | - | - | - | -
`tests/test_registry_sequence_contracts.py` | 3/0/1 | - | - | 4/0/0 | - | - | -
`tests/test_registry_tail_means.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_registry_time_validation.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_remaining_audit.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_remaining_registry_math.py` | 12/0/0 | - | - | - | - | - | -
`tests/test_research.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_round_comparison.py` | 23/0/3 | - | 26/0/0 | - | - | - | -
`tests/test_round_explorer.py` | 0/0/3 | - | 3/0/0 | - | - | - | -
`tests/test_round_id_history.py` | 1/0/4 | - | 5/0/0 | - | - | - | -
`tests/test_round_id_research.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_sequence_models.py` | 2/0/2 | - | - | 4/0/0 | - | - | -
`tests/test_stabilization.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_tab_capture.py` | 7/0/1 | 8/0/0 | - | - | - | - | -
`tests/test_temporal_research_upgrade.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_time_research.py` | 11/0/4 | - | 15/0/0 | - | - | - | -
`tests/test_v4_1_advanced_math_completion.py` | 15/1/0 | - | - | 1/0/0 | - | - | -
`tests/test_v4_1_ai_research.py` | 24/0/0 | - | - | - | - | - | -
`tests/test_v4_1_codex_event_stream.py` | 54/0/0 | - | - | - | - | - | -
`tests/test_v4_1_coverage_sensitivity.py` | 11/0/0 | - | - | - | - | - | -
`tests/test_v4_1_gaussian_mixture.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_1_historical_coverage.py` | 8/0/0 | - | - | - | - | - | -
`tests/test_v4_1_locked_verification.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_v4_1_mathematical_reference.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_v4_1_provider_memory.py` | 10/0/0 | - | - | - | - | - | -
`tests/test_v4_1_pysr_final_evidence.py` | 12/0/0 | - | - | - | - | - | -
`tests/test_v4_1_remaining_references.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_1_research_materials.py` | 10/0/0 | - | - | - | - | - | -
`tests/test_v4_1_student_distribution.py` | 7/0/0 | - | - | - | - | - | -
`tests/test_v4_2_historical_regimes.py` | 8/0/0 | - | - | - | - | - | -
`tests/test_v4_3_dataset_qualification.py` | 12/0/0 | - | - | - | - | - | -
`tests/test_v4_3_research_coordinator.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_3_research_plans.py` | 17/0/0 | - | - | - | - | - | -
`tests/test_v4_advanced_reference_batch.py` | 12/0/0 | - | - | - | - | - | -
`tests/test_v4_ai.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_bayesian_band_hierarchy.py` | 7/0/0 | - | - | - | - | - | -
`tests/test_v4_bayesian_predictive.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_v4_benchmark_replay.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_betting_activity.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_v4_calibration_context.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_closeout.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_comparison_diagnostics.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_v4_completion_controls.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_completion_references.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_v4_datasets.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_v4_development_boundary.py` | 1/0/0 | - | - | - | - | - | -
`tests/test_v4_experiments.py` | 7/1/0 | - | - | 0/1/0 | - | - | -
`tests/test_v4_extreme_values.py` | 22/0/0 | - | - | - | - | - | -
`tests/test_v4_feature_provenance.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_v4_final_controls.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_fitted_replay.py` | 42/0/0 | - | - | - | - | - | -
`tests/test_v4_formula_builder.py` | 12/0/0 | - | - | - | - | - | -
`tests/test_v4_formula_optimizer.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_v4_gui.py` | 9/0/0 | - | - | - | - | - | -
`tests/test_v4_health.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_v4_historical_dependence.py` | 8/0/0 | - | - | - | - | - | -
`tests/test_v4_historical_temporal.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_v4_information_metrics.py` | 8/0/0 | - | - | - | - | - | -
`tests/test_v4_ingress.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_v4_linear_fit_references.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_local_research_review.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_logging_boundaries.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_math.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_numerical_references.py` | 10/0/0 | - | - | - | - | - | -
`tests/test_v4_observation_recovery.py` | 3/0/0 | - | - | - | - | - | -
`tests/test_v4_offline_research_tools.py` | 14/0/0 | - | - | - | - | - | -
`tests/test_v4_optimizer_evidence.py` | 1/0/1 | - | - | 2/0/0 | - | - | -
`tests/test_v4_phase2_optimization.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_v4_positive_distributions.py` | 11/0/0 | - | - | - | - | - | -
`tests/test_v4_registry_contracts.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_registry_evaluation.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_v4_requirement_closure.py` | 6/0/1 | - | - | 7/0/0 | - | - | -
`tests/test_v4_robust_covariance.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_sequence_references.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_v4_sequence_replay.py` | 1/0/3 | - | - | 3/1/0 | 1/0/0 | - | -
`tests/test_v4_stabilization.py` | 5/0/0 | - | - | - | - | - | -
`tests/test_v4_stationarity_references.py` | 8/0/0 | - | - | - | - | - | -
`tests/test_v4_statistical_references.py` | 4/0/0 | - | - | - | - | - | -
`tests/test_v4_symbolic_replay.py` | 10/0/0 | - | - | - | - | - | -
`tests/test_v4_tolerance.py` | 1/0/0 | - | - | - | - | - | -
`tests/test_v4_tree_optimization.py` | 2/0/0 | - | - | - | - | - | -
`tests/test_v4_verification.py` | 7/0/0 | - | - | - | - | - | -
`tests/test_v4_windows_memory.py` | 1/0/0 | - | - | - | - | - | -
`tests/test_windows_closeout.py` | 6/0/0 | - | - | - | - | - | -
`tests/test_windows_final.py` | 10/0/0 | - | - | - | - | - | -

## Synthetic desktop route probe

Construct a QApplication and `gui.Window(v4=True)` with an isolated data root and experiment worker startup suppressed. Wait for live and V4 readiness. For each shell route call open_page, pump events for about 190 ms and inspect the target and all named QPushButton descendants. A shared control can appear twice. Connected signals are not callback completion tests.

Workspace | Route | Current and visible | Named buttons | Without detected receiver
---|---|---|---:|---:
Dashboard | Dashboard | True | 6 | 0
Live Monitor | Round Tracker | True | 3 | 0
Live Monitor | Live Monitor | True | 1 | 0
Live Monitor | Built-in Browser | True | 18 | 0
Live Monitor | Protocol Explorer | True | 0 | 0
Round History | Database Intelligence | True | 3 | 0
Round History | Calendar | True | 2 | 0
Round History | Historical Comparison | True | 35 | 0
Round History | Round Explorer | True | 11 | 0
Round History | Round Comparison | True | 13 | 0
Mathematics | Research Lab | True | 37 | 0
Mathematics | Research Coordinator | True | 24 | 0
Mathematics | Formula Comparison | True | 6 | 0
Mathematics | Experiment Manager | True | 18 | 0
Mathematics | Time Research | True | 68 | 0
Mathematics | V4 Data Intelligence | True | 14 | 0
Mathematics | Formula Builder | True | 10 | 0
Mathematics | Leaderboard | True | 2 | 0
Mathematics | Statistics | True | 1 | 0
Mathematics | Prediction Research | True | 6 | 0
Mathematics | Pre-Round Research | True | 0 | 0
Mathematics | Formula Forecast | True | 7 | 0
Mathematics | Round ID Research | True | 7 | 0
Codex AI | AI Assistant | True | 20 | 0
Verification | Scientific Verification | True | 5 | 0
Verification | Provably-Fair Verifier | True | 3 | 0
Settings | Settings and Logs | True | 7 | 0
Settings | System Health | True | 6 | 0

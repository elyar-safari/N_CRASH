# Project documentation consistency and cleanup proposal

Baseline [6272dce](https://github.com/elyar-safari/N_CRASH/tree/6272dce98fac2e9630732fcb0fdbed2f0647f13e) · 16 December 2026

## What can guide a current user

Start with `README.md` for distribution boundaries, `docs/MOBILE_INSTALL.md` and `docs/MOBILE_SECURITY.md` for companion configuration, `ROUND_HISTORY_DESKTOP_AUDIT.md` for comparison semantics and the actual V4 router in `n_crash/studio/shell.py:34–51`. Use the [current run ledger](PROJECT_TEST_RESULTS.md) for verification. Prior test counts and release names are historical. The private GitHub main tree begins at a sanitized import, so it cannot reconstruct the full development lineage or every older receipt.

The baseline comprises 700 tracked files. The [source index](COMPLETE_PROJECT_GAP_AUDIT.md) covers product modules, the [test ledger](PROJECT_TEST_RESULTS.md) covers pytest cases, and the catalog below covers documentation, engineering tools and ancillary files. Of 106 local inline Markdown references, 57 occurrences did not resolve to baseline files. These include intentional exclusions, absent historical evidence and stale guide paths. This count includes repeated references, excludes web URLs and same-page anchors and does not test remote URLs. Keep historical databases, evidence containing private observations, credentials and build products outside Git.

## Conflicts and missing instructions

Source | What a reader could infer | Current evidence and proposed correction
---|---|---
README.md:35,64,127 | Extension release 1.4.0 is current and a reload entails another pairing | chrome_extension/manifest.json says 1.5.0. Saved pairing and restart tests support reuse. Document upgrade, expiry and recovery separately
README.md:12,39,152, docs/PROGRESS.md | Studio V3, Temporal Analysis and a nine-page layout describe the current shell | gui.py:1922 creates V4. The shell shows seven workspaces and 28 routes. Map displayed labels and the advanced section. Distinguish Round History → Same start time from Mathematics → Time validation
README.md:19–46,93–127 | Base or research dependencies suffice for ordinary verification and packaging | The spec copies metadata for several optional research packages, plus five V4 packages. Document a tested lock, Git checkout, external Torch, Playwright browser requirements, Node tests, both browser flags, separate mobile suite and JUnit collection
README.md:110–127, N_CRASH_STUDIO_V3.spec | Changing edition alone proves a different usable shell | Spec defaults to V3 and selects different bundle names. gui.main creates V4 in the inspected source. Smoke-test each supported edition and retire unsupported launch claims
reports/FROZEN_PREDICTION_ROOT_CAUSE.md | Stage-driven forecasts have stopped everywhere | Valid for the disabled legacy selected-tab branch only. gui.py:1142 → live_times.py → formula_forecast.py:415–441 can freeze an active stage. Historical counts belong to that report's snapshot
n_crash/studio/shell.py:47, reports/FORMULA_DATABASE_INTEGRATION.md | Everything under Legacy forecasts is historical or every stored forecast is a valid pre-start result | Active formula snapshots and separately loaded legacy rows coexist. Eligibility requires verified timing and outcome. Publish method, cutoff, status and archive type
reports/FEATURE_VERIFICATION_MATRIX.json, reports/FINAL_COMPLETION_REPORT.md, VALIDATION_REPORT.md | Previous counts certify the latest executable and all integrations | JSON baseline dated 27 November. Current ordinary run had failures, and current package could not be produced. Separate synthetic, recorded, browser, live, installed and device evidence
DEVELOPMENT_ROADMAP.md, REMAINING_TASKS.md | Earlier next-task pointers and completion gates are current | V4_PROGRESS.md and AI_HANDOVER_CONTEXT.md are absent. Link the [new roadmap](PROJECT_COMPLETION_ROADMAP.md), preserving older chronology
PROJECT_AUDIT_EXPORT/DATABASE_SCHEMA.sql, reports/DATABASE_ARCHITECTURE.md | Standalone DDL recreates current stores | SQL has 22 tables, missing current feature_materializations and lazy ingress_normalization. Use storage.py and v4_store.py on isolated test databases. Document pre-upgrade and rollback, never bootstrap from the report
ROUND_HISTORY_DESKTOP_AUDIT.md, ROUND_ID_RESEARCH_REPORT.md | Date comparison, ID equality and ID research are interchangeable | Current tests support different IDs aligned by event clock. Exact ID has a distinct history dialog. Recorded ID associations cannot establish a predictive signal. List clipped tolerance separately from overnight Explorer
docs/verification/v4-1-20261207/FINAL_RELEASE_CONNECTION_GUIDE.md and REMOTE_IPHONE_INSTALLATION_GUIDE.md | Phone acceptance is available to inspect | Both point to missing PHYSICAL_IPHONE_ACCEPTANCE.md. Current Chromium and WebKit checks use automated contexts. Require a private-device receipt before claiming physical acceptance
docs/verification/v4-1-operational-20261207/OPERATIONAL_USER_GUIDE.md | Referenced previews and phone guide resolve from that folder | Preview receipts are absent. The guide is in sibling v4-1-20261207. Correct relative link after confirming version
docs/V4_2_DETECTOR_VALIDATION_PROTOCOL.md, docs/V4_2_STATISTICAL_RELIABILITY_PROTOCOL.md, docs/V4_3_INCOMPLETE_OBSERVATION_PROTOCOL.md | Protocol version equals shipped edition or a positive empirical result | Protocols specify intended controls. Shell branding, package edition and study version are separate. Link a dated, independently verified receipt per claim

## Installation, recovery and test documentation to add

1. State the supported Windows and Python matrix and distinguish source, package and mobile processes. Show the required Git metadata for source reviews, resolved data root, and how to check it before launching another copy. Explain a moved frozen binding in `n_crash/storage.py:18–32`.
2. Add preflight checks for the full lock and Qt distributions, WinRT OCR, WebEngine resources, external sequence runtime, optional research packages and local browser channels. Show the V4 edition variable and separate output paths. A valid installed-package dependency graph alone missed top-level omissions here.
3. Specify which tests are safe on synthetic data, which require strictly read-only matching recordings, which require an idle companion and which need explicit live or paid access. Existing root pytest configuration excludes mobile and Node. The [test report](PROJECT_TEST_RESULTS.md) includes selections and environment differences.
4. Document backup cadence and permissions, free space, WAL-safe snapshot creation, hash verification, offline restore to a new path and cross-store reconciliation. Retain the old installation and validate recovery before selecting any restored copy. Treat AI archives and device revocation separately. A raw copy of just the main file while writers are active is insufficient evidence of a restorable snapshot.
5. Document relay interruption, outage indicators, expiry, explicit re-pair criteria, startup after reboot and private-route checks. Include failure and recovery examples using synthetic content only. Keep mobile offline restrictions visible.
6. Add a versioned evidence index for intentionally private or external artifacts, with responsible role, reproduction command, source revision and a sanitized pass/fail summary. Do not publish private recordings to repair a broken link.

## Exact cleanup candidates

No deletion, renaming, dependency change or archive move was performed. Proposed work should be reversible in a separate documentation or maintenance commit.

Paths | Reason and suggested disposition | Risk
---|---|---
EXTENSION_REQUIREMENTS_MATRIX.csv and docs/verification/v4-final-closeout-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv | Byte-identical. Designate a canonical reader link and preserve both historical locations until receipt consumers are inventoried | Medium, historical hashes
docs/verification/v4-local-engineering-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv, docs/verification/v4-logging-reference-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv, docs/verification/v4-stable-candidate-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv, docs/verification/v4-statistical-completion-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv | Second byte-identical group. Keep per-release provenance and avoid updating copies independently | Medium
N_CRASH.spec, N_CRASH_Chart.spec, N_CRASH_Feed.spec | Alternate main.py bundles. Mark legacy pending script and rollback consumer checks. Current V4 command uses N_CRASH_STUDIO_V3.spec | High, installer compatibility
n_crash/studio/shell.py, n_crash/gui.py, n_crash/studio/v4_desktop.py | Legacy and V4 navigation share route objects. Round Comparison moves one widget between two hosts intentionally | High, preserve shared query and selection state
n_crash/database_intelligence_ui.py and n_crash/studio/v4_data.py | Overlapping inventory and quality screens have different eligibility and provenance responsibilities. Clarify scope before consolidating | High
n_crash/companion.py and n_crash/mobile_runtime.py | Standalone snapshot CLI and separate companion entry point. No direct package importer is expected for some command targets | High, do not remove on import counts
n_crash/studio/v4_stress.py, n_crash/studio/v4_tls_acceptance.py and n_crash/studio/__init__.py | Command dispatch in main.py and package initialization explain apparent isolation | High, preserve
n_crash/research_models.py:160 | Explicit unsupported classifier fit-state exception. Document supported formats and add round-trip fixtures before extending | Medium, provenance integrity
requirements-research.txt, requirements-temporal.txt, requirements-sequence.txt, requirements-audit-extras.txt | Overlap in hmmlearn and SymPy constraints across optional profiles. Establish one compatibility table. Imports and spec metadata prevent inferring redundancy from a single run | Medium
PROJECT_AUDIT_EXPORT/DATABASE_SCHEMA.sql, reports/FEATURE_VERIFICATION_MATRIX.json, docs/PROGRESS.md | Generated or historical snapshots. Mark as dated examples without rewriting scientific evidence | Low for annotations, high for deletion
mobile/dist/, mobile/node_modules/, build/, dist-studio-v4/, data/ | Local generated, installed or private directories. No such outputs were needed in tracked source. Keep ignored. Never treat data as disposable build material | Critical for data, high for rollback packages

No package module was established as abandoned by the static graph. The seven outside the desktop import closure are the standalone snapshot CLI, five mobile backend modules and studio package initializer. No unresolved TODO or FIXME marker was found in the package. The other NotImplementedError matches are handlers in `diagnostics.py` and `formula_builder.py`. Absence of markers says little about completeness. All eight tracked PNG names are referenced. No unused image was established. No dependency was proven removable across packaging, export, research and mobile paths. Dynamic imports and distribution metadata need clean-environment tests before removing anything.

## Tool and dependency boundaries

- `requirements.txt` supplies desktop, plotting, export, OCR, Playwright and pytest. `requirements-research.txt` adds scikit-learn. `requirements-temporal.txt` adds temporal libraries. `requirements-audit-extras.txt` adds columnar export, search and boosting libraries. `requirements-sequence.txt` requires separate Torch provisioning. `requirements-studio-lock.txt` is the package comparison baseline.
- `mobile/requirements.txt` and `mobile/requirements-test.txt` describe the API and its checks. Desktop parity imports can additionally need Matplotlib. `mobile/package.json` and `mobile/package-lock.json` describe the React client, TypeScript and Vite. `mobile/tsconfig.json` and `mobile/build-worker.mjs` cover typing and worker generation. `mobile/make-icons.py` generates mobile assets.
- `Setup_N_CRASH_Mobile.ps1` can install Python and npm packages and configure the service. `Test_N_CRASH_Mobile.ps1` also invokes installation. They were parsed, not run. `Start_N_CRASH_Mobile.ps1` and `Stop_N_CRASH_Mobile.ps1` control operational state and were left untouched.
- `scripts/New-V4EngineeringShortcut.ps1`, `scripts/Publish-V4StatisticalShortcut.ps1`, `scripts/Verify-V4StatisticalCandidate.ps1` and `scripts/promote_v4_1_mcp_candidate.ps1` refer to specific candidate artifacts or evidence. Keep these out of a routine audit run. `scripts/audit_v4_1_julia_recorder.jl` needs a separate Julia and JSON3 environment.
- `.gitignore` excludes local state and secret material. `.gitattributes` and release-specific attributes are part of byte and line-ending reproducibility. Changing them can break old digest comparisons. There is no basis to discard them automatically.

## Document and evidence catalog

The baseline contains 57 Markdown and 41 CSV files. CSV counts exclude the header. Classification describes the role of the artifact, not verification of the claims in it. Each unresolved link below is relative to its referring file.

Path | Role | Data rows or local links | Unresolved references
---|---|---:|---
`CHANGELOG.md` | Historical report | 0 | -
`DEFECT_RESOLUTION_LEDGER.csv` | Historical evidence matrix | 10 | -
`DEVELOPMENT_ROADMAP.md` | Historical report | 4 | `V4_PROGRESS.md`, `docs/verification/v4-closeout-20261202/packaged-feature-read-replay-timing.json`, `docs/verification/v4-closeout-20261202/packaged-tls.json`
`EXTENSION_REQUIREMENTS_MATRIX.csv` | Historical evidence matrix | 23 | -
`FEATURE_GAP_ANALYSIS.md` | Historical report | 2 | -
`KNOWN_LIMITATIONS.md` | Historical report | 0 | -
`LEAKAGE_AUDIT.md` | Historical report | 0 | -
`MODEL_BENCHMARK.md` | Historical report | 1 | `backups/advanced-upgrade-20261125-183622/benchmark-result.json`
`PHASE2_IMPLEMENTATION_REPORT.md` | Historical report | 2 | `docs/PHASE2_BENCHMARK.json`
`README.md` | Entry or workflow guide | 7 | -
`REMAINING_TASKS.md` | Historical report | 7 | `AI_HANDOVER_CONTEXT.md`, `docs/verification/v4-closure-candidate-20261203/stress-1800.json`, `docs/verification/v4-registry-resources-20261202/catalog-validation.json`
`ROUND_HISTORY_DESKTOP_AUDIT.md` | Entry or workflow guide | 3 | -
`ROUND_ID_RESEARCH_REPORT.md` | Historical report | 5 | `reports/time-research/ROUND_ID_RESEARCH_RESULTS.json`, `reports/time-research/34-round-id-research-windows.png`, `reports/time-research/ROUND_EXPLORER_REPORT.md`
`STATISTICAL_FINDINGS.md` | Historical report | 1 | `backups/advanced-upgrade-20261125-183622/benchmark-result.json`
`UPGRADE_REPORT.md` | Historical report | 10 | `dist-advanced-research/N_CRASH_Feed/N_CRASH_Feed.exe`, `backups/advanced-upgrade-20261125-183622`
`V4_BETTING_ACTIVITY_REQUIREMENT_LEDGER.csv` | Historical evidence matrix | 12 | -
`V4_ENGINEERING_QUEUE.csv` | Historical evidence matrix | 93 | -
`V4_REQUIREMENT_CLOSURE_LEDGER.csv` | Historical evidence matrix | 125 | -
`VALIDATION_REPORT.md` | Historical report | 3 | `reports/TEST_RESULTS.md`, `reports/FORMULA_DISCOVERY_REPORT.md`, `backups/advanced-upgrade-20261125-183622/benchmark-result.json`
`docs/COMPANION_CONTRACT.md` | Reference or protocol | 2 | -
`docs/FORMULA_REGISTRY_USER_GUIDE.md` | Reference or protocol | 3 | `verification/v4-inputs-and-recovery-20261202/registry-input-domain-census.json`, `verification/v4-inputs-and-recovery-20261202/registry-policy-census.json`, `verification/v4-inputs-and-recovery-20261202/registry-reconstruction-census.json`
`docs/MOBILE_INSTALL.md` | Reference or protocol | 0 | -
`docs/MOBILE_SECURITY.md` | Reference or protocol | 0 | -
`docs/PHASE2_EXPERIMENT.md` | Reference or protocol | 0 | -
`docs/PROGRESS.md` | Reference or protocol | 0 | -
`docs/STABILIZATION_OPERATIONS.md` | Reference or protocol | 0 | -
`docs/STABILIZATION_RESEARCH_PROTOCOL.md` | Reference or protocol | 0 | -
`docs/V4_2_DETECTOR_VALIDATION_PROTOCOL.md` | Reference or protocol | 0 | -
`docs/V4_2_STATISTICAL_RELIABILITY_PROTOCOL.md` | Reference or protocol | 0 | -
`docs/V4_3_INCOMPLETE_OBSERVATION_PROTOCOL.md` | Reference or protocol | 0 | -
`docs/verification/v4-1-20261207/ADVANCED_MATHEMATICS_REQUIREMENTS.csv` | Historical evidence matrix | 18 | -
`docs/verification/v4-1-20261207/ADVANCED_MATH_PROTOCOL_AND_SCOPE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-1-20261207/AGENT_PERMISSION_MATRIX.csv` | Historical evidence matrix | 9 | -
`docs/verification/v4-1-20261207/DUAL_AGENT_RESEARCH_USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-1-20261207/DUAL_AI_INTEGRATION_REQUIREMENTS.csv` | Historical evidence matrix | 16 | -
`docs/verification/v4-1-20261207/FINAL_RELEASE_CONNECTION_GUIDE.md` | Dated guide or protocol | 3 | `PHYSICAL_IPHONE_ACCEPTANCE.md`
`docs/verification/v4-1-20261207/HISTORICAL_COVERAGE_SENSITIVITY_PROTOCOL.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-1-20261207/INDEPENDENT_MATHEMATICAL_REFERENCE_INVENTORY.csv` | Historical evidence matrix | 35 | -
`docs/verification/v4-1-20261207/LOCAL_SOURCE_REVIEW_WORKFLOW.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-1-20261207/MATHEMATICAL_CAPABILITY_INVENTORY.csv` | Historical evidence matrix | 251 | -
`docs/verification/v4-1-20261207/NUMERICAL_BOUNDARY_INVENTORY.csv` | Historical evidence matrix | 41 | -
`docs/verification/v4-1-20261207/OFFLINE_RESEARCH_TOOL_CONTRACTS.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-1-20261207/REAL_PROVIDER_ACCEPTANCE_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-1-20261207/REMOTE_IPHONE_INSTALLATION_GUIDE.md` | Dated guide or protocol | 1 | `PHYSICAL_IPHONE_ACCEPTANCE.md`
`docs/verification/v4-1-20261207/SYNTHETIC_COVERAGE_CONTROLS_PROTOCOL.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-1-20261207/V4_1_DEPENDENCY_COMPATIBILITY.md` | Dated guide or protocol | 2 | `evidence/locked-dependencies.json`, `evidence/dependency-replay-matrix.json`
`docs/verification/v4-1-operational-20261207/OPERATIONAL_USER_GUIDE.md` | Dated guide or protocol | 4 | `evidence/operational-receipts/codex-outbound-preview.json`, `evidence/operational-receipts/claude-outbound-preview.json`, `REMOTE_IPHONE_INSTALLATION_GUIDE.md`, `PHYSICAL_IPHONE_ACCEPTANCE.md`
`docs/verification/v4-advanced-mathematics-20261206/ADVANCED_REQUIREMENTS.csv` | Historical evidence matrix | 18 | -
`docs/verification/v4-advanced-mathematics-20261206/INDEPENDENT_MATHEMATICAL_REFERENCE_INVENTORY.csv` | Historical evidence matrix | 13 | -
`docs/verification/v4-advanced-mathematics-20261206/MATHEMATICAL_CAPABILITY_INVENTORY.csv` | Historical evidence matrix | 233 | -
`docs/verification/v4-advanced-mathematics-20261206/USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-auto-formula-20261204/AUTO_FORMULA_USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-auto-formula-20261204/DISCOVERY_BACKEND_INVENTORY.csv` | Historical evidence matrix | 3 | -
`docs/verification/v4-betting-activity-20261204/BETTING_ACTIVITY_FEATURE_INVENTORY.csv` | Historical evidence matrix | 16 | -
`docs/verification/v4-betting-activity-20261204/BETTING_ACTIVITY_PROTOCOL_REPORT.md` | Dated guide or protocol | 6 | `protocol-evidence.json`, `../v4-closure-candidate-20261203/fresh-backup-verified.json`, `protocol-evidence.json`
`docs/verification/v4-consolidated-20261205/COMPLETE_FORMULA_CONTRACT_INVENTORY.csv` | Historical evidence matrix | 180 | -
`docs/verification/v4-consolidated-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv` | Historical evidence matrix | 23 | -
`docs/verification/v4-consolidated-20261205/REQUIREMENT_TRACEABILITY_MATRIX.csv` | Historical evidence matrix | 973 | -
`docs/verification/v4-consolidated-20261205/USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-final-closeout-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv` | Historical evidence matrix | 23 | -
`docs/verification/v4-final-closeout-20261205/FORMULA_AVAILABILITY_INVENTORY.csv` | Historical evidence matrix | 180 | -
`docs/verification/v4-final-closeout-20261205/REMAINING_REQUIREMENTS_REVIEW.csv` | Historical evidence matrix | 49 | -
`docs/verification/v4-final-closeout-20261205/REQUIREMENT_TRACEABILITY_MATRIX.csv` | Historical evidence matrix | 973 | -
`docs/verification/v4-final-closeout-20261205/USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-final-integration-20261204/ORIGINAL_REQUIREMENTS_REVIEW.csv` | Historical evidence matrix | 43 | -
`docs/verification/v4-final-integration-20261204/USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-local-engineering-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv` | Historical evidence matrix | 23 | -
`docs/verification/v4-local-engineering-20261205/REMAINING_REQUIREMENTS_CLASSIFICATION.csv` | Historical evidence matrix | 40 | -
`docs/verification/v4-local-engineering-20261205/REQUIREMENT_TRACEABILITY_MATRIX.csv` | Historical evidence matrix | 973 | -
`docs/verification/v4-local-engineering-20261205/USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-logging-reference-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv` | Historical evidence matrix | 23 | -
`docs/verification/v4-logging-reference-20261205/REMAINING_REQUIREMENTS_CLASSIFICATION.csv` | Historical evidence matrix | 38 | -
`docs/verification/v4-logging-reference-20261205/REQUIREMENT_TRACEABILITY_MATRIX.csv` | Historical evidence matrix | 973 | -
`docs/verification/v4-practical-acceptance-20261206/REMAINING_REQUIREMENTS_REVIEW.csv` | Historical evidence matrix | 36 | -
`docs/verification/v4-remaining-20261204/ORIGINAL_REQUIREMENTS_REVIEW.csv` | Historical evidence matrix | 43 | -
`docs/verification/v4-remaining-20261204/USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-stable-candidate-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv` | Historical evidence matrix | 23 | -
`docs/verification/v4-stable-candidate-20261205/REMAINING_REQUIREMENTS_CLASSIFICATION.csv` | Historical evidence matrix | 38 | -
`docs/verification/v4-stable-candidate-20261205/REQUIREMENT_TRACEABILITY_MATRIX.csv` | Historical evidence matrix | 973 | -
`docs/verification/v4-stable-candidate-20261205/USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-statistical-completion-20261205/EXTENSION_REQUIREMENTS_MATRIX.csv` | Historical evidence matrix | 23 | -
`docs/verification/v4-statistical-completion-20261205/REMAINING_REQUIREMENTS_CLASSIFICATION.csv` | Historical evidence matrix | 36 | -
`docs/verification/v4-statistical-completion-20261205/REQUIREMENT_TRACEABILITY_MATRIX.csv` | Historical evidence matrix | 973 | -
`docs/verification/v4-statistical-completion-20261205/STATISTICAL_REFERENCE_INVENTORY.csv` | Historical evidence matrix | 16 | -
`docs/verification/v4-statistical-completion-20261205/UPDATED_USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-temporal-20261204/BETTING_ACTIVITY_USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-temporal-20261204/HISTORICAL_COMPARISON_USER_GUIDE.md` | Dated guide or protocol | 0 | -
`docs/verification/v4-temporal-20261204/RESEARCH_PROTOCOL_STATUS.md` | Dated guide or protocol | 2 | `CALENDAR_STATISTICAL_ANALYSIS.md`
`docs/verification/v4-temporal-20261204/TEMPORAL_FEATURE_INVENTORY.csv` | Historical evidence matrix | 29 | -
`docs/verification/v4-temporal-20261204/USER_GUIDE.md` | Dated guide or protocol | 10 | `interactive-formula-registry.png`, `historical-time-comparison.png`, `historical-round-sequences.png`, `historical-calendar-heatmap.png`, `betting-coverage.png`, `ERROR_TOLERANCE_VERIFICATION.md`
`reports/AVAILABLE_GAME_FIELDS.md` | Historical report | 2 | -
`reports/BENCHMARK_REPRODUCTION.md` | Historical report | 8 | `../build/sequence-verification/benchmark.json`, `../build/independent-audit/hmm.txt`, `../build/independent-audit/hmm.json`, `../build/independent-audit/hmm.npz`, `../build/independent-audit/million_probe.py`, `../build/independent-audit/million.txt`, `../build/independent-audit/million.json`
`reports/DATABASE_ARCHITECTURE.md` | Historical report | 2 | -
`reports/FEATURE_VERIFICATION_MATRIX.csv` | Historical evidence matrix | 201 | -
`reports/FINAL_COMPLETION_REPORT.md` | Historical report | 10 | `EXECUTABLE_VERIFICATION.md`, `LIVE_COLLECTION_DIAGNOSTICS.md`, `LEAKAGE_STRESS_TEST_REPORT.md`, `REMAINING_BLOCKERS.md`, `FINAL_INDEPENDENT_AUDIT.md`, `../build/independent-audit/pytest.txt`, `../build/independent-audit/node.txt`
`reports/FORMULA_DATABASE_INTEGRATION.md` | Historical report | 3 | `FORMULA_VALIDATION_REPORT.md`, `../build/database-intelligence/audit.json`, `INDEPENDENT_VALIDATION_REPORT.md`
`reports/FROZEN_PREDICTION_ROOT_CAUSE.md` | Historical report | 3 | `../build/istanbul-upgrade/legacy-forecast-replay.json`, `LIVE_SYNCHRONIZATION_REPORT.md`
`reports/time-research/ROUND_ID_RESEARCH_PROTOCOL.md` | Historical report | 0 | -

## Engineering and historical script index

All Python files below were parsed and compiled in memory. The symbol is a navigation aid. These standalone tools can require specific environments, credentials or a prior archive. The index makes no claim of executing each script.

Path | Lines | First top-level definition | Direct package imports in graph
---|---:|---|---:
`docs/verification/v4-closure-candidate-20261203/replay-complete-runtime-provenance.py` | 58 | Module-level code | 0
`docs/verification/v4-closure-candidate-20261203/replay-cpython-collection-inputs.py` | 62 | Module-level code | 0
`docs/verification/v4-closure-candidate-20261203/replay-cpython-publisher-runtime.py` | 35 | Module-level code | 0
`docs/verification/v4-closure-candidate-20261203/replay-native-collection-provenance.py` | 98 | `sha` | 0
`docs/verification/v4-closure-candidate-20261203/replay-publisher-runtime-distributions.py` | 156 | `sha` | 0
`docs/verification/v4-closure-candidate-20261203/replay-publisher-wheel-members.py` | 87 | `sha` | 0
`docs/verification/v4-inputs-and-recovery-20261202/formula-builder-domain/replay.py` | 91 | `run` | 5
`docs/verification/v4-inputs-and-recovery-20261202/historical-concurrent-query.py` | 144 | `digest` | 8
`docs/verification/v4-inputs-and-recovery-20261202/matched-resource-profile.py` | 211 | `measured_milliseconds` | 9
`docs/verification/v4-inputs-and-recovery-20261202/replay-active-chrome-relay.py` | 164 | `run` | 4
`docs/verification/v4-inputs-and-recovery-20261202/replay-local-llama-server.py` | 109 | `digest` | 1
`docs/verification/v4-inputs-and-recovery-20261202/replay-optional-pymc.py` | 66 | Module-level code | 1
`docs/verification/v4-inputs-and-recovery-20261202/replay-optional-pysr.py` | 65 | Module-level code | 5
`docs/verification/v4-inputs-and-recovery-20261202/replay-registry-input-domains.py` | 107 | Module-level code | 9
`docs/verification/v4-inputs-and-recovery-20261202/replay-registry-reconstruction-census.py` | 106 | `sha` | 7
`docs/verification/v4-inputs-and-recovery-20261202/windows-file-boundaries.py` | 112 | `load` | 13
`docs/verification/v4-inputs-and-recovery-20261202/workspace-navigation/replay.py` | 126 | `run` | 4
`docs/verification/v4-registry-resources-20261202/catalog-validation.py` | 64 | `digest` | 5
`docs/verification/v4-registry-resources-20261202/idle-desktop.py` | 94 | `run` | 5
`docs/verification/v4-registry-resources-20261202/resource-probe.py` | 166 | `observed_worker` | 6
`docs/verification/v4-registry-windows-20261202/native-boundary-fixture.py` | 117 | `run` | 3
`mobile/make-icons.py` | 28 | `mark` | 0
`reports/time-research/advanced_native_acceptance.py` | 134 | `main` | 9
`reports/time-research/native_acceptance.py` | 182 | `main` | 3
`scripts/accept_v4_1_codex_event_candidate.py` | 179 | `profile_inputs` | 4
`scripts/accept_v4_1_codex_preview.py` | 118 | `open_attempts` | 4
`scripts/accept_v4_1_final_response_candidate.py` | 63 | `gate` | 0
`scripts/accept_v4_1_mcp_candidate.py` | 389 | `prepared_candidate` | 6
`scripts/accept_v4_2_historical_aggregate.py` | 267 | `save` | 11
`scripts/accept_v4_3_operational_plan.py` | 429 | `research` | 12
`scripts/accept_v4_3_quality_review.py` | 198 | `runtime` | 4
`scripts/audit_adaptive_time.py` | 178 | `shifting` | 7
`scripts/audit_betting_activity.py` | 52 | `digest` | 2
`scripts/audit_feature_cutoffs.py` | 46 | `mismatches` | 0
`scripts/audit_formula_lab.py` | 123 | `compact` | 2
`scripts/audit_round_context.py` | 75 | `outcomes` | 5
`scripts/audit_sequence_hardware.py` | 115 | `measure` | 3
`scripts/audit_temporal_relationships.py` | 90 | `quantile_groups` | 7
`scripts/audit_v4_1_advanced_math_boundaries.py` | 127 | `coverage` | 10
`scripts/audit_v4_1_calendar_likelihood.py` | 176 | `likelihood` | 7
`scripts/audit_v4_1_companion_lifecycle.py` | 115 | `request` | 4
`scripts/audit_v4_1_conditional_solver.py` | 99 | `evaluate` | 2
`scripts/audit_v4_1_dependency_replay.py` | 120 | `digest` | 7
`scripts/audit_v4_1_final_conditioning.py` | 241 | `number` | 9
`scripts/audit_v4_1_instrument_controls.py` | 134 | `operating_limits` | 3
`scripts/audit_v4_1_logistic_objective.py` | 89 | `verify` | 2
`scripts/audit_v4_1_mcp_memory.py` | 207 | `Loopback` | 4
`scripts/audit_v4_1_operational_local.py` | 141 | `json_file` | 4
`scripts/audit_v4_1_point_hmm_exact.py` | 226 | `FrozenProject` | 4
`scripts/audit_v4_1_pysr_final.py` | 383 | `fingerprint` | 9
`scripts/audit_v4_1_release_calibration.py` | 258 | `sigmoid` | 8
`scripts/audit_v4_1_release_solvers.py` | 231 | `assert_rejected` | 5
`scripts/audit_v4_1_remaining_backends.py` | 138 | `estimate_gp_worker` | 6
`scripts/audit_v4_1_remaining_direct.py` | 258 | `file_sha` | 15
`scripts/audit_v4_1_remaining_estimators.py` | 336 | `tree_probabilities` | 11
`scripts/audit_v4_1_remaining_search.py` | 212 | `structure_cost` | 7
`scripts/audit_v4_1_remaining_sequences.py` | 232 | `hamilton` | 4
`scripts/audit_v4_2_ai_status_boundary.py` | 81 | `check` | 3
`scripts/audit_v4_2_historical_collection.py` | 110 | `reconstruct` | 9
`scripts/audit_v4_3_automated_research.py` | 208 | `plan_fixture` | 11
`scripts/audit_v4_3_data_integrity.py` | 215 | `save` | 12
`scripts/audit_v4_3_missing_observations.py` | 161 | `fixtures` | 4
`scripts/audit_v4_3_unified_research.py` | 152 | `copy_sqlite` | 8
`scripts/audit_v4_advanced_inventory.py` | 115 | `inventory` | 3
`scripts/audit_v4_bayesian_bands_precision.py` | 147 | `peak_counts` | 4
`scripts/audit_v4_copula_controls.py` | 147 | `gaussian_tail` | 3
`scripts/audit_v4_coverage_controls.py` | 145 | `generate` | 6
`scripts/audit_v4_distribution_fits.py` | 202 | `fixture_receipts` | 5
`scripts/audit_v4_import_boundaries.py` | 103 | `layer` | 0
`scripts/audit_v4_local_engineering.py` | 431 | `digest` | 0
`scripts/audit_v4_logging_reference.py` | 237 | `digest` | 1
`scripts/audit_v4_observation_likelihood.py` | 162 | `log_mass` | 1
`scripts/audit_v4_rank_verification.py` | 190 | `archived_ranks` | 5
`scripts/audit_v4_research_restart.py` | 97 | `reply` | 4
`scripts/audit_v4_robust_conditioning.py` | 104 | `check_ridge` | 4
`scripts/audit_v4_sequence_references.py` | 174 | `current_results` | 6
`scripts/audit_v4_stable_candidate.py` | 319 | `save` | 0
`scripts/audit_v4_stationarity_references.py` | 153 | `sealed_fixture` | 7
`scripts/audit_v4_statistical_completion.py` | 300 | `markdown` | 1
`scripts/audit_v4_synthetic_tail_bootstrap.py` | 168 | `observations` | 5
`scripts/audit_v4_temporal_symbolic_controls.py` | 116 | `temporal` | 10
`scripts/audit_windows_package.py` | 69 | `equal_code` | 0
`scripts/benchmark_betting_activity.py` | 92 | `digest` | 3
`scripts/benchmark_v4.py` | 107 | `main` | 8
`scripts/benchmark_v4_closure_hardware.py` | 89 | `measure` | 1
`scripts/benchmark_v4_lineage.py` | 102 | `seed` | 6
`scripts/benchmark_v4_persistence.py` | 94 | `clone` | 2
`scripts/browser_fixture.py` | 107 | `socket_page` | 0
`scripts/build_v4_1_authenticated_codex_audit.py` | 198 | `payload` | 0
`scripts/build_v4_1_codex_event_audit.py` | 340 | `markdown` | 0
`scripts/build_v4_1_codex_final_acceptance_audit.py` | 240 | `inspect_database` | 3
`scripts/build_v4_1_companion_audit.py` | 96 | `write_archive` | 0
`scripts/build_v4_1_final_response_audit.py` | 191 | `historical_checks` | 0
`scripts/build_v4_1_math_ai_closeout.py` | 324 | `read` | 0
`scripts/build_v4_1_mcp_memory_audit.py` | 224 | `load` | 0
`scripts/build_v4_1_operational_acceptance_audit.py` | 159 | `load` | 0
`scripts/build_v4_1_pysr_final_audit.py` | 196 | `checked_json` | 0
`scripts/build_v4_1_release_acceptance_audit.py` | 226 | `digest` | 0
`scripts/build_v4_1_remaining_verification_audit.py` | 177 | `load` | 0
`scripts/build_v4_2_adaptive_research_audit.py` | 305 | `read` | 8
`scripts/build_v4_2_adaptive_validation_audit.py` | 369 | `encode` | 3
`scripts/build_v4_2_statistical_reliability_audit.py` | 353 | `encode` | 0
`scripts/build_v4_3_automated_research_audit.py` | 287 | `executable_evidence` | 0
`scripts/build_v4_3_codex_gui_fix_audit.py` | 236 | `exact_runtime` | 4
`scripts/build_v4_3_data_integrity_audit.py` | 313 | `encode` | 0
`scripts/build_v4_3_final_operational_audit.py` | 242 | `acceptance` | 0
`scripts/build_v4_3_scientific_evidence_audit.py` | 317 | `replay` | 7
`scripts/build_v4_3_unified_research_audit.py` | 284 | `package_evidence` | 4
`scripts/check_v4_dependencies.py` | 54 | `main` | 0
`scripts/diagnose_external_lifecycle.py` | 138 | `exercise` | 2
`scripts/diagnose_public_crash.py` | 76 | `observe` | 0
`scripts/generate_verification_matrix.py` | 384 | `location` | 0
`scripts/inspect_page.py` | 27 | Module-level code | 1
`scripts/inventory_v4_1_solvers.py` | 62 | `call_name` | 0
`scripts/probe.py` | 31 | Module-level code | 2
`scripts/probe_embedded_browser.py` | 126 | `spin` | 2
`scripts/probe_v4_lmstudio.py` | 49 | `main` | 1
`scripts/publish_auto_formula_audit.py` | 85 | `publish` | 0
`scripts/publish_betting_activity_audit.py` | 82 | `manifest` | 0
`scripts/publish_complete_temporal_audit.py` | 83 | `main` | 0
`scripts/publish_final_integration_audit.py` | 95 | `publish` | 0
`scripts/publish_remaining_requirements_audit.py` | 98 | `publish` | 0
`scripts/reproduce_hmm_audit.py` | 169 | `reference_hmm` | 5
`scripts/run_v4_1_locked_verification.py` | 93 | `locked_versions` | 0
`scripts/smoke_v4_package.py` | 99 | `main` | 0
`scripts/stress_v4.py` | 7 | Module-level code | 1
`scripts/update_independent_audit_matrix.py` | 176 | `tests_by_path` | 0
`scripts/v4_audit.py` | 735 | `digest` | 3
`scripts/v4_audit_notes.py` | 192 | Module-level code | 0
`scripts/v4_benchmark_replay_audit.py` | 168 | `verify_fixture` | 4
`scripts/v4_closure_controls.py` | 87 | `precision` | 4
`scripts/v4_comparison_audit.py` | 205 | `validate` | 2
`scripts/v4_completion_audit.py` | 335 | `apply_completion` | 0
`scripts/v4_completion_evidence.py` | 159 | `calibration` | 2
`scripts/v4_dependency_benchmark.py` | 132 | `publisher_wheels` | 1
`scripts/v4_final_completion_audit.py` | 490 | `baseline` | 0
`scripts/v4_final_release.py` | 698 | `baseline_rows` | 4
`scripts/v4_formula_optimizer_audit.py` | 230 | `read_baseline` | 3
`scripts/v4_local_research_review.py` | 45 | `main` | 1
`scripts/v4_offline_research_tools.py` | 39 | `main` | 1
`scripts/v4_optimizer_evidence_audit.py` | 164 | `verify_fixture` | 3
`scripts/v4_phase2_optimizer_audit.py` | 218 | `baseline` | 1
`scripts/v4_release_controls.py` | 269 | `sidecar_state` | 10
`scripts/v4_requirement_closure.py` | 518 | `read_csv` | 0
`scripts/v4_requirements.py` | 285 | `Scope` | 0
`scripts/v4_sequence_replay_audit.py` | 153 | `verify_sequence_fixtures` | 2
`scripts/v4_symbolic_audit.py` | 142 | `validate_evidence` | 1
`scripts/validate_v4_2_detectors.py` | 254 | `generator` | 8
`scripts/validate_v4_2_statistical_reliability.py` | 154 | `fixture` | 5
`scripts/validate_v4_2_sustained_regimes.py` | 100 | `wait` | 8
`scripts/verify_packaged_browser.py` | 59 | `main` | 0
`scripts/verify_v4_1_authenticated_codex_attempt.py` | 124 | `affine` | 1
`scripts/verify_v4_1_codex_event_candidate.py` | 215 | `serialize` | 4
`scripts/verify_v4_1_codex_event_preservation.py` | 112 | `verify` | 1
`scripts/verify_v4_1_codex_loopback.py` | 216 | `ResponsesFixture` | 5
`scripts/verify_v4_1_final_response_transaction.py` | 87 | `control` | 3
`scripts/verify_v4_1_julia_pysr_evidence.py` | 205 | `compare_domain` | 0
`scripts/verify_v4_2_packaged_cancellation.py` | 102 | `digest` | 6
`scripts/verify_v4_completion_archive.py` | 76 | `digest` | 0
`scripts/verify_v4_preservation.py` | 74 | `main` | 2
`scripts/verify_v4_workload_continuity.py` | 28 | `verify` | 0

## Remaining tracked assets and configuration

The digest prefix is for identifying inspected content at the baseline. Use the full Git tree for authoritative comparison.

Path | Inspection | SHA-256 prefix
---|---|---
`.gitattributes` | Git rules | `056e128cbeab`
`.gitignore` | Git rules | `b1af11766418`
`N_CRASH.spec` | Python compilation | `d7426eadc15a`
`N_CRASH_Chart.spec` | Python compilation | `70f45de4a5b4`
`N_CRASH_Feed.spec` | Python compilation | `0aeb768d4626`
`N_CRASH_STUDIO_V3.spec` | Python compilation | `2b1dfa848c49`
`PROJECT_AUDIT_EXPORT/DATABASE_SCHEMA.sql` | Historical schema comparison | `58565549611a`
`Setup_N_CRASH_Mobile.ps1` | PowerShell parse | `4c757d83651d`
`Start_N_CRASH_Mobile.ps1` | PowerShell parse | `04b556acd338`
`Stop_N_CRASH_Mobile.ps1` | PowerShell parse | `a133c505807d`
`Test_N_CRASH_Mobile.ps1` | PowerShell parse | `71529c59583b`
`chrome_extension/background.js` | JS syntax | `a32d3c914a0d`
`chrome_extension/chart.mjs` | JS syntax | `4f44889569e6`
`chrome_extension/history.mjs` | JS syntax | `6687c5c48c28`
`chrome_extension/history_diff.mjs` | JS syntax | `8e8df93442f8`
`chrome_extension/history_page.mjs` | JS syntax | `a6e113ae5042`
`chrome_extension/manifest.json` | JSON parse | `34fef23b2d10`
`chrome_extension/popup.css` | Stylesheet | `2b5293273e64`
`chrome_extension/popup.html` | Browser markup | `f11be28f71d6`
`chrome_extension/popup.js` | JS syntax | `cf2662df18aa`
`chrome_extension/relay.mjs` | JS syntax | `b7520ecb5c47`
`chrome_extension/telemetry.mjs` | JS syntax | `47280bbeb2c2`
`docs/round-history/explorer.png` | PNG signature and reference search | `56ac616036bc`
`docs/round-history/matches.png` | PNG signature and reference search | `781ac5f9ea25`
`docs/round-history/options.png` | PNG signature and reference search | `2fe50a7c8ec4`
`docs/verification/v4-bayesian-20261130/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-closeout-20261202/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-closure-candidate-20261203/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-engineering-20261130/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-engineering-next-20261203/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-ingress-20261201/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-inputs-and-recovery-20261202/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-interactive-20261201/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-predictive-20261201/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-registry-contracts-20261202/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-registry-resources-20261202/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-registry-windows-20261202/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-science-20261130/.gitattributes` | Git rules | `8f7fa348a70d`
`docs/verification/v4-serial-20261130/.gitattributes` | Git rules | `8f7fa348a70d`
`mobile/build-worker.mjs` | JS syntax | `23371f56a12c`
`mobile/index.html` | Browser markup | `5101f1a967b5`
`mobile/package-lock.json` | JSON parse | `496c81a37954`
`mobile/package.json` | JSON parse | `16256ce5cdae`
`mobile/public/apple-touch-icon.png` | PNG signature and reference search | `cd3b4209ead6`
`mobile/public/icon-192.png` | PNG signature and reference search | `80b3c4abeaef`
`mobile/public/icon-512.png` | PNG signature and reference search | `e339de8750b4`
`mobile/public/launch-landscape.png` | PNG signature and reference search | `6da5f811a4ce`
`mobile/public/launch-portrait.png` | PNG signature and reference search | `a5abb4969e3d`
`mobile/public/manifest.webmanifest` | JSON parse | `b36697c41c2b`
`mobile/public/sw.js` | JS syntax | `787e6e9a28a1`
`mobile/requirements-test.txt` | Dependency profile review | `47cc5c87f76d`
`mobile/requirements.txt` | Dependency profile review | `bedb86f7695d`
`mobile/src/cache.ts` | TypeScript build | `2fdbba9f48b1`
`mobile/src/connection.ts` | TypeScript build | `174625ef9262`
`mobile/src/daily-scores.tsx` | TypeScript build | `de490b2168bc`
`mobile/src/main.tsx` | TypeScript build | `5f68c9726f9e`
`mobile/src/round-comparison.tsx` | TypeScript build | `5f504ac999cf`
`mobile/src/round-explorer.tsx` | TypeScript build | `d9be18bf4d74`
`mobile/src/round-id-history.tsx` | TypeScript build | `a154f3077cfb`
`mobile/src/style.css` | Stylesheet | `6c3e5cec6111`
`mobile/tsconfig.json` | JSON parse | `a0fab8558652`
`pyproject.toml` | Test discovery | `4f025814ce29`
`reports/FEATURE_VERIFICATION_MATRIX.json` | JSON parse | `531964267b51`
`requirements-audit-extras.txt` | Dependency profile review | `67b2073b808c`
`requirements-research.txt` | Dependency profile review | `5eddaee703fc`
`requirements-sequence.txt` | Dependency profile review | `a365c62f6753`
`requirements-studio-lock.txt` | Dependency profile review | `2abdca4f8c7d`
`requirements-temporal.txt` | Dependency profile review | `a3835e474916`
`requirements.txt` | Dependency profile review | `141691307ceb`
`scripts/New-V4EngineeringShortcut.ps1` | PowerShell parse | `1c95ef0d8e07`
`scripts/Publish-V4StatisticalShortcut.ps1` | PowerShell parse | `1a92a872345c`
`scripts/Verify-V4StatisticalCandidate.ps1` | PowerShell parse | `782fe3eb8873`
`scripts/audit_v4_1_julia_recorder.jl` | Julia source only | `5f046e8a9c0c`
`scripts/promote_v4_1_mcp_candidate.ps1` | PowerShell parse | `f0b9802428d5`
`tests/test_chrome_relay.mjs` | JS syntax | `9c5e6279a355`
`tests/test_history_diff.mjs` | JS syntax | `95a01d875205`
`tests/test_tab_telemetry.mjs` | JS syntax | `3ec0c61e4ed4`

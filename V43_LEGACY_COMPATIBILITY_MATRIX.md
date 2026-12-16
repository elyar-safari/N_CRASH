# N_CRASH V4.3 legacy compatibility matrix

## 2026-12-16 · scope

Audited runtime commit `eb1f678b73adede9a07fac1b353327ae7690f585`. Schema 15 adds the `capture_rounds` read view over original rows and canonical occurrence records. A legacy row linked to the same evidence is projected once. Distinct supported occurrences retain their own identities. Schema 13 reads retain their original rows and timing gaps. The legacy key `(session_id, round_id)` can store one row per provider ID in each session. A repeated ID across sessions therefore has separate original rows but can lack a complete lifecycle. The follow-up changed no reader, archive, research cohort, or scientific rule. [Projection](n_crash/round_projection.py) · [Migration](V43_DATA_INTEGRITY_REPAIR_REPORT.md)

## User-facing readers

Status describes the behavior in the scope listed. Repeat support describes the same provider ID with distinct, eligible occurrence evidence.

| Feature | Source or contract | Repeat support and limit | Status |
| --- | --- | --- | --- |
| Dashboard | `gui.Window.dashboard_data` reads `capture_rounds`. | Yes. Counts and recent completed scores are occurrence-level. Quarantined and duplicate captures are excluded. | VERIFIED |
| Round Tracker | `gui.Window.reload_rounds` reads `capture_rounds`. | Yes. Rows with scores expose occurrence and evidence status. The bounded session list can include marked duplicates or quarantined rows for inspection. | VERIFIED |
| Round History → Explorer | `studio.v4_round_explorer` uses `round_explorer.history` and `capture_rounds`. | Yes. The bounded evidence view exposes incomplete rows, sorting and pagination. | VERIFIED |
| Round History → Database | `database_intelligence.inventory` uses `rounds`. | Legacy counts and quality indicators. This tab does not list a second same-session occurrence as a separate inventory row. | VERIFIED |
| Exact Round ID lookup | `round_id_history.lookup` and the companion exact-ID endpoint use `capture_rounds`. | Yes for each permitted original or canonical row. Original start, stop, receipt and observation status remain separate. Cohort and receipt rules govern visibility. | VERIFIED |
| Cross-date comparison | `round_comparison.compare` and its browse route use `capture_rounds`. | Yes for eligible occurrences. Same-day contradictory capture evidence can disqualify a candidate. Different time-of-day matches retain their own occurrence IDs. | VERIFIED |
| Statistics | The desktop Statistics button calls `analysis.completed(..., occurrence_history=True)`. Other callers can retain its legacy default. | Yes for descriptive session statistics. Legacy experiment and mobile overview statistics keep their original selection rules. | VERIFIED |
| Formula Laboratory | Fitting and older holdout reconstruction call legacy `research_data.load_rounds`. Newer archived holdout observations are read as saved. | The live loader selects one identical replay per provider ID and excludes conflicting provider-ID groups. It misses a second same-session occurrence absent from the legacy table. | VERIFIED |
| Prediction Research | `formula_forecast` and `formula_performance` use immutable occurrence-linked records and scoring receipts. Archived legacy predictions and training/history tabs use the existing cautious series. | Yes for current occurrence-bound scoring. Legacy results remain preserved and unverified when occurrence proof is absent. The live fit seed and some historical comparisons retain legacy eligibility. | VERIFIED |
| Mobile Daily Scores | `StudioData.daily_scores` uses `capture_rounds` with a timestamp and tie cursor. | Yes for distinct, corroborated times. Identical outcomes collapse and conflicts can hide start time or make a row ineligible, depending on the time basis. | VERIFIED |
| Mobile Round Explorer | `/api/round-explorer` invokes `round_explorer.history`. | Yes. It shares scope, start-based filters and pagination with desktop Explorer. | VERIFIED |
| CSV and XLSX comparison exports | `round_comparison_export.export` streams the shared comparison result. Desktop and mobile call it. | Yes. Both the matched occurrence ID and the reference occurrence ID are columns. The fixture workbook preserved different occurrence keys under one provider ID. | VERIFIED |
| Saved datasets and research manifests | `datasets.create_dataset` uses legacy qualification and freezes observations. `decode_dataset` and `load_dataset` verify archived payloads and fingerprints. Older replay uses `research_data` under archived cutoffs. | Frozen membership and old identifiers are preserved. The projection supplies no new observations to an existing manifest or sealed cohort. | VERIFIED |

Readers and entry points are in [desktop UI](n_crash/gui.py), [Explorer](n_crash/round_explorer.py), [exact lookup](n_crash/round_id_history.py), [comparison](n_crash/round_comparison.py), [exports](n_crash/round_comparison_export.py), [mobile API](n_crash/mobile_api.py), [mobile queries](n_crash/mobile_data.py), [Formula Laboratory](n_crash/formula_lab.py), and [saved datasets](n_crash/datasets.py).

## Remaining direct legacy table reads

The source audit covered SQL `FROM` and `JOIN` references to `rounds`, the dynamic selector in `analysis.completed`, and callers that inherit those reads.

| Direct reader | Role and effect |
| --- | --- |
| `round_projection.py` | Reads existing evidence as the legacy branch of the occurrence view and provides the pre-15 temporary fallback. |
| `analysis.py` | Legacy session experiments, timed feed historical sequences, staged forecast fallback and archives use the original qualified rows. The explicit occurrence option is used for descriptive Statistics. |
| `captured_clock_comparison.py`, `time_research.py`, `round_id_research.py` | Older receipt-qualified Time Research comparisons and Round ID experiments retain the old selection and reserve/cutoff logic. The separately named cross-date and Explorer routes use occurrence history. |
| `research_data.py`, `datasets.py`, `feature_provenance.py` | Formula fit inputs, replay, dataset creation, feature provenance and original ingress joins retain legacy scope. This also affects indirect callers in Phase 2, benchmark replay, feature storage, high-threshold research, registry dataset selection and time validation. |
| `feed_rounds.py`, `tab_capture.py` | Ingestion compatibility writes and legacy row checks, phase/receipt joins, and old registration and duplicate safeguards. Canonical occurrence ingestion and delivery receipts use separate tables. |
| `feed_model.py`, `live_times.py` | Legacy staged input joins and incremental live series. The companion Overview and statistical groupings inherit that cautious series. The mobile recent-rounds list can add separately supported canonical results. |
| `database_intelligence.py`, `reliability.py`, `research_diagnostics.py`, `v4_health.py` | Legacy inventory, duplicate and conflict diagnostics, coverage statistics and last-round health checks. These metrics do not count every canonical occurrence. |
| `fairness.py`, `mobile_runtime.py` | Legacy reveal linkage and a table-availability probe, respectively. Neither provides an occurrence history list. |

Outside the runtime, `scripts/audit_v4_1_operational_local.py`, `scripts/audit_v4_3_data_integrity.py`, `scripts/verify_v4_preservation.py`, and `scripts/verify_v4_1_codex_event_preservation.py` inspect original evidence and preservation counts. `scripts/benchmark_v4.py` and `scripts/benchmark_v4_lineage.py` benchmark legacy access and receipt lineage. `scripts/v4_release_controls.py` and `scripts/verify_packaged_browser.py` check older package startup and browser fixtures. The archived `historical-concurrent-query.py`, `replay-active-chrome-relay.py`, and `replay-registry-reconstruction-census.py` under `docs/verification/v4-inputs-and-recovery-20261202` retain their original queries. These support scripts are legacy evidence readers. Tests intentionally cover both the original tables and the new view.

## Dated verification

On 2026-12-16 the focused Python suite completed with 74 passes, 11 fixture-gated skips and zero failures in 54.93 seconds. The dedicated workbook probe independently reopened XLSX, checked both occurrence columns, and matched the 1.94× score to its original fixture occurrence. The same fixture had two projected occurrences and one Formula Laboratory loader row. Reading it left its database digest unchanged. Evidence files are `occurrence-compatibility.junit.xml` and `occurrence-xlsx-contract.json`. One of the 11 skips passed separately on the disposable captured-window copy in 9.38 seconds. The other ten require the retained private expectations file. [Test results](V43_FINAL_TEST_RESULTS.md)

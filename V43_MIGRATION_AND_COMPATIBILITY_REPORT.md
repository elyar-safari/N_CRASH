# N_CRASH V4.3 migration and compatibility

## 2026-12-16 · current implementation at `eb1f678b73adede9a07fac1b353327ae7690f585`

The current source schema is **15**. Schema 14 introduced canonical occurrence, scoring and durable delivery ledgers. Schema 15 adds the occurrence-backed `capture_rounds` view and the evidence index. The schema 13 recording copy was migrated to 15 and the automatic schema 13 rollback copy was reopened separately. Original row counts, timestamps, score digest, foreign keys and SQLite integrity were verified. The running standalone and its capture database remained on schema 13. Retain the newer recording independently if it contains subsequent capture data. Open the preserved rollback copy with the old executable. [Repair and migration receipts](V43_DATA_INTEGRITY_REPAIR_REPORT.md) · [Final matrix](V43_FINAL_ACCEPTANCE_MATRIX.md)

## Historical implementation record · schema 14 stage

The following is the original migration design and source-only verification record from the `93a0caea888eb247b818d54471ef5af1cc2e3dee` checkout with then-local integrity changes. The later schema 15 package was verified separately. [Windows package and identity](V43_SOURCE_AND_PACKAGE_IDENTITY.md)

The source introduces additive SQLite schema 14. Tables, indexes and checks for occurrence evidence, predictions, scoring and relay delivery are created in one initialization transaction. The existing initializer creates a local pre-migration SQLite backup when opening an older writable database. The disposable migration test compares the original round, session, legacy forecast and research records before and after migration. It also reopens the schema 13 backup and checks database integrity and foreign keys.

The production databases were accessed through read-only SQLite connections for aggregate evidence. The accepted standalone executable, rollback packages, Windows pairing credentials and stored Chrome pairing were preserved. No executable was rebuilt. The working changes are in the local checkout based on `main` at `93a0cae`.

## Compatibility

- A schema 13 reader or executable remains usable with its original database or the schema 13 backup. The existing newer-schema guard rejects opening schema 14 with a schema 13 executable. A rollback after migration must use a separate pre-migration database copy. Keep the schema 14 recording intact if it contains subsequent capture data.
- Older extension and desktop releases may still use the existing signed array protocol. The two updated components negotiate the durable sequenced protocol. Recovery spools are bound to their original browser identity and retained if a legacy desktop cannot reconcile them.
- Historical round and research APIs retain their legacy tables and keys. No automatic historical backfill, timestamp replacement, forecast mutation, database deletion, provider access or research-cohort reopening is part of this migration. Occurrence-verified scoring begins with new evidence. The existing exclusive development cutoff and retrospective reserve rules remain in their existing paths.

## Modified source and test areas

- Capture and storage changed in `chrome_extension/background.js`, `chrome_extension/delivery.mjs`, `chrome_extension/popup.html`, `chrome_extension/popup.js`, `n_crash/browser.py`, `n_crash/capture_delivery.py`, `n_crash/feed_rounds.py`, `n_crash/gui.py`, `n_crash/occurrences.py`, `n_crash/storage.py`, `n_crash/tab_capture.py`.
- Prediction and diagnostics changed in `n_crash/analysis.py`, `n_crash/feed_model.py`, `n_crash/forecast_records.py`, `n_crash/formula_forecast.py`, `n_crash/formula_forecast_ui.py`, `n_crash/formula_performance.py`, `n_crash/formula_performance_ui.py`, `n_crash/live_formula_models.py`, `n_crash/live_times.py`.
- Tests changed in `tests/test_browser_pairing.py`, `tests/test_capture_delivery.mjs`, `tests/test_chrome_extension.py`, `tests/test_core.py`, `tests/test_formula_forecast.py`, `tests/test_formula_performance.py`, `tests/test_implementation_audit.py`, `tests/test_tab_capture.py`, `tests/test_v43_integrity.py`, `tests/test_v4_health.py`, `tests/test_v4_ingress.py`.

Native packaged acceptance, an authorized live provider session and physical hardware checks remain separate from the source verification in [V43_TEST_RESULTS.md](V43_TEST_RESULTS.md).

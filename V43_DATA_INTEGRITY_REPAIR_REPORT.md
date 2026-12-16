# N_CRASH V4.3 data integrity repair

## 2026-12-16 · final source attribution

The schema 15 runtime reviewed in this report is committed as `eb1f678b73adede9a07fac1b353327ae7690f585`. The migration result applies to a disposable copy. The installed standalone and its original live database remain at schema 13. The exact-match occurrence view supplies current history routes while archived manifests retain their original source and identities. [Compatibility inventory](V43_LEGACY_COMPATIBILITY_MATRIX.md) · [Source and package identity](V43_SOURCE_AND_PACKAGE_IDENTITY.md)

The named evidence files are in the local acceptance distribution under `acceptance-evidence`.

## Raw evidence for the repeated IDs

The earlier report combined group-level counts and treated them as row-level evidence. The preserved capture has 47 repeated groups. The active snapshot still had 48 at inspection. Both sources were schema 13, opened using SQLite `mode=ro`, `query_only=ON` and SQLite read transactions. For every key, the audit joined each original `rounds` row to `round_events`, `raw_messages`, `parsed_events`, and its capture session. The findings are aggregate results.

| Evidence pattern | Preserved database | Active snapshot |
| --- | ---: | ---: |
| Earlier session row with original start and one linked OnStart | 47 | 48 |
| Later session row with original crash, score and one linked OnCrash | 47 | 48 |
| Later crash row also linked to a registration snapshot | 1 | 1 |
| Row with both original event times and score in these groups | 0 | 0 |
| Same-session pair | 0 | 0 |

The provider start preceded the provider stop in every pair. Event differences ranged from 5.024 to 32.004 seconds. Earlier sessions had stopped. Logged application errors were present in both corresponding sessions for 44 preserved pairs and 45 active pairs. The earlier relay opened a new capture session on reconnect, and the legacy writer keyed its projection by `(session_id, round_id)`. A reconnect can therefore split a start and a crash into two rows. The timing and linked events are consistent with that pattern. There is no durable cross-session event or stream key in these schema 13 rows to establish a canonical merge. Each half remains searchable with its original provider ID and an independent legacy observation identity. A repeated ID alone did not identify replayed messages or duplicate completed rounds in these groups.

## Occurrence-level reads

Schema 15 adds the `capture_rounds` compatibility view and an occurrence-evidence index. The original ledger, associated foreign keys, and legacy key remain intact. The shared projection displays the canonical row when raw provenance identifies its corresponding legacy projection, emits additional distinct occurrences, and retains older rows without assigning them to a new capture chain. Exact ID lookup exposes ambiguous incomplete observations, registration snapshots, verified duplicates, and quarantined evidence. Explorer includes the original and receipt timestamps separately. Cross-date comparison preserves start, outcome and occurrence identity, and CSV and XLSX receive occurrence IDs. Conflicts between different sessions with the same provider ID and incompatible same-day evidence remain excluded from verified comparisons. Internal IDs are additional fields. Existing saved provider IDs and timestamps retain their types and values.

The Dashboard, Round Tracker, session descriptive statistics, Round History Explorer, exact ID lookup, comparison and companion Daily Scores read the shared projection. Older research loaders, sealed-cohort selection, and replay of existing manifests keep their existing evidence contracts. The live research index remains conservative when a provider ID is ambiguous. Raw registration messages remain in the captured event archive and can be inspected separately. Missing provider transitions remain unknown until a corroborated event arrives.

## Version and backup verification

Reviewed schema versions 1 through 15 in `n_crash/storage.py`. Versions 1 through 9 built capture and the legacy prediction projection. Versions 10 through 12 added receipt, research, stage and capture-watermark evidence. Version 13 revised feature materialization. Version 14 introduced occurrence, scoring and durable relay ledgers. Version 15 adds the read projection and evidence index without replacing any original table.

An SQLite backup made from the read-only preserved database was migrated in a disposable directory on C:. The working copy moved from schema 13 to 15. The generated rollback copy reopened at schema 13 and matched the baseline counts for every original table. Each version contained 85,700 original round rows. Timestamp, score and identity digest `3851e3d7e277dad8c18e731f418f41ddad43ea34bea70fab7cc7bddcb477ae01` matched before and after and in rollback. SQLite quick checks returned `ok` with zero foreign-key violations. Runtime was 158.9 seconds. The migrator never opened a production path for writing. Migration receipt (`migration-results.json`)

## Source and verification coverage

Storage and history changed in `n_crash/storage.py`, `n_crash/round_projection.py`, `n_crash/round_explorer.py`, `n_crash/round_id_history.py`, `n_crash/round_comparison.py`, `n_crash/round_comparison_export.py`, `n_crash/gui.py`, `n_crash/analysis.py`, `n_crash/companion.py`, `n_crash/mobile_data.py`, `n_crash/mobile_api.py`, and `n_crash/studio/v4_round_explorer.py`. Companion rendering uses the occurrence key in Daily Scores, Explorer, exact ID lookup and comparison. `tests/test_v43_occurrence_history.py` independently checks two completions for the same provider ID on one connection, date ordering, millisecond precision, original legacy row count, distinct score association, pagination, mobile Daily Scores and CSV provenance. The historic same-session projection remains available for old readers and immutable research contracts. See [final test results](V43_FINAL_TEST_RESULTS.md).

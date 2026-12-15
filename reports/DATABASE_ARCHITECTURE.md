# Database architecture

The source app uses `data/databases/capture.sqlite3`. Schema 12 retains transport and research records in a single WAL database with foreign keys enabled. This upgrade reuses the schema. The existing upgrade path backs up an older supported database before modifying its schema.

| Component | Purpose |
|---|---|
| `capture_sessions`, `connections`, `raw_messages` | Transport source, provenance, and receive time. Message identity is session, connection, and sequence |
| `parsed_events`, `round_events` | Retained event shape and source-message links |
| `rounds`, `round_stages` | Round outcomes and announcements. Each is keyed by session and round ID |
| `capture_receipts`, `capture_watermarks` | Retention evidence and reported sequence boundaries |
| `candidate_features` | Optional saved observations with a recorded availability time |
| `research_runs` | Append-only experiments, formula replay traces, and frozen live forecasts |

Capture writes are transactional. The post-commit notification refreshes the in-memory round index, which deduplicates equivalent observations and excludes conflicting or overlapping results when building the verified cohort. Database Intelligence reads committed inventory on a worker connection and uses the existing round index for freshness, the latest ID, and the chart.

An experiment record stores configuration, dataset fingerprint, cutoff, structured results, and a digest. Triggers reject updates, deletes, and replacements of existing research IDs. Those protections apply to the app and ordinary SQLite writes. A user with unrestricted access to the database file can alter its schema or replace the entire file, so the digest and triggers provide no external tamper attestation.

[SQLite schema and migrations](../n_crash/storage.py) · [Round loader and cutoff rules](../n_crash/research_data.py)

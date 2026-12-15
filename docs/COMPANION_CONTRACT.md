# Companion data contract v1

Run `python -m n_crash.companion path/to/capture.sqlite3 --limit 50` to emit JSON through the read-only SQLite path. No HTTP server or mobile app is required. The command has no Qt or Windows import. Dates in this contract use ISO 8601 UTC offsets. Clients should display local time using their own selected timezone.

| Field | Representation |
|---|---|
| `contract_version` | `n-crash-companion-1`. Clients must handle an unknown major contract explicitly. |
| `completed_rounds` | Bounded latest eligible local completed feed rows with ID, UTC start, UTC completion and multiplier. |
| `research` | Latest healthy immutable research run identifier, archival version and historical result summaries. |
| `formula_registry` | Stable registered key, name, family, version and definition description. |
| `application_health` | Storage readability and schema version. Live capture state is unreported in this offline snapshot. |
| `database_statistics` | Local table counts for rounds, events, research records and features. |
| `research.results[].holdout` | Archived sample count, MAE/RMSE, Brier and log loss when recorded. Omitted metrics are unavailable. Gain intervals are optional. |

A validation label applies to the referenced historical cohort. Baseline and experimental estimates retain distinct result types. Raw WebSocket messages, URLs, browser state, account information and settings are excluded. Treat the output as a local dataset because it includes captured round times. The installable companion uses an authenticated API with separate pagination and synchronization. [Mobile installation](MOBILE_INSTALL.md) · [Mobile security](MOBILE_SECURITY.md)

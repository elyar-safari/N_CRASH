# N_CRASH feature gap analysis

The existing PySide6 app includes Chrome capture, scoped CDP observation, nested targets, reconnection, round tracking, timing verification, schema signatures, WAL, backups, historical probabilities, walk-forward comparisons, streaks, chart and calendar context, and forecast records. The repository describes an earlier Edge probe. The working entry points use Chrome and Chrome CDP.

| Area | Existing capability | Upgrade target |
|---|---|---|
| Capture and quality | Scoped WebSocket projections, round phase events, deduplication, reconnect | Persist collector arrival timing and report missing phases, delivered sequence gaps, connection information and schema variants |
| Round comparison | Same time window summarized by date | Page individual round times and multiplier scores |
| Statistical research | Distributions, paired Brier intervals and pattern analysis | Independent statistical tests, effects, uncertainty and corrected significance |
| Models and features | Live history and conditional estimates | Offline feature registry, reference forecasts, logistic and tree candidates, separate calibration and ensemble fitting |
| Validation | Existing expanding walk-forward | Frozen chronological validation and holdout, purge, independent leakage audit and synthetic controls |
| Evaluation | Live Brier and multiplier error | Holdout loss, ranking and calibration metrics, paired comparison and drift checks |
| Fairness | Placeholder and verification schema | Local hash and HMAC checks for supplied evidence, with provider limitations |
| Integrity | Serialized forecast and experiment history | Versioned, append-only research results, dataset fingerprint and offline reproducibility |

Baseline source and a consistent SQLite snapshot were backed up before implementation. The live database uses schema 9 at inspection.

The upgrade implements the targets above through existing capture and GUI entry points. The prior capture path already supported reconnects, nested frames, redaction, and supported round events. The new diagnostics expose observed gaps and incomplete records. A machine-wide connection outage can leave no event to classify. See [the upgrade report](UPGRADE_REPORT.md) and [known limitations](KNOWN_LIMITATIONS.md) for verification results and remaining gaps.

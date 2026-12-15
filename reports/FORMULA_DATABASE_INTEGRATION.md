# Formula and database integration

1. A matched feed announcement opens the save window for the concrete round ID. The forecasting transaction checks that the round is still current and that neither its start nor result is already known.
2. The existing Auto point estimate and the above-7× probability are saved with the same round record. The probability can be present while Auto is still gathering enough evidence for a point estimate.
3. A completed round is scored only when the verified start is later than the frozen save time. The latest comparison displays the recorded probability, actual multiplier, and per-round Brier loss.
4. Database Intelligence shows the committed inventory, recent verified multipliers, freshness, observation-health indicators, and saved evaluations. A full integrity check runs on a worker.
5. Select a saved evaluation and click **Actual vs Predicted**. The existing point replay offers each candidate with a stored aligned trace. The threshold replay plots the candidate probability, training baseline, and observed binary outcome for the validation and holdout partitions.

The inspected point catalog replay exposed 56 selectable formulas across 3,179 holdout observations. Unsupported prediction positions remain gaps. The threshold replay had 752 paired observations in each partition. Live validation uses the most recent saved qualification decision. The current rejection leaves the updating historical rate in use. A candidate that passes both gates is eligible for future announcements only, subject to the persisted experiment creation time and matching input bucket. Wagering and cashout are outside this integration.

Open **Compare rounds** from a completed Formula Research run, or **Actual vs Predicted** from Database Intelligence. **Tolerance details** shows the saved estimate's error profile, preset rates, training baseline, and the breakdown by actual multiplier and Istanbul date. **Shared rounds only** limits the replay to the comparison cohort. In **Charts**, select **Actual and predicted with tolerance** and choose an absolute or relative preset or a custom limit.

**Archive tolerance review** creates an append-only `point-tolerance-2` record tied to the source forecast. Reopening the saved review from Database Intelligence shows all formulas and their date-level significance results. Existing `point-tolerance-1` entries remain readable. The update uses the existing SQLite schema. [Matched accuracy and date tests](FORMULA_VALIDATION_REPORT.md)

[GUI and replay audit](../build/database-intelligence/audit.json) · [Validation evidence](INDEPENDENT_VALIDATION_REPORT.md)

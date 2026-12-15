# Why 1.94× stayed on screen

**1.94× was the historical-median fallback selected by the legacy pipeline.** Source tracing found no hardcoded live 1.94× value. The old point model sorted all eligible historical values, used the median unless the learned conditional median passed its checks, rounded it to two decimals before storage, and later rendered the stored value to two decimals.

1. The Chrome relay accepted `OnStage` and invoked the old `forecast_round` path.
2. The legacy reader combined archived and captured results available under its cutoffs, deduplicated IDs, and passed the resulting values to `multiplier_model`. Caches were keyed on the ordered outcome values.
3. `multiplier_model` chose **Historical median** for the examined records. If the middle observation or middle pair of the cohort stays at 1.94×, a new outcome can increase cohort size while leaving the raw median unchanged.
4. SQLite held the selected value, its baseline, method, creation time and eventual actual result. The old GUI read the newest stored forecast and displayed its multiplier independently of whether it had a verified pre-start timestamp.

The checked snapshot contained **15,551** stored point forecasts between **1.93× and 1.97×**. **10,362** specifically held 1.94× and the method **Historical median**. Eight successive completed examples independently reproduced a median of exactly **1.94×** as the reconstructed input count increased from **20,579 to 20,586**. Raw values were already equal before rendering. No explanation based on a disconnected signal or two-decimal display rounding is needed for those records.

The same 1.94× group included **46** saves at or after the reported round start and **43** records with no reported start. The eight examples were late. This timing defect is separate from the stable median, and the old screen could make both look like a live prediction. The new capture wiring creates no forecast on a live stage. It shows verified observations, freshness and descriptive summaries, and preserves saved forecasts as historical records with their timing labels. Experimental forecasts run offline.

[Eight-round reconstruction](../build/istanbul-upgrade/legacy-forecast-replay.json) · [Legacy model implementation](../n_crash/analysis.py) · [New synchronization](LIVE_SYNCHRONIZATION_REPORT.md)

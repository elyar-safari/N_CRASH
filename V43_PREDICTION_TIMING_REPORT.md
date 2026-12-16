# N_CRASH V4.3 prediction timing

## Current acceptance

The companion estimates endpoint now uses the same occurrence-bound verdict as the desktop. It reopens the immutable record, checks the stored occurrence and scoring evidence, and returns the saved creation time, exclusive cutoff, model value and status. A legacy estimate remains visible as an archived observation if the occurrence proof is unavailable. Its old stored result is retained without becoming an occurrence-verified score. A missing start has no lead time. The historical median retains its statistical-baseline label and sample count. No estimator, training objective, eligibility threshold, winner rule, or scientific acceptance criterion was changed in this phase.

The copied schema 13 archive preserved all 15,602 legacy prediction rows and all 67,807 research runs after migration and rollback verification. The linked start-only and crash-only rows from the repeated-ID investigation remain unmerged. This keeps the late and pre-start labels independent of nearby capture receipts. See [raw evidence and migration](V43_DATA_INTEGRITY_REPAIR_REPORT.md).

The prediction compatibility repair is in `n_crash/mobile_data.py`. The unchanged scoring rules are implemented in `n_crash/occurrences.py`, `n_crash/formula_forecast.py`, `n_crash/formula_performance.py`, `n_crash/forecast_records.py`, and `n_crash/analysis.py`. `tests/test_v43_integrity.py` verifies strict timing, single scoring, future perturbation and model-cache invalidation. `tests/test_v43_occurrence_history.py` exercises the companion prediction query against a disposable capture. The run status and current evidence are in [final test results](V43_FINAL_TEST_RESULTS.md). Historical median concentration is diagnostic. Live provider predictive validity and physical-device use remain unverified.

## Audited paths

The two live prediction writers on this source tree are the Formula Forecast worker and the optional legacy staged feed forecast. Historical median previews, same-clock summaries and inspector previews are diagnostic calculations. Candidate fits and retrospective studies retain their existing research archives.

The legacy staged writer previously updated timestamps and outcomes by provider ID alone, including results recovered from registration history. Formula Forecast keyed the frozen run by provider ID and looked up starts and actuals across sessions using that same ID. A uniquely timed row in a reused-ID group could lend its outcome to a forecast originated elsewhere.

## Prediction and score receipts

Each new targeted legacy or Formula Forecast record has an immutable prediction ID, occurrence ID, creation timestamp, exclusive input cutoff, actual model or formula method and version, fingerprint, saved value or bundle, and an eligibility designation. Formula bundles retain per-method values, model versions, selections and fit context. Legacy fit receipts retain the original model-input digest and add a fingerprint for the source rows and selected inputs.

The immutable prediction row starts pending. The occurrence evidence and separate score receipt provide the effective status. Scoring uses the verified original provider start and same-occurrence crash evidence. Creation equal to or later than the start is excluded. A registration score by itself, an unknown time, an unrelated capture chain and contradictory results cannot produce a verified score. During an unresolved relay sequence gap, scoring waits for reconciled evidence. A known interruption affecting the prediction interval leaves it unverified. Each prediction bundle is limited to one score receipt. Charts and Auto comparisons use occurrence-bound pairs. Previously recorded results are retained and their lack of canonical evidence is shown in the verified live comparison.

## Repeated 1.94× and diagnostics

The active schema 13 database contained 15,602 legacy forecasts. All 10,409 legacy values equal to 1.94 were labeled Historical median. The same read found 3,313 Formula Forecast historical cells equal to 1.94 and zero recorded Auto choices of that named baseline in valid JSON Formula Forecast records. A repeated median is consistent with the underlying ordered sample staying stable. This evidence does not establish a hard-coded value or a cache defect.

The current display identifies the selected method, the sample count for Historical median, reasons for insufficient model inputs, fitted constants, guarded raw outputs and available Auto comparison history. Fit bindings retain the archive identity and comparison to the whole frozen context. Chronologically ineligible rows and newly quarantined data cannot qualify as current fit inputs. A stale or disconnected estimate does not become the forecast for another occurrence.

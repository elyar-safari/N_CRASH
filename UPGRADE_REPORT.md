# N_CRASH advanced upgrade

## Using the upgrade

Open [N_CRASH_Feed.exe](dist-advanced-research/N_CRASH_Feed/N_CRASH_Feed.exe) from its packaged folder. Prediction Research → Same time across dates contains the existing daily summary and a paginated Time / Score table for the selected date. For the 6:33 PM minute, set From to `18:33` and Until to `18:34`. Times use Istanbul local time.

The Research Lab sidebar page runs offline models and statistical tests against saved data in a background worker. Its tabs display model results, validation, calibration, anomalies, features, and diagnostics. The Provably-Fair Verifier accepts supplied commitments and reveals. Reload the unpacked Chrome extension from the existing project folder to receive the new arrival timing fields. The existing relay accepts messages from older extension versions.

## Implementation

| Area | Delivered |
|---|---|
| Capture | Collector monotonic time, extension timing when supported, relay-delay measurements, and diagnostics for stored gaps, incomplete data and schema variants |
| Data | SQLite schema 10, automatic pre-migration snapshot, round-start index, append-only offline experiment records and digest-only verification history |
| Statistics | Dependency, entropy, stability and change-point tests, effect estimates, adjusted significance, rolling results and bootstrap intervals |
| Modeling | Empirical and historical references, logistic regression, Random Forest, Extra Trees, optional installed boosted trees, and offline averaging and stacking |
| Evaluation | Chronological and purged partitions, expanding and rolling validation, calibration, holdout scoring, leakage auditing, synthetic controls, and drift diagnostics |
| GUI | Same-time comparison details, one integrated Research Lab, and an extended fairness verifier |

Existing modules changed were `n_crash/analysis.py`, `n_crash/gui.py`, `n_crash/storage.py`, `n_crash/tab_capture.py`, `chrome_extension/background.js`, and `chrome_extension/manifest.json`. Existing tests changed were `tests/test_core.py`, `tests/test_gui.py`, and `tests/test_tab_capture.py`. The README was updated.

New modules are `n_crash/fairness.py`, `n_crash/leakage.py`, `n_crash/research.py`, `n_crash/research_data.py`, `n_crash/research_diagnostics.py`, `n_crash/research_models.py`, `n_crash/research_statistics.py`, and `n_crash/research_ui.py`. New tests are in `tests/test_research.py`. The new `requirements-research.txt` lists NumPy, SciPy, scikit-learn and psutil. The Chrome extension version is 1.3.9.

A pre-upgrade source copy and a consistent snapshot of the live SQLite database are in [the backup folder](backups/advanced-upgrade-20261125-183622). Validation used copies of the saved snapshot. The app performs the production schema migration on first launch.

## Verification

| Check | Result |
|---|---|
| Default Python suite | 38 passed, 10 optional Chrome tests skipped, 0 failed |
| Opt-in Chrome and relay suite | 17 passed, including the 10 optional tests, 0 failed |
| Node extension helper suite | 4 passed, 0 failed |
| Captured-data migration and offline benchmark | Schema 9 to 10 on a copy, 13,578 verified rows selected in 0.274 s, 2.816 s in the research pipeline |
| Source GUI benchmark | Analysis, saved result, model table and reliability chart completed in 5.078 s under offscreen Qt |
| Windows package startup | Clean schema-10 database startup passed in 2.023 s under offscreen Qt |
| Million-row partition and fingerprint | 1,000,001 synthetic rounds. Split 0.052 s, fingerprint 2.757 s, Python process RSS 327.9 MiB afterward |
| Million-row SQLite and feature check | 1,000,001 recorded fixture rows. Batch write 7.483 s, load and validation 5.488 s, 15-feature generation 76.757 s, process RSS 368.4 MiB afterward |

The 2,445-round holdout gave Brier 0.249809 for historical frequency and 0.250180 for the closest learned candidate, stacked logistic regression. The data did not establish a reliable next-round signal. The applied migration, packaging and benchmark checks used local data and fixtures. See [known limitations](KNOWN_LIMITATIONS.md) for unvalidated capabilities.

## Reports

- [Feature gap analysis](FEATURE_GAP_ANALYSIS.md)
- [Model benchmark](MODEL_BENCHMARK.md)
- [Validation report](VALIDATION_REPORT.md)
- [Leakage audit](LEAKAGE_AUDIT.md)
- [Statistical findings](STATISTICAL_FINDINGS.md)
- [Known limitations](KNOWN_LIMITATIONS.md)
- [Changelog](CHANGELOG.md)

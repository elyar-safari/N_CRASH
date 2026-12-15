# N_CRASH Phase 2 implementation

## Use in the desktop app

Open **Research Lab → Phase 2** and select **Run Phase 2**. Scientific verification displays Brier gains and uncertainty. Statistical research displays conditional information, Bayesian comparisons, conformal coverage, validation shift, and synthetic controls. Explainable AI shows feature-level SHAP, permutation importance, ablation, and performance. Use the run history to load a saved experiment, compare two runs, export Markdown, or replicate a frozen model on a later period.

Open **Research Lab → Event Replay** to load a saved capture session. Adjust playback speed, pause or resume, or set periodic drops, delays, and an interruption window. The replay issues each stored payload only when its simulated receipt time is reached. A capture is identified by its SQLite session ID. The original replay order uses stored message IDs with collector monotonic offsets where recorded and UTC offsets otherwise.

## What changed

| Area | Implementation |
|---|---|
| Replay | Offline stored-message playback with deterministic fault schedules. The Phase 2 robustness check uses the same scheduler to delay or hide prior outcomes before rebuilding features. |
| Dependencies and noise | Conditional mutual information for threshold outcomes, blocked label permutations, a randomized negative control, three chronological stability blocks, and false discovery rate adjustment. |
| Feature evaluation | Individual and group removal across temporal validation blocks, blocked permutation importance, Spearman redundancy, and exact interventional linear SHAP on the log-odds scale. A removal requires corrected positive gains in every validation block. |
| Bayesian comparison | Approximate block-normal model for paired Brier gains, point null versus a zero-centered normal alternative, three prior scales, credible intervals, and log Bayes factors. |
| Conformal | Split conformal intervals around the training median on the log-multiplier scale. Reports 80% and 90% coverage, width, Wilson intervals, and independent and shifted controls. |
| Optimization | Bounded search over logistic regularization with nested forward folds, outcome-availability purges, early stopping, candidate records, and validation sensitivity by `C`. The search only uses the training period. |
| Adversarial validation | A domain classifier uses early slices from each period for fitting and later slices for evaluation. It reports AUC, feature attribution, missingness differences, and session overlap. |
| Synthetic lab | Seeded independent, alternating, and shifted outcomes with duplicates, delays, interruption, missing observations, target contamination, and future-timestamp injections. |
| Experiments | Reuses the append-only SQLite run table. Stores dataset, configuration, protocol, and artifact hashes. The numeric model artifact can be scored on a later disjoint period without refitting. |
| Classification | An independent verifier compares gains with the baseline, applies corrected significance, checks provenance and perturbation stability, and requires compatible uncertainty and a separate dataset for a reproducible finding. |

New code is in `n_crash/replay.py`, `n_crash/phase2.py`, `n_crash/phase2_models.py`, `n_crash/phase2_statistics.py`, `n_crash/phase2_synthetic.py`, `n_crash/scientific_verification.py`, and `n_crash/phase2_ui.py`. Existing research storage, data loading, model preprocessing, and Research Lab integration are extended. SQLite schema 10 already provides the tables needed for Phase 2. The research requirements now declare `threadpoolctl` to limit native CPU threads during model studies. SHAP is computed analytically for this specific linear model. [SHAP LinearExplainer reference](https://shap.readthedocs.io/en/stable/generated/shap.LinearExplainer.html)

## Results on the preserved capture

The 2× study used 13,578 verified live rounds and evaluated the last 2,445 as its frozen holdout. The baseline Brier score was **0.249809** and the fitted candidate scored **0.253063**. The paired gain was **−0.003254** with a 95% block-bootstrap interval from **−0.005264 to −0.001310**. The adjusted improvement p-value was **1.0**. No removal met the feature selection criterion. The research pipeline took **5.13 s** on the saved snapshot copy.

An additional check trained on the first 6,789 rounds and evaluated the same frozen artifact on a later, disjoint 6,789-round input period. The later final holdout contained 1,223 rounds. The frozen model scored **0.249957** versus **0.249258** for its frozen baseline. Its adjusted improvement p-value was **1.0**. No reproducible historical predictor was identified.

The conditional lag estimate was **0.000168 bits** on 9,477 eligible discovery rounds, with adjusted p **0.71**. The independent synthetic control produced adjusted p **0.70**. The alternating control produced adjusted p **0.01** with the same capture faults. All three synthetic scenarios rejected the deliberately contaminated feature and future timestamp. The capture stress test hid 715 outcomes and delayed 990 in the full study.

The nominal 90% conformal interval covered **89.7%** of captured holdout outcomes, with mean width **9.24×**. Coverage was **90.7%** on the independent control and **60.4%** after the injected distribution shift. At a Bayesian prior standard deviation of .01, the 95% credible interval for Brier gain was **−0.00513 to −0.00127** under the alternative model. The adversarial classifier AUC was **0.977**. Weekday sine contributed the most to distinguishing those periods, which is evidence of feature shift between time blocks.

[Full benchmark and replication data](docs/PHASE2_BENCHMARK.json) · [Generated experiment report](docs/PHASE2_EXPERIMENT.md)

## Verification

- The final Python run passed all 53 tests with Chrome fixtures enabled in 80.55 seconds. The separate-window fixture now waits for the popup status element and the expected status after a repeat run exposed a timing race. The four JavaScript extension tests passed.
- A source Qt run exercised a real archived experiment, the 15-row SHAP and ablation table, history reload, Markdown export, and loading and pausing a 970-message replay. Automated tests covered deterministic timing, holdout isolation, interval calculations, contamination rejection, and frozen replication.
- The Windows executable passed its offscreen startup check in 2.45 seconds on a copy of the archived SQLite database. It migrated the old schema and preserved all 14,235 stored rounds. End-to-end research and replay were verified in the source Qt application.

## Reproduce and interpret

Use a writable copy of the snapshot for historical verification.

```powershell
python -B -m n_crash.phase2 --database .\copy\capture.sqlite3 --threshold 2 --seed 42 --cutoff 2026-11-25T15:36:22+00:00 --report .\phase2-experiment.md
python -B -m n_crash.phase2 --database .\copy\capture.sqlite3 --cutoff 2026-11-21T20:53:25.222999+00:00
python -B -m n_crash.phase2 --database .\copy\capture.sqlite3 --replicate ORIGINAL_ID --since 2026-11-21T20:53:25.223000+00:00 --cutoff 2026-11-25T15:36:22+00:00
python -B -m n_crash.phase2 --database .\copy\capture.sqlite3 --compare ORIGINAL_ID REPLICA_ID
```

Use the experiment ID from the second command as `ORIGINAL_ID` and the ID from the third as `REPLICA_ID`.

- Replay uses stored, redacted messages and simulated outages. Captured sessions can contain gaps and records without monotonic stamps. The GUI loads up to 50,000 messages per selected session and keeps the last 500 output lines visible.
- Fitting defaults to the latest 30,000 verified rounds and supports up to 60,000 per experiment. The optimization deadline is checked between candidates. A deadline reached during a run may change which candidates complete. Saved reports include the completed trials.
- Permutation and bootstrap results rely on the chosen blocks being an adequate approximation of local dependence. Corrections cover each reported family. Repeated exploratory choices or overlapping periods do not create independent replications.
- Split conformal's marginal coverage relies on exchangeable calibration and test scores. Time-dependent or shifted data can violate that assumption. Wilson intervals serve as diagnostics. Bayesian credible intervals and Bayes factors depend on the stated prior and block-normal likelihood. [Split conformal under non-exchangeability](https://www.jmlr.org/papers/volume25/23-1553/23-1553.pdf)
- SHAP values describe how the fitted logistic model uses observed inputs. Correlated features can share or shift attribution. A high adversarial AUC can reflect calendar or capture-session differences and is not evidence that game outcomes can be forecast.

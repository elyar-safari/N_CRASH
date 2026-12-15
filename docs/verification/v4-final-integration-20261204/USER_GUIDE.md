# Research Studio V4 formula integration

## Frozen Registry evaluation

1. Freeze a receipt-qualified development dataset in **Data Intelligence → Dataset versions**. The evaluation retains its exclusive cutoff and immutable fingerprint.
2. Open **Formula Builder → Browse registry → Historical evaluation**. Select **Logarithmic regression** for Ridge point estimates or **Logistic regression** for threshold probabilities. You can select both. Enable any combination of **Prior multipliers**, **Istanbul calendar**, and **Round metadata**. Leaving all groups clear keeps the existing default Registry evaluator for conventional formulas.
3. The table identifies unavailable model and feature combinations. Choose your dataset, threshold, and **Run evaluation**, or save a draft through **Create Experiment Manager job**. The existing worker runs the calculation offline.
4. Select multiplier or probability results, apply a tolerance, and choose **Open Scientific Verification** to verify the result. **Open in Formula Laboratory** shows archived point fits. **Open Formula Comparison** opens matching estimates. **Export fitted evidence** saves expressions, fitted inputs, coefficients, optimization evidence, and the verification receipt when present.

## Discovered expressions

Use **Formula Laboratory → Automatic Discovery** for Native or gplearn searches. A frozen PySR build displays that backend as unavailable. A source run requires an existing PySR Python installation and compatible Julia on PATH with its dependencies already initialized locally. Follow the upstream setup instructions when preparing an authorized source environment. [PySR project](https://github.com/MilesCranmer/PySR).

Saved candidates retain their expressions, coefficients, domains, estimates, and verification receipts. Select the discovered candidate in **Browse registry** and use **Open discovery candidate evidence** to inspect the original archive. For an archived historical fit, open **Historical evaluation** and choose a later immutable development dataset with a nonoverlapping set of round identities. The replay uses the original feature version, input order, coefficients, and imputation. Synthetic candidates have no historical coordinate mapping. Select multiple eligible candidates for comparison on the same later holdout.

## Historical Comparison and Leaderboard

**Temporal Analysis → Historical Comparison** supports date selections, exact and tolerant Istanbul clock matching, sequences, and calendar heatmaps. **Archived formula errors** joins a selected Registry point result to the visible historical matches by round identity, start timestamp, and actual multiplier. Its chart and export report coverage and retain UTC coordinates. The **Archived mean absolute error** heatmap uses these same joined observations and shows the scored count per cell.

Open **Leaderboard → Archived research filters** or use **Open research leaderboard** from a completed Registry study. Choose a dataset and archived study, then select the outcome domain and metric. Filter by formula version, feature group, verification status, and Istanbul dates. Values are recalculated on one set of shared archived holdout rows per study and outcome domain.

Betting Activity remains descriptive while field meaning, currency, units, completeness and round linkage are unverified. Historical rankings describe the selected archived cohort. Discovered formulas remain research candidates.

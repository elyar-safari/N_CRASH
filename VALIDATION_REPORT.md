# Independent validation

## Formula catalog verification · 27 November 2026

Captured replay `b77a753be6134030a24ffd27cd97f864` used 17,661 verified rounds and 3,179 holdout outcomes.
The cohort SHA-256 is `27f3c28b429b23a8d07823514810e8dcd2fbc3a915fe5c489463fa7c0d3775ce`. No candidate passed the independent validation gates.
The capture archive overlaps earlier studies. The evidence here comes from historical replay and controlled datasets.

The contamination test replaces withheld multipliers and verifies that discovery, fitted parameters,
calibration, imputation and development metrics are identical. The frozen checkpoint preceded holdout scoring.
The current controls produced 53 passing candidates on the planted
mathematical datasets and 0 on the independent IID controls.

The latest suite ran 136 Python tests with zero failures or skips and 4 JavaScript tests.
The per-round export was independently reconciled against the exact candidate traces and outcomes.
[Evidence and terminal output](reports/TEST_RESULTS.md) · [Formula study](reports/FORMULA_DISCOVERY_REPORT.md)

## Earlier independent validation

Run `9ed33e01d45840fca82ddfc6bcafb871` used model version and dependency versions stored in the [full benchmark result](backups/advanced-upgrade-20261125-183622/benchmark-result.json). Its dataset SHA-256 was `ba69b647d2e1d64b5f5e7693c6e419f77df2ba799e76c0e5a7ac884b3f8e9392`.

| Partition | Rounds | Use |
|---|---:|---|
| Training | 7,467 | Estimate base rates and fit preprocessing and models |
| Validation | 2,037 | Fit ensemble weights and stacking on early rows, select on the last 1,019 rows |
| Calibration | 1,629 | Fit Platt and isotonic alternatives for the selected forecast |
| Final holdout | 2,445 | Score the frozen candidates and estimate uncertainty |

The purge checks removed zero rows in this snapshot. Expanding logistic walk-forward Brier was 0.250869 versus 0.250219 for its fold-specific historical baseline. Rolling logistic Brier was 0.256108 versus 0.250642. Each walk-forward method scored 2,037 validation rounds. The independent negative control yielded a logistic Brier gain of −0.001364, with a 95% interval from −0.002574 to −0.000122. The automated positive control injects alternating outcomes and confirms both detection and holdout improvement.

Run the CLI against a writable copy of the preserved snapshot to reproduce the scored dataset.

```powershell
python -B -m n_crash.research --database .\copy\capture.sqlite3 --threshold 2 --seed 42 --cutoff 2026-11-25T15:36:22+00:00
```

An experiment ID identifies one run. Re-running the same dataset provides a reproducibility check. An additional unseen period is needed to establish replication when a candidate clears the initial holdout. No reliable predictive signal was established.

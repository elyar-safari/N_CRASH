# Offline model benchmark

The benchmark used 13,578 verified live rounds from the pre-upgrade backup, a cutoff of 2026-11-25 15:36:22 UTC, threshold ≥2×, and seed 42. It selected the historical-frequency model on validation, then scored every candidate on the same 2,445-round holdout. Lower Brier and log loss are better.

| Model | Holdout Brier | Log loss | ROC AUC |
|---|---:|---:|---:|
| Historical frequency | 0.249809 | 0.692765 | 0.5000 |
| Empirical distribution | 0.249809 | 0.692765 | 0.5000 |
| Platt calibration of selected model | 0.249909 | 0.692966 | 0.5000 |
| Isotonic calibration of selected model | 0.249909 | 0.692966 | 0.5000 |
| Stacked logistic regression | 0.250180 | 0.693508 | 0.4912 |
| Extra Trees | 0.250968 | 0.695099 | 0.5040 |
| Random Forest | 0.251490 | 0.696156 | 0.5071 |
| Simple average | 0.251930 | 0.697050 | 0.4957 |
| Weighted average | 0.251930 | 0.697051 | 0.4957 |
| Logistic regression | 0.254892 | 0.703203 | 0.4777 |

The stacked model had the smallest Brier shortfall among learned candidates. Its baseline-relative gain was −0.000372, with a 95% block-bootstrap interval from −0.001362 to +0.000691 and Holm-adjusted p-value of 1.0. The baseline probability was 48.11%. The seeded independent Bernoulli reference at that probability had an expected threshold classification accuracy of 50.06% on the holdout class mix.

The lab also stores precision, recall, F1, calibration error, Wilson intervals, paired gains, and false discovery rates. CatBoost, LightGBM, and XGBoost were unavailable in this environment. The measured results provided no basis for training neural sequence models.

[Full benchmark result](backups/advanced-upgrade-20261125-183622/benchmark-result.json) · [scikit-learn calibration documentation](https://scikit-learn.org/stable/modules/calibration)

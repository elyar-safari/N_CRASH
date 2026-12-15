# N_CRASH Phase 2 experiment

Run `f09691e3a9254586b0e114532360fe16` · 2026-11-25T16:07:38.231175+00:00

**Statistically insignificant** on 13,578 rounds.

Dataset SHA-256 `ba69b647d2e1d64b5f5e7693c6e419f77df2ba799e76c0e5a7ac884b3f8e9392`

Configuration SHA-256 `9027ff8c397b844fcaab6e1bed0db75873a54618d21663f87a7edd4af70f4a5f`

| Evaluation | Brier gain | Holm p |
|---|---:|---:|
| Combined | -0.003254 | 1.0000 |
| Early holdout | -0.006081 | 1.0000 |
| Late holdout | -0.000425 | 1.0000 |
| Noisy features | -0.003303 | 1.0000 |
| Missing features | -0.007357 | 1.0000 |
| Replayed capture faults | -0.003345 | 1.0000 |

Holdout Brier 0.253063. Baseline 0.249809.

90% conformal interval coverage 89.7%. Mean multiplier width 9.24.

Adversarial validation AUC 0.9771.

Artifact SHA-256 `5f024e2735900c59fbc4e95ed42de7e161562edc04cc6e1bc2ccc767d3e22d40`.

SHAP and ablation describe model behavior on these data. Conformal coverage depends on exchangeability. Bayesian results depend on the stated priors.

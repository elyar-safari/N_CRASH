# Statistical findings

Sample size was 13,578 verified live multipliers. The observed ≥2× rate was 48.35%, with a 95% moving-block bootstrap interval of 47.55% to 49.21%. Binary threshold entropy was 0.9992 bits. Normalized order-three ordinal entropy was 0.9999. Ties occurred in about 1.36% of ordinal windows.

| Method | Effect | Raw p | Holm p |
|---|---:|---:|---:|
| Log multiplier autocorrelation, lag 1 | −0.00076 | 0.9293 | 1.000 |
| Ljung–Box, lags 1–10 | 5.731 | 0.8374 | 1.000 |
| Binary runs | −40.61 from expected | 0.4853 | 1.000 |
| Lag-one mutual information | 0.00068 bits | 0.6500 | 1.000 |
| Two-sample Kolmogorov–Smirnov, chronological halves | 0.01281 | 0.6329 | 1.000 |
| Anderson–Darling, chronological halves | −0.628 | 0.2500 | 1.000 |
| Distribution stability across four chronological blocks | 10.797 | 0.0129 | 0.219 |
| CUSUM change-point permutation | 1.019 | 0.1350 | 1.000 |
| Unit-root Monte Carlo on the final 4,096 rounds | −63.29 | 0.0025 | 0.045 |

The unit-root test rejected its specific random-walk null under the tested Gaussian reference. The dependency tests did not detect an exploitable lag or streak effect. The approximate 80%-power correlation size after family correction was 0.033. Smaller effects could be missed. The full report includes partial autocorrelations, rolling rates, and false discovery rate adjustments. Coverage gaps across sessions limit interpretation.

[Full benchmark result](backups/advanced-upgrade-20261125-183622/benchmark-result.json) · [SciPy on two-sample KS](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ks_2samp.html) · [SciPy on Anderson–Darling](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.anderson_ksamp.html)

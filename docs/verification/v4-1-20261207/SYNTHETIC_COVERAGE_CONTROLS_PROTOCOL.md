# Preregistered synthetic coverage controls

This study follows checkpoint 08e6cc7. It uses the existing split-conformal interval estimator and the fixed 8, 16, 32 and 64 round grid with 199 draws and seed 42 per length. It uses immutable synthetic development cohorts and the existing chronological split and purges. Each replicate fits once and reports every length and target. No parameter or reporting rule changes after observing results.

## Data-generating controls

Use 24 independently seeded replicates per control. In control order below, use Python Random seed 2026120700 plus 100 times the zero-based control index plus the zero-based replicate index. Each replicate has the 28-day disposable calendar fixture layout beginning 1 June 2025 with 80 candidate rounds per day. Each UTC day is a separate capture session. Generate multipliers as exp(2 + 0.25 Z + shift).

1. Exchangeable. Draw every Z independently from the standard normal and set shift to zero.
2. Stationary within-session dependence. Initialize each session with an independent standard normal Z. Within the session use Z[t] = 0.85 Z[t-1] + sqrt(1 - 0.85²) times a fresh standard normal. Set shift to zero.
3. Location shift. Draw independent Z and add 1.5 to log multipliers from zero-based day 23 onward. The retained training and calibration observations must precede the shift. The shift must affect at least 95% of retained holdout rows.

## Reference and acceptance

- Run each fixture through the actual Experiment Manager archive and Scientific Verification. Reconstruct partitions, point hits, sampled starts, and every grid bound using the existing scalar verifier. Record input and result identities and verify unchanged capture hash and frozen rows. Count the total number of completed and verified replicates. Require exactly 24 for every control.
- For exchangeable continuous scores with calibration size m and interval target p, exact marginal coverage is ceil((m + 1)p)/(m + 1) by a uniform test-score rank. Mean observed coverage for each target must differ from the exact reference by at most 0.025. Report sample SD and Monte Carlo standard error across fixture replicates.
- Report mean within-session lag-one Pearson correlation of log multipliers pooled in each replicate after retained-row selection. The mean for the exchangeable control must be within 0.10 of zero. The dependent control must be between 0.70 and 0.95. Report mean holdout coverage and variability for each target. Apply no directional coverage rule to this dependent control.
- Mean coverage after the location shift must be below 0.10 at both targets. Report the average shifted fraction and the mean coverage. This is a negative control for transporting pre-shift calibration into a changed distribution.
- Report mean percentile interval width, availability count and the frequency with which the interval contains the fitted interval's conditional coverage under the known marginal holdout law. Compute that coverage by subtracting two Normal CDF values, mixing pre-shift and shifted probabilities using the actual holdout composition for the shifted control. Report every length and target without selecting a length. Dependence and the noncircular resampling design can change these frequencies. Twenty-four replicates characterize the fixtures and do not establish nominal bootstrap validity on historical data.
- Retain the exclusive development cutoff and both prospective seals. Exercise no provider or production capture service.

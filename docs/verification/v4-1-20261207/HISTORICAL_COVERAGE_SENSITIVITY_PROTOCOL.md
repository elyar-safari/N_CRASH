# Preregistered block-length sensitivity study

Freeze this protocol before computing the sensitivity grid. The baseline is the V4.1 historical interval coverage implementation at `ef1eb8b`. This study uses the same development-only admission rules, strict receipt purges and frozen chronological splits. Both prospective cohorts stay sealed.

## Prespecified design

- Grid in registered order is 8, 16, 32 and 64 consecutive retained rounds. These powers of two span one factor of eight around the earlier 32-round engineering default.
- Use 199 draws and seed 42 for each grid point. Restart the seeded stream for each length and share its sampled starts between the two interval targets. The study makes no paired comparison across lengths.
- Fit the existing log-median conformal intervals once with the existing 80% and 90% targets. Score each holdout observation once. The partitions, fitted intervals, holdout identities and observed hit counts are common to the entire grid.
- Resample contiguous blocks within the same retained capture-session run. Use noncircular full-window starts, a truncated final block and the original rows for runs at or below the chosen block length. Preserve each run's original row count. Require four variable complete blocks for 95% percentile bounds, as in the baseline.
- Retain all four entries in order, including unavailable entries and constant resamples. Archive the availability reason, run structure, sampled-start digest, per-target covered-count digest and percentile bounds where supported. Treat the bounds as descriptive and conditional on the frozen fit. The design applies no length selection, ranking or confirmatory significance test.

## Disposable development fixtures and acceptance

Use the existing calendar fixture generator with 80 candidate rounds per day and either 14 or 28 days from 1 June 2025. For each daily index (i), use the deterministic multiplier `1.25 + 0.25 * ((i // 5) % 9) + 0.01 * (i % 3)`. Freeze both manifests through the existing development dataset API before scoring. The short fixture tests reporting of an unavailable 64-round entry. The longer fixture must support all four block calculations. No fixture outputs may change the grid, seed, draws or reporting rule.

Require the independent scalar reference to reconstruct the shared partitions, fitted intervals, coverage counts, per-length block starts, resampled hit counts and conditional bounds. Exact digests and counts must match. Continuous calculations use the existing (2 	imes 10^{-13}) absolute and relative tolerances. Reject resealed changes to the registered lengths, sampled starts, bounds or cohort identity even when deterministic replay is forced to agree. A separate boundary fixture must retain the established strict cutoff. Verify that the previous single-length archive still replays with its original result contract.

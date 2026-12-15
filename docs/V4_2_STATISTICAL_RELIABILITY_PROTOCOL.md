# V4.2 statistical reliability preregistration

This study starts from the accepted usability revision
`6038702010d777acf90ad30bc3c97913938bd2f6`. It preserves the prior Bayesian
null counts and the rejected calibration that detected zero of 768 planted
changes. The new reference is an offline sensitivity study of the existing
matched-block comparison. It changes no production detector or inference rule.

## Independent synthetic observations

Use PCG64 with seed sequence `[2026120813, stage, family, trial]`. Draw 256
reference and 256 comparison observations in each trial. Log-scale generators,
in their registered order, are:

1. Independent normal with mean 0.50 and standard deviation 0.30.
2. Independent exponential with scale 0.45.
3. Independent absolute Student t with 3 degrees of freedom, scaled by 0.30.
4. Independent reference and comparison realizations of a stationary
   Gaussian AR(1) with coefficient 0.80, mean 0.50 and marginal standard
   deviation 0.30. Each starts from its stationary law.
5. Independent normal with mean 0.50 and standard deviation 0.30, with
   probability 0.025 of a signed independent shock of magnitude 3 per draw.

Gaussian and contaminated Gaussian values below zero are mathematical
log-scale controls. Stage 0 contains 127 null windows per family. Stage 1
contains 96 fresh null windows and 96 fresh planted windows per family. The
planted trial indices are 96 through 191 of stage 1. Add 0.45 log units to
comparison indices 128 through 255 for those trials. Do not use historic or
sealed observations to choose settings or tune conclusions.

## Saved metrics and references

Compare the existing paired swap tests at block lengths 8 and 16, with 199
draws, exceedance threshold 3×, and test seed generated from
`[2026120813, stage, family, trial, block_length]`. Retain all effects,
raw and Holm-adjusted p-values, and marginal paired percentile intervals.
Use a family decision of minimum Holm p strictly below 0.05. Report null
false-positive rates and planted power with 95% Wilson intervals, separately
for each family and block length. Report marginal null coverage for the
zero changes in median log outcome and exceedance probability. Treat the KS
interval as a descriptive resampling summary.

As a separately labelled sensitivity reference, rank the observed minimum
Holm p against each stage 0 null family at the same block size. Take the
largest plus-one lower-tail rank p across these five references. Use 0.05
as the fixed rejection cutoff and report both held-out false-positive rates
and power. Record every result, including low power. Repeated selection of
windows and block sizes is outside the production three-endpoint Holm family.

On the first held-out null and planted trial of each family and block size,
independently reconstruct block membership, ECDF distances, statistic
values, resampling quantiles and Holm results with the existing scalar
scientific reference. Compute Wilson bounds with an independent score
formula. Also report accepted Bayesian, CUSUM and optional PELT alarm rates
under each held-out law. On planted trials report the share of online alarms
within 32 rounds following the known boundary and PELT localization within
32 rounds of it.

## Collection controls

Use independently seeded disposable raw capture fixtures with the existing
qualifier and snapshot builder. Use seed sequence `[2026120813, 2, 0, 0]`
for their common clean generator. Apply separately a deleted observation,
a timing interruption, disjoint capture sessions, an impossible receipt
timestamp and a duplicate with the same provider identity. Verify recorded
dispositions, eligible window counts and matched-block availability. The
duplicate can be reconciled before inference. The observed absence of a
round or a provider identifier jump supplies no estimate of how many
historical rounds were missing.

See [Winkler et al. on permutation exchangeability](https://pmc.ncbi.nlm.nih.gov/articles/PMC4010955/),
[Phipson and Smyth on sampled permutation p-values](https://pubmed.ncbi.nlm.nih.gov/21044043/),
and [Fearnhead and Rigaill on outliers in change-point detection](https://doi.org/10.1080/01621459.2017.1385466).

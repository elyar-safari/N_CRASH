# V4.3 incomplete-observation controls

This offline study uses synthetic data. The V4.3 acceptance and archived
historical comparison predate the study. Neither historical data nor sealed
prospective observations may select a control, tune a setting or enter the
synthetic evaluation. Keep every result and retain the existing detector,
cohort and continuity rules.

## Locked fixtures

Use PCG64 with seed sequence `[2026120828, stage, law, shifted, trial, stream]`.
Both windows contain 256 complete observations in two disjoint time ranges.
Each side has an independent realization. Separate stream 0 generates the
outcomes, stream 1 generates random masks, and stream 2 supplies the test seed.
The two log-excess laws are normal with mean -0.25 and scale 0.75, and
Student t with 3 degrees of freedom and the same location and scale. Clip
log-excess to [-8, 6], add 0.5 to the comparison realization before clipping
in the planted condition, and transform to `1 + exp(log_excess)`.

Stage 0 comprises 24 null pairs per law as reference controls. Stage 1
comprises 72 fresh trial pairs per law and condition. Use these masks, in
registered order, on each underlying pair:

1. Complete observation of both windows in one shared capture session.
2. Uniformly remove 32 observations per window without replacement.
3. Remove the same 32 randomly selected reference observations and the 32
   highest comparison outcomes. Break ties by original order.
4. Remove comparison indices 96 through 127 as a contiguous capture outage.
5. Trim the last 32 observations of both windows. The missing tail lies
   outside the retained observed spans.
6. Observe both full windows in incompatible capture sessions.

Assign increasing synthetic feed identities and nonoverlapping event times.
The missing mechanisms are known only for these fixtures. Freeze masks,
values and digests per trial. The same independent trial pair is deliberately
reused across its six masks for paired error comparisons. Separate fixture
seeds and input fingerprints by stage. No tuning follows stage 0.

## Analysis and verification

Compare empirical KS distance, median log multiplier difference and the
difference in frequencies strictly above 3×. Report signed and absolute
departure from each trial's complete-data descriptive result. For known
synthetic denominators, verify sharp bounds on the full-sample difference
above 3× by assigning all unobserved outcomes below or above threshold.
Historical missing denominators remain unknown.

Apply the existing same-session adjacency gate at block length 8. Apply the
existing minimum window size, pair count and coverage rules. An observed
discontinuity withholds conditional testing. Pre-register 199 sampled swaps,
the existing matched-block test and a strict 0.05 threshold on the minimum
Holm-adjusted p-value across the three original endpoints. Here the decision
is an offline null/power diagnostic under the synthetic assumptions, never
a production assessment. Report both how often the design is available and
its false-positive or detection rate when it is available. Use 95% Wilson
intervals across independent trials. Unavailable tests have no conditional
rate. Report marginal bootstrap coverage of zero for the two signed effects
under the null. KS resampling describes distance and has no zero-coverage
claim. Holm applies within each registered trial comparison. The audit does
not use the many masks and laws as a single family of significance tests.

Verify every descriptive result with scalar ECDF, median and count
calculations. For the first evaluation trial of each law and condition,
independently reconstruct pair membership, swap p-values, Holm results and
bootstrap quantiles wherever the design permits testing. Preserve all
negative Bayesian, CUSUM and PELT evidence from the prior audited studies.

# V4.2 retrospective detector validation protocol

Preregistered 8 December 2026 against engineering executable SHA-256
`14a6c95ef08125e46ffa393de67a91cea840c429baf1f5bcf0839219782203f6`.
The synthetic controls below use no captured or prospective outcomes. Preserve
all trial receipts, every tested setting, and results that withhold support.

## Locked design

Each trial has 256 fitting and 256 comparison observations. Use independent
NumPy PCG64 streams seeded by `SeedSequence([2026120807, stage, family, trial])`.
Stage 0 fits the empirical null with 255 independent trials per null family.
Stage 1 evaluates 192 fresh trials per registered family. Family order is
Gaussian, skewed exponential, heavy-tailed absolute Student t with 3 degrees of
freedom, stationary Gaussian AR(1) with coefficient 0.65, then their four
planted counterparts in the same order. Simulate the stationary AR(1) from its
stationary distribution with independent innovations before applying the
location and scale. Inputs are on the log-multiplier scale. Gaussian and
AR(1) are mathematical controls and allow negative log values. The skewed and
heavy-tailed controls generate nonnegative log values. The comparison
counterparts add 0.8 log units from index 128 onward. Reference inputs never
contain the planted shift.

Use the accepted V4.2 CUSUM, Bayesian run-length alarm, and PELT where available.
Fit reference mean and population variance only on the reference window.
The Bayesian guard scans index 61 onward, sums the first 12 run-length
weights, applies threshold 0.55, caps the run at 240 and uses a 60-round
cooldown. Save the maximum scan score and every alarm. Vary one assumption at
a time on all validation trials. The settings are hazard periods 120 and 480
with run cap held fixed, Gaussian prior effective weights 0.25 and 4, and
prior centers shifted by -0.5 and +0.5 reference standard deviations. The
legacy setting has hazard period 240, Gaussian prior weight 1 and reference
mean prior center. Independently reconstruct the accepted implementation and
the reference recurrence on the first eight validation trials in every family.

Evaluate an exploratory calibration correction separately from the detector
source. Calibrate the legacy maximum scan score against each stage 0 null
family using plus-one rank p-values and take their maximum as the conservative
reference across the registered families. Compute this for all stage 1 trials.
Treat it as a synthetic reference under the registered laws. Produce
95% Wilson intervals for any-window alarms and calibrated rejections under
each null. For each detector, report early alarms, detection within 32 rounds
of the planted boundary, total detection in the eligible post-change span,
and median delay among detections. PELT is retrospective, with the same
absolute 32-round localization tolerance on either side of the planted boundary.
Separately group each family's 192 validation windows into 24 consecutive
families of eight for unadjusted versus Holm-calibrated repeated testing.
Report interval denominators for all operating characteristics. A calibration
candidate is never promoted from this experiment. Report poor power and
uncertain generalization alongside false-positive uncertainty.

## Collection artifacts

Use separate disposable snapshots with one unshifted generator. Cover missing
observations, a long interruption, a disjoint capture session, impossible
receipt chronology, and duplicated provider observations. Reconstruct the
preprocessing decisions and test that each artifact is explicitly identified,
quarantined or deduplicated before inference. Retain both the raw fixture
evidence and the eligible snapshot identity. A post-quarantine comparison can
still be descriptive when the eligible stream looks continuous. Its capture
uncertainty remains documented. Contrast this with the independent planted
controls, which alter the generating distribution with complete chronology.

The protocol treats posterior short-run mass, tail behavior, detector alarms,
and adjusted comparison p-values as distinct quantities. Research conclusions
remain retrospective. Repeated historical selection and dependence across
windows are outside the guarantees of this synthetic reference.

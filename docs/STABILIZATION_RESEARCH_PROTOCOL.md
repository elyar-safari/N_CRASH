# Preregistered prospective offline research protocol

Registered for observations starting on or after 2026-11-28 00:00:00 Europe/Istanbul (2026-11-27 21:00:00 UTC). Do not inspect outcomes from those observations before the experiment plan and source revision are frozen. Record the SHA-256 of this document and the Git revision before admitting the first eligible evaluation round. The current older 56-formula / 2,873-round holdout is development history and cannot qualify as new evidence.

## Cohorts and isolation

- Development ends before the registration cutoff. Use only outcomes received before the current target cutoff to build its features. Allow training, validation and calibration splits only inside the development prefix. Apply the current independent reference checks and block malformed or conflicting evidence.
- Freeze definition ID/version, selected candidates (maximum 10), input feature versions, fitted parameters, training fingerprint, software revision, prediction cutoff rule and all planned metrics before opening either prospective cohort.
- Primary evaluation A is the first 5,000 eligible completed rounds after the cutoff. Replication B is the next 5,000 eligible rounds from later capture sessions, after the last receipt used for A. Acquisition can span several sessions. A capture session used in A cannot contribute to B. Retain reasons for exclusions. If either cohort lacks sufficient eligible observations or 20 threshold events of each class, report insufficient evidence. Do not extend a cohort based on performance.
- Use round identifiers, strict receipt and target-start times, nonoverlap, conflict detection and zero access to target values when generating predictions. Compare all candidates to each baseline on identical available pairs and separately report unavailable coverage. Require at least 90% prediction coverage in each prospective cohort. Keep B closed until A results and decisions are frozen. Do not refit or alter the candidate list from A.

## Fixed endpoints and inference

- Primary point metric is paired MAE difference relative to the frozen development median. Also report RMSE, signed bias, median absolute error and absolute-error coverage at ±0.05×, ±0.10×, ±0.20×, ±0.50× and ±1.00×, plus relative tolerance ±10%. Tolerance results are descriptive secondary outcomes.
- Primary probability metric, when a candidate emits probabilities, is paired Brier difference for the strict event multiplier >7× relative to the development Laplace-smoothed historical rate. Also report log loss, calibration and event counts. Use exact same-round alignment.
- Report both fixed baseline and the preregistered causal rolling baseline (last 32 eligible rounds and smoothed preceding event rate). An advantage claim requires directionally favorable paired results against both baselines in both cohorts.
- Use paired within-session moving-block bootstrap, block length 32, 9,999 draws, seed 20261127. Do not cross a capture-session boundary; a short session is a single block. Report percentile 95% intervals and a one-sided centered-bootstrap p-value. Use Holm over all frozen candidate × primary endpoint × baseline hypotheses within each cohort. Require Holm-adjusted p < 0.05 and a strictly favorable 95% gain interval for the claim on both A and B. No secondary outcome can substitute.
- Use 200 IID heavy-tail controls generated independently with seed sequence 20261128, and a planted lag control independent of the prospective archive. Run the same candidate selection/evaluation rules on controls. Report false positives and documented numerical failures. Withhold claims if negative controls reveal a leak or the planted control fails.

Publish metrics, matching counts, input and cohort fingerprints, exclusions, code revision, and any protocol deviations before drawing conclusions. Real provider observations must be authorized and observational. There is no wagering action in this protocol.

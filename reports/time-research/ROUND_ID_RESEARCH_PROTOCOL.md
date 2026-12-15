# Round ID research protocol

## Scope and timing

Use the existing immutable development dataset a6e3a617c1e885f262196c0ad938c328fa6a14d46a3a4b06517d0b19505fc3b0. Read both databases in read-only mode. Require the exclusive 28 November 2026 00:00 Europe/Istanbul cutoff for starts, crashes and outcome receipts. Prospective cohorts and later descriptive capture are outside the study.

Use game-feed IDs exactly as stored. Only incoming linked receipts for the same session and ID establish availability. The primary timing cohort requires a verified OnStage receipt strictly before the actual start, no more than 20 seconds earlier. The separately labeled start-arrival cohort may also use an exact OnStart receipt on or after the provider start and strictly before the crash. Joined outcomes remain unavailable to features. A pre-start result cannot be inferred from the start-arrival study. Same-session history is limited to verified results strictly received before the current feature clock and within the previous 60 seconds. Previous ID gap uses the previous retained ID in the same session only if its ID receipt is earlier than the current feature clock.

## Fixed partitions and features

Use Istanbul dates before 24 November for training, 24–25 November for validation and 26–27 November for test. Purge training and validation outcomes released at or after the next date boundary. Freeze all choices before reading outcome summaries. Assess whether both test dates support any claimed improvement. A previously archived development snapshot is a holdout for this experiment and does not constitute newly collected independent confirmation.

Fixed exclusive outcome bins are below 1.20×, 1.20–<1.50×, 1.50–<2.00×, 2.00–<5.00×, 5.00–<10.00× and at least 10.00×. Use at least 200, 100 and 200 eligible rows in train, validation and test respectively, at least three training examples in each class, and at least four held-out blocks. Withhold model conclusions for a timing cohort that fails these rules.

Fit identical multinomial L2 logistic and log-multiplier ridge models for the contextual baseline, ID-only, and combined feature sets. Report an additional fixed frequency and median baseline trained on the training partition. Context includes cyclic Istanbul time and weekday, count of recent receipts, time since last eligible receipt, and recent log-score levels. ID inputs use the original numeric value, length, left-to-right digit positions, suffix, fixed range, and prior ID gap. Include a last-digit by six-hour interaction in the combined fit. Fit all imputation, scaling and encoding using training rows only. Pick logistic C from 0.01, 0.1 and 1 by validation log loss, and ridge penalty from 1, 10 and 100 by validation log MAE. Retain training-only fits after selection.

## Scoring and inference

On held-out rows report multiclass log loss and Brier score, threshold log loss and Brier score, reliability bins, raw and log multiplier MAE, sample counts, coverage, and fixed-partition input fingerprints. Primary improvements in multiclass log loss compare ID-only against the fixed baseline and combined against the contextual baseline in both timing cohorts. Use nonoverlapping blocks of up to 32 scored rows within an Istanbul date and capture session. Use 999 deterministic paired block resamples for percentile intervals and 999 block sign flips for two-sided null tests. Apply Holm across estimable primary comparisons. A primary pre-start signal requires a positive interval, adjusted p below 0.05 and positive log-loss differences on both test dates. Independent data are still required before formula eligibility or live use.

Run separate discovery and held-out association families for individual digits, prefixes, suffixes, ranges, fixed groups of 32 observed rows, gaps, and joint suffix with six-hour period. The class table discrepancy uses 999 circular-shift permutations within a capture session and Istanbul date. Apply Holm across both families. The shifts assume within-segment rotation invariance under the null and do not remove all collection confounding. Summarize the association of adjacent within-session ID gaps with score changes on the log scale using the same null procedure. Do not interpret an association or a joint grouping as a provider mechanism.

Preserve descriptive and negative results. Report generator and global ID scope as unknown unless direct documentation establishes them. Send aggregate-only AI requests exclusively through the existing preview and explicit approval flow. Formula Laboratory remains gated on independent validation.


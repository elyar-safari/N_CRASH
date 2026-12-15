# Round ID Research Report

## Conclusion

**INSUFFICIENT DATA** for a pre-start predictive claim. All 5,312 verified pre-start observations fell in the reserved test dates for this experiment. The earlier training and validation dates had zero verified pre-start IDs.

The separate start-arrival experiment had enough data to run. On its 5,381 held-out rounds, both ID-based models produced worse log loss than their matched baselines. The preregistered association family produced no Holm-adjusted detection. These results do not establish that the ID is irrelevant in every setting. They provide no basis for adding ID features to live prediction or promoting them in Formula Laboratory.

## Source and format

The Chrome extension and CDP capture pass incoming round events to the existing feed parser. The numeric game-feed field l is stored as feed-N without generating a new numeric value. The rounds table keys observations by capture session and original Round ID. Round History displays the original stored string. The existing forecast pipeline uses the ID to associate a stage with its target round. This study left the forecast pipeline, capture parser, database schema and formula registry untouched.

IDs can appear before the round through a linked OnStage announcement. OnStart can expose the ID once the round starts. OnCrash and registration history expose IDs with outcomes and cannot establish pre-outcome availability. The study required the collector receipt to be available at the stated time, since a provider timestamp alone does not prove what the collector had seen.

The provider’s public help page mentions Round ID as a field in its history. The reviewed material does not document the ID-generation algorithm, its global namespace or any multiplier relationship. [Provider public Crash help](https://sy.1xbet.com/en/games/crash)

## Observed ID structure

| Measurement | Result |
|---|---:|
| Raw scoped rows | 22,101 |
| Qualified development rounds | 19,390 |
| Excluded for missing provider timestamps | 2,598 |
| Excluded for missing completion | 113 |
| Raw scoped rows with missing, malformed or alphanumeric IDs | 0 |
| IDs repeated across capture sessions | 10 |
| IDs appearing on multiple recorded start dates | 0 |
| Numeric ID range | 51,819,558–53,253,597 |
| Numeric ID length | 8 digits in all qualified rounds |
| Consecutive pairs within an Istanbul day and capture session | 19,334 |
| Unit increments / larger increases / decreases | 0 / 19,330 / 4 |
| Median positive increment | 33 |
| Observed date boundaries / ID decreases across them | 8 / 0 |
| Observed session boundaries / ID decreases across them | 50 / 0 |
| Spearman correlation of positive ID gaps with elapsed start time | 0.0273 |

The IDs generally increased, with occasional reversals and a weak relationship between the size of an increase and elapsed clock time. The observations do not establish daily or session resets, a timestamp encoding, an ID generator, or a verified count of missing rounds. The last-digit frequencies ranged from 1,879 to 2,034.

## Associations with scores

The fixed bands were below 1.20×, 1.20–<1.50×, 1.50–<2×, 2–<5×, 5–<10× and ≥10×. Counts were 3,706 / 3,093 / 3,219 / 5,621 / 1,854 / 1,897. The preregistered family evaluated digit positions, prefixes, suffixes, ID ranges, groups of consecutive observations, ID gaps, gap versus score change, and the joint suffix/time-of-day grouping. The smallest raw held-out p-value was 0.030 for digit position 7. Its Holm-adjusted p-value was 0.960. No tested association passed the adjusted threshold.

Circular shifts preserve the values and within-segment order apart from the wrap. The null test assumes rotation invariance within each session-date segment. Collection differences, nonstationarity, limited positive observations and weak effects may remain. The joint grouping does not isolate an interaction mechanism.

## Chronological predictive experiment

The frozen development dataset was held read-only. The study trained through November 23, selected regularization on November 24–25, and scored November 26–27. Inputs used only earlier verified receipts. The cutoff at **28 November 2026 00:00 Istanbul** stayed exclusive. This held-out period is separate for this experiment and comes from a previously available archive. It is not independently collected prospective evidence.

| Timing cohort | Train | Validation | Held out |
|---|---:|---:|---:|
| Verified pre-start ID | 0 | 0 | 5,312 |
| Verified pre-outcome ID, including start arrival | 9,823 | 3,572 | 5,381 |

The full snapshot contained 5,312 verified pre-start receipts, 13,464 additional start-arrival receipts before the outcome and 614 rounds without either qualified receipt. The start-arrival model comparison is conditional on an ID having arrived before the crash. The distribution of arrival phases differs between training and test, and the matched baselines share this eligibility filter.

| Model | Held-out log loss | Multiclass Brier | Score MAE | Log-score MAE |
|---|---:|---:|---:|---:|
| Fixed frequency and median | 1.724333 | 0.809974 | 2.781576 | 0.656980 |
| Context without IDs | 1.757537 | 0.823353 | 2.838859 | 0.681930 |
| ID only | 1.735713 | 0.814141 | 2.909046 | 0.708164 |
| Context plus IDs | 1.789690 | 0.838757 | 2.796249 | 0.665112 |

Lower is better. The primary differences use baseline loss minus candidate loss. ID-only versus fixed was **−0.011380** (95% block interval −0.014601 to −0.008079). Combined versus contextual was **−0.032153** (95% block interval −0.036956 to −0.027128). Both adjusted paired sign-flip p-values were 0.002, in the direction of worse log loss. Both held-out days agreed on the direction. The combined point model reduced error relative to the contextual point model while the simpler fixed point baseline had lower error than either. This does not establish a probability advantage. Per-threshold scores, calibration bins, daily effects, fingerprints and selection settings are retained in the JSON results. Scoring follows the usual log loss and Brier interpretations, and reliability bins separately show calibration. [Scikit-learn calibration reference](https://scikit-learn.org/stable/modules/calibration.html)

## Use and verification

Open **Mathematics → Advanced → Round ID Research** and select **Run fixed experiment**. The tabs show structure, digit distributions, associations, sequence patterns, cross-date summaries, model results, held-out evidence and filterable original observations. The filters apply to the record table. The preregistered partitions and inference remain fixed.

**Prepare Codex aggregate preview** attaches the digest-bound scalar report summary to the existing approval flow. Its preview includes sample sizes, scores, uncertainty and limitations. It excludes individual Round IDs, raw rows, source files and capture timestamps. No provider request was submitted. AI commentary remains unverified, and Formula Laboratory eligibility requires independent validation.

The implementation lives in n_crash/round_id_research.py and n_crash/studio/v4_round_id_research.py, with routing and opt-in review integration in the existing desktop and AI modules. No database migration or Windows executable rebuild was required. The [frozen protocol](reports/time-research/ROUND_ID_RESEARCH_PROTOCOL.md), [complete numerical results](reports/time-research/ROUND_ID_RESEARCH_RESULTS.json) and [native Windows research screenshot](reports/time-research/34-round-id-research-windows.png) accompany this report.


## Reproducibility

A fresh read-only replay produced the same canonical result digest over all 19,390 observations.

```text
4e73ca23b023bc7cb6267b228f97f5207947a48f233862c159bcc6476c81207c
```

The focused acceptance run passed 13 Python tests, including original ID parsing, cross-date duplicate counting, daily and session boundaries, causal receipt ordering, scoring against independent references, reproducible resampling, approval tamper rejection, real-data Explorer queries, and existing desktop route and capture recovery checks. Native Windows also completed the study and opened the aggregate-only preview with the approval box clear. The [preregistered protocol](reports/time-research/ROUND_ID_RESEARCH_PROTOCOL.md) retains its original bytes and SHA-256.

The full Windows and data suite finished with 905 passes. Its 13 skipped opt-in browser cases passed in the separate 26-test capture run. The companion suite had 41 passes and one isolated settings skip. All seven Chrome extension JavaScript tests passed. See the [Round Explorer acceptance report](reports/time-research/ROUND_EXPLORER_REPORT.md) for the shared regression evidence.

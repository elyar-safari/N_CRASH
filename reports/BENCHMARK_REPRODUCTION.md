# Benchmark reproduction

November 26, 2026

## Archived HMM experiment

The replay reproduced the CPU HMM and historical-frequency Brier scores to the precision printed in the earlier run. An independent forward filter matched the current implementation’s validation and holdout probabilities to a maximum absolute difference of `1.67e-16`. This is a reproduction on the original data. A later, disjoint evaluation period would provide new evidence about predictive capability.

- The read-only original was `backups/implementation-audit-20261125-200904/capture.sqlite3`. The experiment used a copy. The cohort SHA-256 was `bd40c79a597011c0148bfb4add37fc4802cb7f9d6f5ff1cabc2266a2ad9ea49d`. The earlier benchmark evidence contains counts and scores and omits the cohort hash. The reproduction used the original archive and a fixed cutoff of 2026-11-26 00:00 UTC, which was after the last archived receipt.
- The target was reaching **2×**. Baseline probability was 0.4811446911, the Laplace-smoothed training frequency. HMM configuration used `hmmlearn 0.3.3` on CPU, two hidden states, binary emissions, 30 maximum iterations, tolerance 0.001, start/transition/emission priors 1.1, scaling, seed 42, 16 prior rounds and a 60-second sequence break. The training data formed 11 sequences. The original and reproduced CPU runs used all default candidates plus the same four sequence networks. The archived GPU run also executed the HMM on CPU.

| Partition | Rows | Inclusive zero-based indices | First start (UTC) | Last start (UTC) | Removed at boundary |
|---|---:|---|---|---|---:|
| Train | 7,476 | 0–7,475 | Nov 19 17:02:36.199 | Nov 23 06:55:25.057 | 0 |
| Validation | 2,039 | 7,476–9,514 | Nov 23 06:55:56.058 | Nov 23 17:16:01.791 | 0 |
| Calibration | 1,631 | 9,515–11,145 | Nov 23 17:16:13.950 | Nov 24 01:26:08.692 | 0 |
| Holdout | 2,447 | 11,146–13,592 | Nov 24 01:26:24.585 | Nov 25 16:36:21.912 | 0 |

The chronological split is 55/15/12/18. Model selection on the second half of validation began at index 8,495 and selected HMM. HMM parameters were fitted on training observations alone. The holdout forecast was one step ahead. Each prediction could condition on earlier outcomes in the same sequence if their receipts preceded the current start. Holdout outcomes never updated the HMM parameters.

## Paired inference

| Measurement | Result |
|---|---:|
| Historical frequency holdout Brier | 0.24980843361291766 |
| HMM holdout Brier | 0.2495112723123848 |
| Mean paired Brier improvement | +0.0002971613 |
| Registered 95% moving-block bootstrap interval, width 13, 600 draws | [−0.0000840060, +0.0006926930] |
| One-sided block sign-flip p, 1,999 draws | 0.0765 |
| Holm p over 14 tested comparisons | 1.0000 |
| Benjamini–Hochberg adjusted p over the same 14 comparisons | 1.0000 |

Paired improvement is baseline squared error minus HMM squared error for each of the same 2,447 outcomes. The independent random reference was scored and excluded from the correction family, matching the original calculation. The independent replay also recalculated the Holm and Benjamini–Hochberg adjustments from the complete family.

An independent 9,999-draw circular block sensitivity analysis gave these unadjusted 95% intervals.

| Block length | Lower | Upper |
|---:|---:|---:|
| 1 | −0.000058020 | +0.000657717 |
| 7 | −0.000087348 | +0.000713160 |
| 13 | −0.000069299 | +0.000737360 |
| 26 | −0.000013594 | +0.000694978 |
| 52 | +0.000017668 | +0.000673290 |

Across seeds 0, 1, 7, 17, 42, 43, 99 and 2026, paired gain ranged from **−0.0001235904 to +0.0003391003**. Five gains were positive and three negative. The smallest exploratory seed-adjusted Holm p was **0.116**. Several fits hit the 30-iteration limit. These seeds reuse the same outcomes. The width-52 interval is sensitive to block length, and the registered and multiplicity-adjusted results support a conclusion of **no demonstrated predictive advantage**. The small observed gain is consistent with sampling variation. This test says nothing about forecasting an exact multiplier.

[Archived outputs](../build/sequence-verification/benchmark.json) · [Reproduction source](../scripts/reproduce_hmm_audit.py) · [Reproduction terminal output](../build/independent-audit/hmm.txt) · [JSON with all seed results](../build/independent-audit/hmm.json) · [Paired holdout arrays](../build/independent-audit/hmm.npz)

## Million-round workload

The scale probe created **1,000,001 synthetic outcomes** in one SQLite session tagged `recorded` to exercise the existing reader. Multipliers were `1 + Exponential(scale=1.5)` with RNG seed 2026. Starts were spaced ten seconds apart, outcomes arrived at the synthetic crash time, and the test supplied no WebSocket traffic. It bulk-inserted SQLite rows, loaded an indexed range of 10,000, and ran the full default CPU research pipeline with a two-thread numerical limit and **180,001** holdout rows. The benchmark fitted logistic regression, random forest and extra trees and scored baselines, ensembles, calibrators and an independent random reference. Optional trees, neural networks, CUDA at this scale, and live ingestion were outside the workload.

| Measurement | Previous | Reproduction |
|---|---:|---:|
| Synthetic rows inserted | 1,000,001 | 1,000,001 |
| SQLite size | 313.27 MiB | 313.27 MiB |
| Bulk insert | 9.77 s | 9.03 s |
| Indexed 10,000-row load | 0.0479 s | 0.0432 s |
| Full default CPU benchmark | 135.97 s | 118.66 s |
| Peak process RSS sampled every 0.2 s | 940.11 MiB | 938.96 MiB |

RSS is specific to this process and sampling interval. The indexed load times are observed runs without a controlled cold-cache protocol. The archive used for HMM reproduction contained 14,283 stored rounds, of which 13,593 were eligible. [Scale workload source](../build/independent-audit/million_probe.py) · [Reproduction terminal output](../build/independent-audit/million.txt) · [Raw timings](../build/independent-audit/million.json)

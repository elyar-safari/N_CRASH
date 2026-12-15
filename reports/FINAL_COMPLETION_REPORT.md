# N_CRASH completion report

November 26, 2026

**94.92% verified** across 177 applicable requirements. Independent review retained 168 verified entries, left six previously unresolved entries open, and moved three additional entries to partial based on the evidence. [JSON matrix](FEATURE_VERIFICATION_MATRIX.json) · [CSV matrix](FEATURE_VERIFICATION_MATRIX.csv)

| Status | Previous | Current |
|---|---:|---:|
| Verified | 171 | 168 |
| Partial | 4 | 7 |
| Blocked | 2 | 2 |
| **All applicable** | **177** | **177** |

The final rerun passed 79 Python tests and 4 JavaScript tests. Python line and branch coverage was 81.47% combined. Earlier attempts and the Windows loopback response issue are preserved in the independent audit.

## What was established

- **Package and source.** All 38 embedded application Python modules matched the current source. The supplied Windows package passed an isolated CUDA run and preserved all 14,283 rounds in the copied archive. [Executable verification](EXECUTABLE_VERIFICATION.md)
- **Live collection.** Local Chrome and Edge fixture collection passed. Fresh public Chrome sessions saw zero frames and zero rounds on both routes. Headed Chrome showed a not-found page despite HTTP 200. Current live reliability remains open. [Live collection diagnostics](LIVE_COLLECTION_DIAGNOSTICS.md)
- **Leakage.** The standalone full-row reference verified all 13,593 eligible archived feature rows and caught four direct leak injections that the released sampled detector accepted. In the fitted predictive paths tested, holdout poisoning changed measured scores while the fit, feature-selection, calibration and tuning inputs stayed isolated. [Leakage stress tests](LEAKAGE_STRESS_TEST_REPORT.md)
- **Predictive evidence.** At the 2× threshold, the baseline was 0.249808 Brier and the HMM was 0.249511. The paired gain was +0.000297. The registered 95% interval included zero and the Holm-adjusted p value was 1.000. No predictive advantage was demonstrated. The million-round result measures a synthetic SQLite/default CPU workload. [Benchmark reproduction](BENCHMARK_REPRODUCTION.md)
- **Provider fairness and lifecycle.** Local SHA-256 and HMAC-SHA-256 tests matched published vectors. Provider-specific nonce rules, multiplier derivation, authenticated proof history, and betting and settlement phase mappings remain unresolved. [Remaining requirements](REMAINING_BLOCKERS.md)

[Full independent audit](FINAL_INDEPENDENT_AUDIT.md) · [Python terminal output](../build/independent-audit/pytest.txt) · [JavaScript terminal output](../build/independent-audit/node.txt)

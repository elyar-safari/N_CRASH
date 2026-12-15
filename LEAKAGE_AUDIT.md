# Leakage and provenance audit

The independent module `n_crash/leakage.py` checks row chronology, distinct IDs, partition overlap, feature availability and provenance, outcome purge, and declared fitting inputs. The audit passed on the captured-data benchmark.

- The default loader admits live feed rounds with supported timing and a linked incoming result event for the same numeric round ID and multiplier. Outcome availability is the later of the reported crash and the stored UTC receipt.
- Historical features require a prior result whose availability strictly precedes the evaluated round start. Session and gap limits constrain recent-history features. Calendar features derive from the forecast cutoff.
- Missing historical inputs remain missing until training preprocessing. Estimators and imputers use training rows. The ensemble fits on an early validation block before scoring a later block for selection. Calibration has its own later partition. Holdout outcomes are used for scoring and drift reporting after fitting.
- Tests inject a result arriving at the cutoff and duplicated rows across partitions. The feature computation excludes the late value and the audit rejects contaminated inputs.
- SQLite triggers reject result updates and deletes. Loading a saved run verifies its digest. The digest covers the experiment ID, UTC creation time, dataset fingerprint, cutoff, model version, configuration, and results.

The registry and auditor apply to the built-in feature code and declared fit inputs. A new estimator or feature adapter needs source review as well as timestamps. Digest checks provide local integrity evidence. An administrator who can rewrite the database and recompute digests can bypass that evidence.

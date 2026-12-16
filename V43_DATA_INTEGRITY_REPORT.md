# N_CRASH V4.3 data integrity

## 2026-12-16 · disposition at `eb1f678b73adede9a07fac1b353327ae7690f585`

The current source implements schema **15**. The confirmed 47 and 48 repeated groups each contain separate start-only and crash-and-score rows. Zero groups contained a row with a complete lifecycle. The source now exposes known occurrences through `capture_rounds` while retaining legacy research readers and frozen archives. The live follow-up observed the existing installed schema 13 capture without modifying it. [Corrected event evidence](V43_DATA_INTEGRITY_REPAIR_REPORT.md) · [Reader mapping](V43_LEGACY_COMPATIBILITY_MATRIX.md)

## Historical audit · original interpretation and source-stage results

The stages below retain their original evidence and wording. The quoted interpretation is superseded by the raw-event audit.

> The follow-up raw-event audit corrected the group-level interpretation below. Each repeated ID has a start-only row and a crash-and-score row in different sessions. See [V4.3 data integrity repair](V43_DATA_INTEGRITY_REPAIR_REPORT.md). This file retains the earlier audit for comparison.

## Baseline and read-only evidence

Work began from clean, fetched `main` at `93a0caea888eb247b818d54471ef5af1cc2e3dee`. The earlier [engineering audit](COMPLETE_PROJECT_GAP_AUDIT.md) found 47 repeated provider IDs among crash-labeled projections. A new SQLite snapshot read used a `mode=ro` connection, `PRAGMA query_only=ON` and one read transaction per database. Both databases were still schema 13. These are aggregate data-integrity counts. Individual values and event bodies were excluded from the audit output.

| Read-only database | Crash-labeled rows | Distinct provider IDs | Repeated groups | Groups with conflicting non-null starts, stops or scores |
| --- | ---: | ---: | ---: | ---: |
| Preserved Desktop N_crash | 81,026 | 80,979 | 47 | 0 |
| Active Desktop crash_V4 | 81,158 | 81,110 | 48 | 0 |

Every repeated group in these snapshots contained two rows in separate capture sessions. Exactly one row in each group had a start, crash and score. The other had none of those fields. The crash-result label is set during the start projection too. This explains why the crash-labeled screen found repeated IDs and why neither snapshot proves a repeated completed round in those groups. A historical ID match carries insufficient evidence to score a prediction.

The aggregate was calculated from the legacy `rounds` table using the following SQL.

```sql
SELECT count(*) AS rows, count(DISTINCT round_id) AS providers
FROM rounds
WHERE evidence='Game feed crash result' AND round_id GLOB 'feed-[0-9]*';

WITH groups AS (
  SELECT round_id, count(*) AS n, count(DISTINCT session_id) AS sessions,
         count(started) AS starts, count(crashed) AS crashes, count(multiplier) AS scored,
         count(DISTINCT started) AS distinct_starts,
         count(DISTINCT crashed) AS distinct_crashes,
         count(DISTINCT multiplier) AS distinct_scores
  FROM rounds
  WHERE evidence='Game feed crash result' AND round_id GLOB 'feed-[0-9]*'
  GROUP BY round_id HAVING count(*) > 1
)
SELECT n, sessions, starts, crashes, scored, distinct_starts, distinct_crashes,
       distinct_scores, count(*) AS groups
FROM groups GROUP BY 1,2,3,4,5,6,7,8;
```

## Verified changes

- `round_occurrences` retains the original numeric provider ID, the existing display ID, the capture session, WebSocket identity, first raw message and original provider start/crash milliseconds. Its ID is derived from capture provenance and stays stable as new phases arrive.
- `round_occurrence_evidence` keeps the raw-message reference, phase, original provider time and score for accepted, duplicate, untimed or quarantined events. Collector receipt time remains separate.
- A later explicit provider start or stage after a completed occurrence can establish a distinct occurrence for the same ID on the same socket. A different session or socket starts a separate evidence chain. Exact completed start, crash and score can identify a duplicate across chains. Contradictions with the same provider start are quarantined. An unresolved registration-history result cannot serve as crash proof for scoring.
- Chrome and the separate-browser CDP collector both use the occurrence projection for incoming lifecycle events. The existing historical tables retain their keys and records.

## Remaining limits

Historical schema 13 data remains unclassified in the new ledger. Existing retrospective views still use the legacy projection and its historical qualification rules. In particular, the legacy table has one slot per session and provider ID. A second same-session occurrence is retained in the new ledger, and it still needs dedicated presentation in those older views. The exploratory live history conservatively excludes a provider ID when conflicting capture evidence invalidates an input. Reused-ID projection limits do not change the identity of a prediction or its score receipt. No provider semantics or capture completeness were inferred from identifier gaps.

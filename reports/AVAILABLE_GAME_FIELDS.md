# Available game fields

| Source | Retained or derived fields | Availability and limitations |
|---|---|---|
| Registration history | `fs` entries with round identifier `l` and multiplier `f` | Snapshot receipt records when the history was delivered. Individual historical start times may be missing |
| Stage event | `l`, supported `ts`, session, source message, receipt time | A supported local pre-start marker after matching the session and verifying that receipt preceded the reported start. The provider's internal betting state is unconfirmed |
| Start event | `l`, supported `ts`, capture receipt | Establishes a reported start for the matched round |
| Crash event | `l`, supported `ts`, finite multiplier `f`, capture receipt | The actual multiplier first becomes eligible after a verified crash and receipt |
| Collector | Session, connection, sequence, local UTC receive time and available delivery telemetry | Reveals recorded boundaries and some transport gaps |
| Derived inputs | Istanbul clock features, receipt-qualified lags and rolling statistics | Computed from the available cohort for each cutoff |

The 27 November inventory found 3,915 materialized stage records with a provider timestamp. Independent validation matched 3,760 stage receipts to verified results in its earlier frozen cohort. Retained target counts, stage-row counts, and matched sample counts represent different populations.

Provider generation logic, private server state, reliable unobserved round counts, and pre-start crash values remain unavailable in this evidence. Additional provider-specific meanings require independent documentation or observation.

[Field projection](../n_crash/feed_rounds.py) · [Matched announcement checks](../n_crash/round_context.py)

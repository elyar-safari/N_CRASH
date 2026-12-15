# Betting Activity protocol evidence

The reviewed source is the verified 3 December capture backup, queried read-only with the exclusive development cutoff `2026-11-27T21:00:00.000000+00:00`. The saved aggregate report records the exact cutoff and an input fingerprint. [Protocol measurements](protocol-evidence.json) · [Previously verified backup](../v4-closure-candidate-20261203/fresh-backup-verified.json).

| Stored target | Events | First argument objects | Valid `l` | Valid `ts` | Numeric `f` |
| --- | ---: | ---: | ---: | ---: | ---: |
| `OnBets` | 154,013 | 154,013 | 0 | 0 | 0 |
| `OnProfits` | 123,400 | 0 | 0 | 0 | 0 |
| `OnTops` | 10,287 | 0 | 0 | 0 | 0 |
| `OnStage` | 19,515 | 19,501 | 19,501 | 19,501 | 0 |
| `OnStart` | 19,506 | 19,505 | 19,505 | 19,505 | 0 |
| `OnCrash` | 19,526 | 19,526 | 19,526 | 19,526 | 19,526 |
| `OnRegistration` | 261 | 259 | 0 | 0 | 0 |

The current extension and desktop relay project `OnBets` to bounded numeric `n` and `bid`. The reviewed records each retained both signals. The capture has no `OnBets` values for `l`, `q`, `ts`, `currency` or `currencyCode`. `OnProfits` and `OnTops` are metadata-only in this archive. Phase and completion fields have a separate validated route through the round tracker. A preceding stage on the same connection provides context, and frame-level storage can contain multiple invocations. Neither establishes an `OnBets` round association. [Chrome projection](../../../chrome_extension/telemetry.mjs) · [Desktop relay](../../../n_crash/tab_capture.py) · [Round normalization](../../../n_crash/feed_rounds.py).

The query found 133,971 adjacent numeric pairs in the same stage context without equal pairs or decreases in either signal. A monotonic sequence is compatible with cumulative data, but the archive supplies no reset rule, accounting definition, unit, observation clock, population or source confirmation. It does not establish the update contract. SignalR documents transport and invocation framing while leaving application arguments to their application. The acquisition path requires independent provider-level evidence before any numerical interpretation. [SignalR Hub Protocol](https://github.com/dotnet/aspnetcore/blob/main/src/SignalR/docs/specs/HubProtocol.md) · [Adjacent pair counts](protocol-evidence.json).

Ingress deduplicates the same capture session, connection and sequence. The report accounts for each stored message ID and parsed ordinal once. Distinct receipts with equal values remain evidence of repeated values. No sums, inferred stake sizes or promotion to round features are computed from these fields.

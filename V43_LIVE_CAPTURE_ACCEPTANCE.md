# N_CRASH V4.3 live Chrome acceptance

## 2026-12-16 · observed live feed

The running `crash_V4_Standalone.exe` and its schema 13 database were the observation target. Windows showed the regular Chrome process using its default data directory without headless, automation, or remote-debugging flags. The same capture session had a paired Chrome relay heartbeat and a verified tab attachment in its existing log. This identifies the active regular Chrome capture path. The specific Chrome profile name and the loaded extension's exact bytes were outside the observation. No synthetic events were injected. SQLite was opened with `mode=ro` and `query_only`. The browser tab, application, authentication and production capture settings were left in place. [Installed identity](V43_SOURCE_AND_PACKAGE_IDENTITY.md)

| Check | Observed evidence | Status |
| --- | --- | --- |
| Regular live lifecycle in the installed app | 156.841 seconds, from 11:44:15.553 to 11:46:52.394 UTC. One authenticated relay session and one observed connection. The window contained 11 `OnStage`, 10 `OnStart` and 11 `OnCrash` events. | VERIFIED |
| Completed rounds, original IDs, event times and scores | Ten consecutive complete lifecycles had an original provider ID, start, crash and final multiplier that matched the stored round projection. Every crash had its linked event. | VERIFIED |
| Collector receipt times | The separate crash receipt was observed on each of the 11 crash messages. Receipt followed the provider crash timestamp by 397.249–1,075.020 ms. These are timestamp differences across the two clocks. | VERIFIED |
| Registration history | At 11:15:09.279 UTC on the same live connection, an actual `OnRegistration` carried ten valid scores with ten SQLite round links and ten matching original projection scores. The observation window itself contained zero fresh registrations. | VERIFIED |
| Recorded gaps and boundary phases | 208 stored sequence positions spanned 2,524–2,731 with zero internal holes. No duplicate lifecycle events or session application errors were recorded inside the window. An opening crash had its stage and start before the window. A closing stage had its start and crash after the window. A prior relay interruption was logged before this observation. | VERIFIED |
| Fresh registration and lifecycle on the schema 15 candidate in regular Chrome | Previous acceptance paired Chrome and replayed a queued round against this executable in an intercepted fixture. A coordinated live run on the candidate still requires an isolated pairing and capture window. | BLOCKED |

The aggregate receipt is `live-capture-aggregate.json`. The local restricted receipt `live-round-receipt.json` holds the original round IDs and verified timestamps. Neither receipt contains raw payloads or account fields. The sequence check covers events the collector assigned positions to. Provider-side events that never reached the collector remain unknown.

## Procedure for the candidate

1. Record the local hashes of the candidate executable and its extension. Keep the installed app and production database in place. Launch the candidate with an isolated data directory and either a fresh database or an approved SQLite backup copy. [Candidate launch](V43_SOURCE_AND_PACKAGE_IDENTITY.md)
2. Agree an interruption window before switching the regular Chrome profile. Use a separate candidate extension enrollment and keep the installed extension's existing storage. Suspend the original capture during the test so only one extension attaches to the game tab. Resume the prior capture and confirm its pairing after the candidate closes.
3. In the candidate open **Dashboard → Browser controls → Start Chrome capture**. Approve the temporary pairing from the candidate extension on the normal user-authorized game tab. Confirm the relay shows a signed heartbeat and a verified tab attachment. Observe a normal tab open or authorized reload to capture a fresh registration. Keep the activity passive.
4. Observe at least three minutes and ten fully observed consecutive rounds. Record `OnRegistration`, `OnStage`, `OnStart` and `OnCrash` from parsed evidence. For each completed round compare provider ID, occurrence ID, original timestamp fields, multiplier and the separate receipt. Verify links to the same connection and occurrence in SQLite.
5. Record boundary partials, missing phases, duplicates, quarantines, watermarks, sequence gaps and status transitions. Repeat observation only if the selected window lacks the required complete lifecycles. Leave gaps unresolved wherever the evidence is incomplete. Keep provider/account identifiers distinct and omit raw bodies, tokens and account fields from shared output. [Capture reconnection](V43_CAPTURE_RECONNECTION_REPORT.md)

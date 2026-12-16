# N_CRASH V4.3 capture reliability

## Root causes

The extension previously kept a 512-entry in-memory queue and reported overflow with a transient flag. Clearing that flag before an acknowledged send could erase the only evidence of overflow. The desktop replied 204 for a batch without retaining a durable batch identity or acknowledgement. Sequence uniqueness applied to a WebSocket within one SQLite session. Reusing the same browser stream after desktop restart opened a fresh session and could replay queued frames into it. The desktop called a verified heartbeat connected even when the capture interval had a known interruption. The Chrome popup now enables Connect after its handler is ready, so an early click cannot be lost during startup.

The separate Playwright CDP collector already had a 2,048-entry queue, batches of 512, transactional writes and retry for SQLite busy or locked responses. It logged queue and attachment losses. Those losses now also mark capture continuity as unresolved.

## Delivery contract

- The paired extension numbers scoped telemetry before enqueueing. It stores outstanding frames and the acknowledged cursor in trusted extension-local storage before transmission. The spool is bounded by 512 frames and 3 MiB of serialized entries. Bodies stay below the desktop HTTP limit. The storage record carries no pairing secret or raw WebSocket payload.
- The signed start response negotiates delivery version 2. A compatible desktop binds the browser client and stream to one SQLite session, including a reattachment after a dropped connection or desktop restart. A fresh Chrome worker reconciles its old spool on the old stream before attaching the new one. The legacy array path remains available for older extension or desktop combinations. Durable reconciliation requires both updated components.
- The desktop commits event digests and dispositions in the transaction that writes collector records. Matching retries count as duplicates. A changed digest under the same delivery number is a conflict. A later browser cursor confirms receipt of committed events. Missing numbers reflect generated positions without a stored disposition. A rejected or unresolved observation can remain accounted for without counting as accepted. The relay can resolve a temporarily missing frame or topology when it arrives.
- WebSocket sequence watermarks, interruptions and gaps survive disconnects. Chrome and the desktop report an incomplete capture when a verified connection has unresolved gaps. The extension can continue to receive data and the user can still use the paired controls.

## Boundaries

An unobserved provider event, a browser exit before an event is persisted, or a lost network frame ahead of Chrome observation has no exact count. Interruption evidence marks the affected continuity as unknown. The spool represents the sequenced scoped relay, including its lifecycle and telemetry notifications. Visual chart and history sampling remain separate evidence paths. The direct Playwright route reports losses and retries SQLite writes, and has no browser-owned replay spool. Chrome storage failure can prevent progress until local persistence works. These behaviors do not recover unseen results.

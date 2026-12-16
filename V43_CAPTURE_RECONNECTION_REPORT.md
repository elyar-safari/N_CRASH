# N_CRASH V4.3 capture reconnection

The named evidence files are in the local acceptance distribution under `acceptance-evidence`.

## Behavior

The extension reports waiting for feed after a signed heartbeat verifies the relay but before a game observation arrives. The desktop separately represents the authenticated extension, discovered browser tab, capture connection and game feed. It labels verified interruptions as incomplete and presents pairing required for an unpaired relay. A pending or unacknowledged tab registration never establishes an active capture. The source preserves the signed relay, persisted pairing and delivery spool from the integrity phase.

Recovery uses the saved browser pairing and the original capture stream when that stream is available. A retry keeps the durable delivery identity. An extension restart can replay its scoped queue before registering a fresh Chrome capture stream. Missing game phases remain separate until corroborated in the same provenance chain. Registration snapshots can recover a score as historical evidence without inventing the original crash event or awarding forecast credit.

Affected files are `chrome_extension/background.js`, `chrome_extension/popup.js`, `n_crash/tab_capture.py`, and `n_crash/gui.py`. The existing relay code in `n_crash/tab_capture.py`, `n_crash/capture_controls.py`, `n_crash/browser_pairing.py`, `n_crash/capture_delivery.py`, and `chrome_extension/delivery.mjs` supplied durable sequencing, credentials and restart evidence. Tests in `tests/test_chrome_extension.py` and `tests/test_v4_gui.py` check the displayed states. Existing capture fault cases in `tests/test_v43_integrity.py`, `tests/test_browser_pairing.py`, `tests/test_chrome.py`, and `tests/test_tab_capture.py` cover authentication expiration, both WebSocket opening orders, process restart, extension reload, injected response loss, replay, and incomplete phases.

## Latest reconnection verification

A real Chrome fixture reproduced a false attachment state during worker recovery. Replaying the previous worker's buffered events called the ordinary capture-heartbeat status before the new worker had attached. The replay request now identifies its recovery-only role, and the desktop reports reconnecting with a detached tab for that handshake. It still acknowledges committed delivery and retains continuity warnings. The extension issues a separate active-tab start when rediscovery and attachment are possible. The signed relay replay test verifies both typed states. The corrected source run passed all 38 opt-in capture, recovery, and occurrence tests in 137.74 seconds.

The exact Windows executable passed a separate 43.58-second run with the shipped extension. The normal Browser controls issued the invitation, and a signed heartbeat confirmed the attachment. The desktop shut down cleanly and restarted on the same disposable data directory. A queued round captured during shutdown arrived once after restart without re-pairing, and the original round remained unique. Both shutdowns exited successfully. The restarted relay showed incomplete continuity after the interruption. Packaged receipt (`packaged-chrome-checks.json`) · Redacted status trace (`packaged-chrome-transitions.json`)

## Evidence boundaries

The read-only evidence in [data integrity repair](V43_DATA_INTEGRITY_REPAIR_REPORT.md) found phase halves split across capture sessions. The fixture tests use disposable profiles and loopback or intercepted provider routes. They cannot establish how the live provider handles an interrupted phase, guarantee unseen events can be recovered, or validate a physical user's network outage. Packaged and source-level observations are recorded independently in the [packaged report](V43_WINDOWS_PACKAGED_ACCEPTANCE_REPORT.md) and [final test results](V43_FINAL_TEST_RESULTS.md).

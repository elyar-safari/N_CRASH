# N_CRASH V4.3 physical iPhone acceptance

## 2026-12-16 · measured evidence

| Scope | Evidence | Status |
| --- | --- | --- |
| Windows-side private HTTPS | The running `crash_V4` companion returned 200 on `/healthz` over certificate-validated HTTPS. The configured Serve endpoint forwarded to the Windows loopback service and had no Funnel flag. A request without an app session received 401 on `/api/session`. | VERIFIED |
| Installation binding | The Windows listener process belonged to `crash_V4`. Both installation configurations point at the same private origin. Read-only database availability checks passed after resolving each configuration against its own installation root. | VERIFIED |
| API and browser fixtures | Earlier acceptance had 34 passes and eight skips on disposable fixtures. These included access control, WebKit shell, the Daily Scores filters, comparisons and reconnect paths. | VERIFIED |
| Focused mobile API follow-up | 11 selected tests passed in 48.80 seconds. Tests covered pairing authorization, Daily Scores, comparison export, private proxy requirements, and socket recovery and revocation. | VERIFIED |
| Physical iPhone | No phone was available during this run. | BLOCKED |

The Windows probe `windows-companion-https.json` records status codes and configuration findings without private addresses or identities. The focused test receipt is `mobile-api-with-lock.junit.xml`. [Server routes](n_crash/mobile_api.py) · [Prior regression results](V43_FINAL_TEST_RESULTS.md)

## Physical procedure

Use the working link shown in Windows **Settings → Mobile Companion**. Schedule the restart when capture can be interrupted. Use a new test device label so only the acceptance device is revoked. Keep credentials, QR codes and account details out of the evidence.

| Check | Action and evidence | Status |
| --- | --- | --- |
| Private HTTPS | With Tailscale connected, open the private link in Safari on iPhone over cellular. Confirm the browser trusts the certificate. With Tailscale disconnected, make a fresh request in a new tab and confirm the private route is inaccessible. Restore the connection. | BLOCKED |
| Safari installation | Use **Share → Add to Home Screen** and enable **Open as Web App** where offered. Launch the home-screen icon. Pair the exact Safari or web app installation used for the run. | BLOCKED |
| Pairing | Generate the existing one-time QR in Windows. Claim it within five minutes and confirm the disposable pairing appears in Windows and opens an authorized page. Confirm a second claim using the same code is rejected. | BLOCKED |
| Daily Scores and filters | Choose a permitted historical date and narrow Istanbul start and end times. Tap **Apply** and match two rows to Windows Round Explorer by exact start time and multiplier. Check a midnight boundary and confirm filters survive refresh. | BLOCKED |
| Historical comparison | Choose an eligible reference and earlier dates. Check actual IDs, timestamps, scores, tolerance and a No Match date against the same Windows selection. | BLOCKED |
| Network loss and stale indication | Open an overview before disconnecting the iPhone from the network. Confirm stale or offline language and the saved time. Reconnect and wait for Live plus newly synchronized data. | BLOCKED |
| Windows restart | Leave the iPhone on a loaded view and restart Windows during the test window. Start the existing companion if needed. Confirm stale status during the interruption and restored live data with the original pairing. Record any manual server start. | BLOCKED |
| Offline cache expiration | Open a cache-backed view and record its visible saved time. Stay offline and reopen the cached shell after more than 24 hours. Verify the expired response no longer displays. Restore service and check that fresh data appears. | BLOCKED |
| Revocation | With the disposable phone session online, revoke only that test pairing in Windows. Confirm the device returns to the pairing view and data access remains revoked after reconnecting. | BLOCKED |

Record iOS and Safari versions, executable hash, times, and results. Redact account details before retaining screenshots. [Apple Safari web-app guide](https://support.apple.com/en-lamr/guide/iphone/iphea86e5236/ios) · [Tailscale Serve documentation](https://tailscale.com/docs/features/tailscale-serve) · [Offline cache](mobile/src/cache.ts) · [Connection and stale state](mobile/src/connection.ts)

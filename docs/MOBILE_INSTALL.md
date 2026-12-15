# Install the N_CRASH iPhone companion

Use Windows 11 and Python 3.11 or newer. The release ZIP includes the built PWA. To build from source on Windows, install Node.js 22.12 or newer with npm and omit `-UseBundledBuild` in the commands below. Open PowerShell in the folder containing the four mobile scripts.

When using an existing Studio installation, run the scripts from the existing project with its current database. For a separate extraction, pass `-Database 'C:\full\path\to\capture.sqlite3'` to Setup. Set `N_CRASH_DATA_DIR` to the same data directory Studio uses when you want the Qt controls and service to share state across different source locations. Start Studio from the updated project with `python main.py`. Existing compiled copies need a rebuilt Windows binary to show the new Settings card.

## Tailscale for Wi-Fi and remote access

1. Install and sign in to Tailscale on Windows and on the iPhone. Join both devices to the same tailnet. Enable MagicDNS and HTTPS through the Serve setup prompt. Use your tailnet policy to scope access to the intended devices. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)
2. Use an Administrator PowerShell to enable Serve.

   ```powershell
   tailscale serve --bg --https=8443 http://127.0.0.1:8765
   tailscale serve status
   ```

3. In your project PowerShell, set `$mobileUrl` to the exact HTTPS address printed by Serve, including `:8443`, and run these setup commands.

   ```powershell
   $mobileUrl = 'https://your-windows-host.your-tailnet.ts.net:8443'
   .\Setup_N_CRASH_Mobile.ps1 -RemoteUrl $mobileUrl -TailnetOnly -UseBundledBuild
   .\Start_N_CRASH_Mobile.ps1
   ```

4. Open that address with Tailscale active on the iPhone, both on Wi-Fi and away from home. The same Home Screen installation and pairing work across both connections.

Serve terminates HTTPS and forwards the connection over Windows loopback. Keep the port private to your tailnet. Use Serve for this endpoint and keep Windows router port forwarding disabled. To remove the specific Serve endpoint later, run `tailscale serve --https=8443 http://127.0.0.1:8765 off`.

Tailnet-only mode checks that the selected HTTPS route forwards to Windows loopback and has no public exposure configured. Windows Settings provides **Check remote connection**. The iPhone must be signed in as a user on the allowed tailnet and separately paired with the companion. Verify the same Home Screen installation on a different Wi-Fi network and again with Wi-Fi turned off. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)

## Direct Wi-Fi without Tailscale

1. Find the Windows Wi-Fi IPv4 address with `Get-NetIPAddress -InterfaceAlias 'Wi-Fi' -AddressFamily IPv4`. Choose its private address and keep it stable, for example with a DHCP reservation.
2. Configure and start the service. Substitute your Wi-Fi address for the example.

   ```powershell
   $mobileLanIp = '192.168.1.101'
   .\Setup_N_CRASH_Mobile.ps1 -LanIp $mobileLanIp -UseBundledBuild
   .\Start_N_CRASH_Mobile.ps1
   ```

3. On your own trusted home network, set the Windows Wi-Fi network profile to **Private**. Use an Administrator PowerShell to allow only the private Wi-Fi subnet on that LAN interface.

   ```powershell
   New-NetFirewallRule -DisplayName 'N_CRASH Mobile LAN' -Direction Inbound -Action Allow `
     -Protocol TCP -LocalPort 8766 -LocalAddress 192.168.1.101 -RemoteAddress LocalSubnet `
     -Profile Private -InterfaceAlias 'Wi-Fi'
   ```

4. Copy only the public `N_CRASH_LAN_Root.cer` printed by Setup to your iPhone through a trusted file transfer. Verify the source and SHA-256 fingerprint printed by Setup. Open the certificate on the iPhone and install it under **Settings → General → VPN & Device Management** if prompted. Then open **Settings → General → About → Certificate Trust Settings** and enable full trust for the N_CRASH LAN root. [Apple’s certificate trust instructions](https://support.apple.com/en-us/102390)
5. On the same Wi-Fi, open `https://192.168.1.101:8766/` in Safari, substituting your address. Safari should open the page without certificate warnings. If the IP changes or the certificate expires, run Setup with `-LanIp` and `-RotateLanCertificate` after stopping the service, then replace the old trusted root on the iPhone.

For the existing dual configuration, pass both `-RemoteUrl` and `-LanIp` when setting up a profile without tailnet-only mode. Direct LAN and Tailscale URLs are distinct browser origins with separate pairings and caches.

## Add to Home Screen and pair

1. In Windows Studio, open **Settings → Mobile Companion**. Confirm **Server running** and choose **Remote** for the Tailscale address or **Local** in an existing direct Wi-Fi installation.
2. Tap **Generate pairing QR** on Windows. Scan the QR using the iPhone **Camera** app and open the link in **Safari**. The pairing code is prefilled and expires in five minutes.
3. In Safari, tap **Copy code for Home Screen**. Open Safari’s **Share** menu, choose **Add to Home Screen**, enable **Open as Web App** if shown, then tap **Add**. [Apple’s Home Screen instructions](https://support.apple.com/guide/iphone/bookmark-a-website-iph42ab2f3a7/ios)
4. Open **N_CRASH** from the Home Screen, enter a device name, paste the code, and tap **Pair device**. If you already used the code in Safari or it expired, generate a fresh one on Windows and repeat the scan-and-copy step.
5. When the app shows **Live**, open **More → Settings** to confirm the endpoint and installation mode. Leave Studio’s collector running when you want new observations. The Windows server can also serve existing data while the collector is idle.

Use **Stop server** in Windows Settings or run `.\Stop_N_CRASH_Mobile.ps1` to stop the companion. To revoke a phone, select it under **Authorized devices** and click **Revoke selected device**.

## Daily Scores

Open **Daily Scores** from the companion dashboard or **More → Daily Scores**. Choose an **Istanbul date**, pick **Start time** and **End time**, then tap **Apply** beside **All day** and **Clear filters**. The panel shows **Applying filters…** while the results load. The range applies to verified round starts, and the end minute is included. For example, `09:00–12:00` includes starts through `12:00:59.999999`.

**All day** applies the full date selected in the picker. **Clear filters** returns to the current Istanbul day, all day, newest first.

The earliest and latest start times describe all matches across pages. Use **Order** to switch between newest and oldest start first, and **Previous** and **Next** to page through results. Leaving Daily Scores and opening it again in the same companion session retains your filters.

The Istanbul clock beside the connection indicator in the header updates once a second. Every result shows the full Istanbul date, exact 24-hour round start time, and crash multiplier. Tap a start time to see the recorded start, crash, and collector receipt separately. Feed times show their recorded milliseconds, finer stored receipt times retain those digits, and a seconds-only time stays at seconds. A missing linked receipt is shown as **Unavailable**. A round without a verified start cannot be placed in a start-time filter.

Today updates while the companion is connected. **Refresh** rereads the current filter, and **Last synced** shows the latest successful read in Istanbul time. **Cached** indicates saved results and their original sync time while the companion is offline or reconnecting.

The calendar day follows the stored start timestamp. A round that starts just before midnight and crashes after midnight appears on the earlier date. Results with conflicting timing evidence are omitted. The total counts recorded results, so capture outages can leave it incomplete.

For an existing source installation, rebuild the web bundle with `npm.cmd --prefix mobile run build` from the project folder and restart the companion with `Stop_N_CRASH_Mobile.ps1` and `Start_N_CRASH_Mobile.ps1`. Open the same private URL or Home Screen app after the update. The existing pairing remains valid.

## Connection checks

- In Windows, open **Settings → Mobile Companion → Check remote connection**. The check distinguishes missing Tailscale, disconnection from the tailnet, an incorrect Serve mapping, a missing database, a stopped companion, and an HTTPS failure. A success confirms that the private URL responded from the Windows PC. Run the physical iPhone checklist to verify Wi-Fi, cellular and recovery from the phone.
- To check from regular PowerShell in the project folder, run `& '.\data\mobile\venv\Scripts\python.exe' -m n_crash.mobile_runtime diagnose-remote`. Run `tailscale status` to verify the Windows sign-in and `tailscale serve status` to compare the exact private HTTPS URL and its loopback destination.
- **Reconnecting** means the app is trying to re-establish authenticated sync. Bring it to the foreground, confirm the PC is awake and the service is running, and connect Tailscale on the PC and iPhone.
- **Cached** marks a previously viewed page stored on this device. Its saved timestamp is shown in Istanbul time.
- Replace an expired code or a revoked pairing from **Generate pairing QR** in Windows Settings. Each new code is single-use and expires in five minutes.
- Open **Formula Laboratory → Verified studies** to see checksums and sample sizes for supported independently verified development studies. A missing study may be pending verification or outside the companion's allowlist.
- A certificate warning on the LAN URL calls for checking the IP, certificate expiry, and iPhone trust settings. Pair once the exact HTTPS address opens without warnings.
- Run `.\Test_N_CRASH_Mobile.ps1 -InstallBrowsers` for the mobile tests. Add `-Regression` to run the existing Studio Python and JavaScript suites with the already configured desktop Python environment.

## Publish an archived AI research report

In Windows, open **AI Assistant → Research Center**, select a closed session for a built-in synthetic fixture, and choose **Mobile reports…**. Select **Preview mobile report** and inspect the exact projection and SHA-256. Tick **Approve this exact mobile projection** when you are ready to share it, then select **Publish approved report**. The dialog lists current publications. Select a row and choose **Withdraw selected report** to remove it from paired devices. These controls use the companion's local publication store. The device must connect to Windows to see the updates.

The PowerShell workflow also works with **Export research report** from Research Center. In the companion project folder, preview the exported JSON. When using `N_CRASH_DATA_DIR`, use the Python environment under that data directory.

```powershell
$mobilePython = '.\data\mobile\venv\Scripts\python.exe'
$researchExport = Read-Host 'Full path to the Research Center JSON export'
$preview = & $mobilePython -m n_crash.mobile_runtime preview-ai-report $researchExport | ConvertFrom-Json
$preview | ConvertTo-Json -Depth 12
```

Review the projected findings, execution labels, checked claims and usage counts. When ready to share this exact report with paired devices, run:

```powershell
& $mobilePython -m n_crash.mobile_runtime publish-ai-report $researchExport --approve $preview.approval_sha256
```

Open **Formula Laboratory → Approved AI reports** on the paired iPhone. The companion displays the registered task, bounded mathematical expressions, recorded provider, session status, independent claim checks, disagreements and available token counts. Provider prose, private task names, raw inputs and attachments stay in Windows. When historical or source context was attached, the mobile view displays the canonical synthetic reference for a verified claim and omits other provider expressions. The view requires an active connection and does not retain offline copies.

To withdraw a report, use the publication ID returned by the publish command:

```powershell
$publicationId = Read-Host 'Mobile publication ID'
& $mobilePython -m n_crash.mobile_runtime unpublish-ai-report $publicationId
```

Publishing and withdrawing update only the companion's separate publication store. Provider calls and Research Center archives are outside this workflow.


## Historical Round Comparison

On the iPhone connected to the existing private companion, open **More → Round Comparison → Same start time**. Choose a reference date, enter the exact Istanbul clock time, choose comparison dates and tap **Compare rounds**. Use **Choose reference round** when you want to use a specific recorded round’s start as the reference. Tap a matched round’s ID to inspect the underlying record. Each result opens its source record, including exact start, stop, collector receipt and duration when available. Use **Export CSV** or **Export Excel** to save the whole selection. Same start time defaults to the previous seven days relative to the reference date. The results show which dates were compared. If an already-open Home Screen session still shows the previous menu after an update, reload it once.

## Exact Round IDs

Open **More → Round Comparison → Exact Round IDs**. Enter one or more original IDs separated by commas and tap **Search Round IDs**. You can use a date range or sort the results by ID, date, time, or score. Tap an ID to inspect its capture session and stored values. Use **Chronological comparison** or **Same start time** when you want a time-based analysis.

## Historical Round Explorer

Open **More → Round Explorer** on the paired iPhone. Set **Start date**, **Start time**, **End date**, and **End time (exclusive)**, then tap **Apply**. All four fields use Istanbul time. A round is included when its original game-event start falls on or after From and before To. For a whole day, use midnight on that day through midnight on the next day. **Quick window** includes Today, Yesterday and relative windows.

Open **Round ID, score and sorting filters** to narrow the results. Each card shows its original ID, Istanbul date, start, stop, duration and final score. Tap an ID for the underlying event and collector timestamps, then tap **Use as reference round** to compare with other dates. Use **Next page** to continue browsing, or **Previous window** and **Next window** to move by the selected interval. When the installed companion still shows the earlier menu, reload it once.

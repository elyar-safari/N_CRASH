# Install the private N_CRASH iPhone companion

The Windows V4.1 engineering shortcut already contains the Mobile Companion Settings card. The companion’s updated web build is distributed separately. Tailscale needs to be installed and signed in on both devices. The Windows check found no Tailscale client, no configured companion URL and no verified private route.

1. Install the official Tailscale client on Windows and the iPhone. Sign both devices into the same authorized tailnet. Approve devices and restrict access through your tailnet policy as needed. [Windows installation](https://tailscale.com/docs/install/windows) · [iOS installation](https://tailscale.com/docs/install/ios)
2. Open Administrator PowerShell on Windows. Confirm the PC is connected, then create the private Serve mapping. Enable MagicDNS and HTTPS if Tailscale prompts you. Use the exact HTTPS address printed by Serve, including its port. [Tailscale Serve CLI](https://tailscale.com/docs/reference/tailscale-cli/serve)

   ~~~powershell
   tailscale status
   tailscale serve --bg --https=8443 http://127.0.0.1:8765
   tailscale serve status
   ~~~

3. In regular PowerShell on the current workstation, use the prepared project directory and explicit capture path. Keep the PC awake during the tests.

   ~~~powershell
   # Run from the project root
   $mobileUrl = Read-Host 'Paste the private HTTPS address printed by Tailscale Serve'
   .\Setup_N_CRASH_Mobile.ps1 -RemoteUrl $mobileUrl -TailnetOnly -UseBundledBuild -Database '.\data\databases\capture.sqlite3'
   .\Start_N_CRASH_Mobile.ps1
   & '.\data\mobile\venv\Scripts\python.exe' -m n_crash.mobile_runtime diagnose-remote
   ~~~

   For a separate ZIP extraction, use the extracted folder for the scripts. The installed desktop and companion must share their configured application data directory to use the same Windows Settings controls. The capture path above remains the database argument.

4. Launch the unsigned V4.1 engineering shortcut. Open **Settings → Mobile Companion → Check remote connection**. Confirm the expected private HTTPS URL and **Server running** before pairing.
5. Click **Generate pairing QR**. Use the iPhone Camera to open the QR link in Safari with Tailscale connected. Tap **Copy code for Home Screen**, then **Share → Add to Home Screen** and enable **Open as Web App** if offered. Open the new icon, enter a device name, paste the code and tap **Pair device**. Generate a fresh five-minute code if the original expires or has already been used. [Apple Home Screen web apps](https://support.apple.com/en-ie/guide/iphone/iphea86e5236/ios)
6. Run the [physical iPhone checklist](PHYSICAL_IPHONE_ACCEPTANCE.md). Use the same private origin across all connection types.

For shutdown, use **Stop server** in Windows Settings or run `.\Stop_N_CRASH_Mobile.ps1`. To remove the mapping created in step 2, run `tailscale serve --https=8443 http://127.0.0.1:8765 off` in Administrator PowerShell. Keep the Windows firewall and HTTPS validation enabled. This installation uses private Serve only.

# Connect providers and the private iPhone companion

## Codex and Claude

1. Open the regular unsigned V4.1 engineering shortcut and **AI Assistant → Open AI Research Center**. Scroll past the optional context controls for **Provider diagnostics** and **Copy Codex login command**.
2. For Codex, run the copied command in a new regular PowerShell window. The tested command and status check are below. Use the copy control if the installed path changes. Complete the official browser sign-in yourself and run **Provider diagnostics**. [Official Codex CLI authentication](https://learn.chatgpt.com/docs/auth?surface=cli)
3. For Claude, choose the portable executable with **Browse…**, then enter the authorized Console key in the masked **Claude API key** field and click **Save Claude key**. Run **Provider diagnostics** with that executable selected. Store credentials through the Windows control. [Official Claude Console sign-in and API keys](https://platform.claude.com/docs/en/get-api-key)

```powershell
$env:CODEX_HOME = '.\data\research-v4\research-cli-profiles\codex'
$codexCli = (Get-Command codex).Source
& $codexCli login
& $codexCli login status
```

The portable Claude executable is `.\build\v4-1-20261207\isolated-claude-cli\claude.exe`.

For each provider, review the prepared preview and provide explicit approval before it is sent. In the UI, use **Prepare research**, **Synthetic linear expression**, **Fixture specification** and **Allow provider calls to selected tools**. Set **Calls per task** and **Iterations** to 1 and **Total seconds** to 120. Leave historical and source context unset. Scroll to the result pane for the digest and review **Start approved preview**. The **Prepare … connection test** buttons create minimal previews without the fixture tool. [Codex preview](evidence/operational-receipts/codex-outbound-preview.json) · [Claude preview](evidence/operational-receipts/claude-outbound-preview.json)

## Private mobile setup

1. Install the official Tailscale apps on Windows and iPhone and sign in to your authorized tailnet on both devices. [Windows installation](https://tailscale.com/docs/install/windows) · [iPhone installation](https://tailscale.com/docs/install/ios)
2. On Windows, open Administrator PowerShell, confirm Tailscale is connected, and create the private Serve route. Save the exact printed HTTPS address including its port. [Official Serve command](https://tailscale.com/docs/reference/tailscale-cli/serve)

```powershell
tailscale status
tailscale serve --bg --https=8443 http://127.0.0.1:8765
tailscale serve status
```

3. Start the retained companion in TailnetOnly mode using its supported setup script, the actual private origin and the authorized read-only capture. Verify the route with `diagnose-remote` and **Settings → Mobile Companion → Check remote connection**. [Windows startup commands](REMOTE_IPHONE_INSTALLATION_GUIDE.md)
4. Generate a fresh pairing QR. Open it in Safari, copy the five-minute pairing code, add the page to Home Screen and complete pairing from the installed icon. Keep the Windows workstation running and use the same private origin on alternate Wi-Fi and cellular. Record all ten physical cases. [Apple Home Screen instructions](https://support.apple.com/en-az/guide/iphone/iphea86e5236/26/ios/26) · [Physical acceptance checklist](PHYSICAL_IPHONE_ACCEPTANCE.md)

The companion uses private Serve and the loopback listener. For mobile publication, preview and approve the sanitized research projection in **Research Center → Mobile reports…**. Verify access from the paired phone and then withdraw the selected projection when the check is complete.

# V4.1 external connection acceptance

## Codex and Claude

The current Windows diagnostics found both official CLI executables. The isolated Codex profile requires browser sign-in. Claude Code requires a scoped Console API key in the application’s Windows Credential Manager entry. The fresh Windows screenshot shows the Claude executable picker and masked credential controls. No external provider request has run in this acceptance.

1. Complete the official isolated Codex login from the provider guide. For Claude, open **AI Assistant → Research Center**, choose the verified executable with **Browse…**, enter the Console key in the masked field and click **Save Claude key**.
2. Run **Provider diagnostics**. Once a provider reports authenticated, prepare its own built-in linear synthetic request. Use only **Fixture specification**, permit one tool call and one iteration, set a 120-second timeout, and leave optional history and source material unset.
3. Review and explicitly approve the exact outbound preview. Record the actual MCP request, typed arguments, tool-result digest, structured report, independent finding and reported usage where available. A session that skips the tool leaves the MCP gate open.
4. After both individual providers meet the gate, separately approve a bounded dual-agent review. Retain the independent initial reports and verify any disagreement against a mathematical reference.

[Provider setup and exact login command](REAL_PROVIDER_ACCEPTANCE_GUIDE.md)

## Private iPhone companion

The Windows probe found no Tailscale installation or configured private route. Physical acceptance remains **0/10**.

1. Install Tailscale on Windows and the iPhone. Sign in to the same authorized tailnet.
2. On Windows, create the private HTTPS Serve mapping and use the actual private origin it prints.

   ~~~powershell
   tailscale serve --bg --https=8443 http://127.0.0.1:8765
   tailscale serve status
   ~~~

3. From the preserved companion package, configure the private origin and start the Windows companion. In the engineering shortcut use **Settings → Mobile Companion → Check remote connection**.
4. Generate a pairing QR on Windows. Open it with the iPhone camera in Safari. After copying the short-lived code, add the app to the Home Screen and finish pairing there. Use the A–J checklist on the actual phone.
5. After a real provider run passes acceptance, select its archive in **Research Center → Mobile reports…**. Preview the sanitized projection, approve the exact digest and publish. On the paired iPhone open **Research reports**. Use **Withdraw selected report** in Windows to remove the published projection. The Windows archive retains its research evidence.

[Windows and iPhone installation](REMOTE_IPHONE_INSTALLATION_GUIDE.md) · [Physical A–J checklist](PHYSICAL_IPHONE_ACCEPTANCE.md) · [Official Tailscale Serve options](https://tailscale.com/docs/reference/tailscale-cli/serve)

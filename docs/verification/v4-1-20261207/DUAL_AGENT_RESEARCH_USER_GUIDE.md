# AI Research Center

Open **AI Assistant** and select **Open AI Research Center**. The existing endpoint controls remain in AI Assistant. Provider diagnostics shows local CLI availability and the authentication state that the application can inspect.

## Connect providers

- **Codex.** Install the official Windows Codex CLI so **Provider diagnostics** can find `codex.exe`. Sign in with the official `codex login` command in the research profile under `research-cli-profiles/codex` in the application's data directory. The CLI uses its `CODEX_HOME` setting to select the profile. The application's profile is separate from the Codex desktop sign-in. [Codex authentication and headless execution](https://learn.chatgpt.com/docs/non-interactive-mode)
- **Claude Code.** Install the official Windows Claude Code CLI so diagnostics can find `claude.exe`. Enter an Anthropic Console API key in the masked **Claude API key** field and select **Save Claude key**. The key can be removed with **Remove Claude key**. The application uses bare mode, which requires API authentication. Anthropic billing and quota apply to real API executions. **API key stored · connection unverified** confirms that Windows saved a key. [Claude Code headless authentication](https://code.claude.com/docs/en/headless)

## Run and reopen a review

1. Choose a mode and synthetic fixture. Optional model IDs are passed through to the selected CLI. Set the time and call limits before preparing the preview.
2. Select **Prepare research**. Inspect the outbound observations and provider order. Sequential and iterative modes may include the preceding structured report. Independent dual review gives each provider the same approved observations without presenting the other's initial findings.
3. Approve the preview, then select **Start approved preview**. Editing a setting clears approval. **Cancel research** interrupts the active call and keeps any reports that were already saved.
4. Use **Open research session** to inspect archived results, provider usage and disputed expressions. **Export research report** saves the session, its evidence and local verification references to JSON.

The local reference currently checks ordinary expressions for the three synthetic fixtures. It preserves real-domain exclusions. A supported expression can pass while the report's wider claims remain unverified. Empty results can be archived as **no supported relationship**.

The Engineering candidate exercises both interfaces with local mocks. Local diagnostics ran Codex 0.174.0-alpha.17 and publisher-verified Claude Code 2.1.334. The Claude acceptance used a portable CLI on a process-specific PATH. Codex requires sign-in to the dedicated profile and Claude requires an authorized Console key. The provider workflow accepts the built-in synthetic fixtures.

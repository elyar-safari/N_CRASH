# Authenticate the two research providers

The local diagnostics confirmed Codex CLI 0.174.0-alpha.17 and Claude Code 2.1.334. The isolated Codex profile requires sign-in and the dedicated Claude credential is absent. No provider request was sent.

## Codex

Open regular PowerShell and run:

~~~powershell
$env:CODEX_HOME = '.\data\research-v4\research-cli-profiles\codex'
$codexCli = (Get-Command codex).Source
& $codexCli login
& $codexCli login status
~~~

Complete the browser sign-in through the official flow. If the installed Codex version has changed, use **AI Assistant → Research Center → Copy Codex login command** for the detected executable. [Codex authentication](https://learn.chatgpt.com/docs/auth?surface=cli) · [CLI reference](https://learn.chatgpt.com/docs/cli/reference)

## Claude

In **AI Assistant → Research Center**, find **Claude executable**, click **Browse…** and select:

~~~text
.\build\v4-1-20261207\isolated-claude-cli\claude.exe
~~~

Paste your Anthropic Console API key into the masked **Claude Console API key** field, click **Save Claude key**, then **Provider diagnostics** to see the scoped credential status. The application stores the key in Windows Credential Manager. Use the masked field for key entry. [Claude Console API keys](https://platform.claude.com/docs/en/get-api-key) · [Claude Code headless mode](https://code.claude.com/docs/en/headless)

## Approve each real task independently

Once a provider is configured, use the Research Center and prepare one single-provider synthetic request. Choose **Codex only** or **Claude only**, use the built-in synthetic linear fixture, select **Fixture specification** as the only tool, enable **Allow provider calls to selected tools**, and set one tool call, one iteration and a 120-second timeout. The preview should contain only the synthetic fixture and the selected tool. Leave historical aggregates and source-review attachments unset.

Review and explicitly approve that exact preview before execution. Confirm the remote run retained the report, attempt, typed tool arguments, actual MCP journal, independent verification and provider-reported usage if the official CLI supplies it. A result without a provider-initiated tool call leaves that gate open. The separate dual-provider approval follows only after both individual sessions meet these checks.

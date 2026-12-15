# Offline research tool contracts

The local review CLI exposes nine named tool contracts for registered fixture specifications, allowlisted Registry metadata, synthetic fixtures, independent references, numerical stability controls, expression verification, statistical assumption summaries, accepted baseline regression evidence and sanitized synthetic summaries. Identifiers are typed and matched against fixed allowlists. Inputs cannot identify a database, browser profile, credential, prospective cohort, filesystem location or shell command. Registry results include only public built-in metadata fields.

A request preview holds its canonical result and SHA-256. A local export recomputes the preview and requires the exact digest before creating a new output file. Each registered tool is exercised with its exact digest and a negative approval control. Five additional tests reject disallowed tool and input shapes. The CLI does not submit research externally. Research Center provider runs still use the existing separate synthetic approval flow.

For local use run python -m scripts.v4_offline_research_tools with a JSON file containing tool and arguments. Review the printed preview and pass its SHA-256 with --approve and a new local --output path when a local export is required. Provider-facing tool routing and authorized sanitized historical derivatives remain pending.

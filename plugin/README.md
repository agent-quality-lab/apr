# APR · Agent Performance Review

Use APR in **Codex**, **Claude Code**, or **Claude Desktop** to rate a finished task. Say **“Rate this task.”** Compare your goal with the result, choose Yes or No, give an overall score, and save. Open **Success criteria and run details** to see how the criteria were derived and what the host measured. **Back to review** keeps your draft.

## Install from GitHub

Paste this into Codex or Claude Code on the computer where you work.

> Install or update APR for this client from https://github.com/agent-quality-lab/apr. Follow the README on main, preserve my existing reviews and settings, and verify the installation.

For both Claude clients on a Mac, ask Claude Code to install APR for **Claude Code and Claude Desktop**. See the [installation guide](https://github.com/agent-quality-lab/apr#local-mcp-setup) for the exact commands, including Desktop alone.

Install from the repository root. The installer combines this directory with the shared SQLite code and creates the local plugin catalogs. Copying just `plugin/` leaves out those dependencies. No public marketplace listing, remote MCP connector, or APR account is required.

## How the clients connect

| Client | Local integration | Files in this directory |
| --- | --- | --- |
| Codex | The portable plugin manifest includes OpenAI settings under `extensions.com.openai`. | `plugin.json`, `mcp.json` |
| Claude Code | The Claude plugin manifest and MCP configuration register APR for the current user. | `.claude-plugin/plugin.json`, `.mcp.json` |
| Claude Desktop on macOS | The installer registers APR directly in the desktop app’s local MCP configuration. | `server.py` |

Each client launches its own copy of the same Python MCP server over standard input and output. The server supplies the review tools and the same card (`review.html`). Clients that support MCP Apps can show the card in chat. If it doesn’t appear, run `~/.local/share/apr-plugin/bundle/review` to open the form in a local browser.

## Where reviews live

By default, all three clients on the same computer use the same local SQLite history for your user account. APR can also open existing trial reviews in place. For OmniNode integrations, the native adapter can use an existing OmniMarket store with the shared v1 review format.

Optional usage measurements stay separate from the review. The card distinguishes measured data from the agent’s report. When the host supplies no token counts, APR leaves them unknown. APR sends neither reviews nor measurements to a separate APR service.

[Setup, storage, privacy, and OmniNode integration](https://github.com/agent-quality-lab/apr/blob/main/docs/operators/apr-plugin.md)

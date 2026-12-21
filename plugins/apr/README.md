# APR · Agent Performance Review plugin

In **Codex**, **Claude Code**, or **Claude Desktop**, say **“APR”** or **“Rate this task.”** Check the result against your goal, select Yes or No, choose a score, and save. **Success criteria and run details** shows the rubric and measurements. **Back to review** preserves your draft.

## Installation

Paste this into Codex or Claude Code.

> Install or update APR from https://github.com/agent-quality-lab/apr for this client. Follow the README on main and preserve my existing reviews, plugin source, and settings.

For new installs, use the [GitHub installation commands](https://github.com/agent-quality-lab/apr#install-directly-from-github). Recent Claude Code versions also accept this command in chat.

```text
/plugin install apr-inline --marketplace agent-quality-lab/apr
```

If `apr-local` already exists, update the existing installation. The display name is **APR**. The identifier `apr-inline@apr-local` remains stable for upgrades.

## Shared architecture

| Client | How it loads APR |
| --- | --- |
| Codex | The repository catalog points here. Codex reads `plugin.json`, including `extensions.com.openai`, and `mcp.json`. |
| Claude Code | The Claude catalog points to this same directory. Claude reads `.claude-plugin/plugin.json` and `.mcp.json`. |
| Claude Desktop on macOS | The [local installer](https://github.com/agent-quality-lab/apr#local-mcp-setup) registers the Python server in the desktop app’s MCP configuration. |

Each client starts its own local `server.py` process over standard input and output. This package includes its Python storage modules in `apr_core/` and the shared `review.html` card. Reviews open only in the chat’s plugin UI. If the client cannot display it, APR stops. Start a fresh chat with APR enabled in a client that supports MCP Apps. The default plugin backend uses Python 3.11+ and its built-in SQLite library.

Clients using the same account and data settings share their local review history. The optional OmniNode adapter uses the existing OmniMarket v1 review format. APR keeps usage measurements outside that format. The [local evaluation export](https://github.com/agent-quality-lab/apr/blob/main/docs/operators/apr-plugin.md#evaluation-exports) preserves partial scores and supports validated OmniMarket v1 records.

## Reading run details

Expand **Subagents and workers** to see new and reused workers, brief assignments and requested settings when available. APR labels agent reports and inferred categories. Expand **Tool calls** for counts and plain-language explanations. **Execution turns** count completed runs in the selected task. A message sent while the agent is working can be part of the same turn.

## What the clock measures

With [local measurements enabled](https://github.com/agent-quality-lab/apr#time-and-review-history), **Task duration** runs from the first selected prompt (or turn start) through the final response (or last turn completion). It includes pauses between follow-ups and excludes the wait for APR. When Codex records when the final answer began, the card also shows that interval from the first prompt. **Time in completed turns** adds up recorded turn durations without gaps between turns. Older cards can show this sum when task duration is unavailable. The agent selects the consecutive task turns before the review. APR excludes the rating turn from usage counts. Missing session data stays unavailable. The card separates agent reports from measured values.

[Setup, privacy, storage and OmniNode](https://github.com/agent-quality-lab/apr/blob/main/docs/operators/apr-plugin.md)

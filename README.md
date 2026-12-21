# APR · Agent Performance Review

After an agent finishes, say **“Rate this task.”** Compare your goal with the result, check the success criteria and run details, and save your rating. APR opens a card in chats that support MCP Apps. A local browser launcher provides the same form in text-only clients.

## Install or update with one prompt

Paste this into **Codex** or **Claude Code** on the computer where you work.

> Install or update APR for this client from https://github.com/agent-quality-lab/apr using the installer instructions on main. Preserve my reviews and other settings. Verify the plugin and tell me how to open a review.

For **Claude Code and Claude Desktop together on a Mac**, paste this into Claude Code.

> Install or update APR from https://github.com/agent-quality-lab/apr for both Claude Code and Claude Desktop on this Mac. Follow the installer instructions on main, preserve existing reviews and unrelated settings, verify both registrations, and tell me when to restart.

Use Git, Python 3.11+ and the relevant client CLI on your PATH on macOS or Linux. Claude Desktop registration supports macOS and can also run on its own from a terminal. The standalone plugin uses Python's built-in SQLite support. No APR account, hosted database or separate service setup is required.

<a id="local-mcp-setup"></a>

## Installer instructions for the agent

1. Use a fresh temporary checkout of the public repository. Leave existing checkouts, legacy MCP registrations, review databases and customized settings in place. Check for a custom data directory before upgrading. Use normal client approvals.
2. From the checkout, run the command for the requested client. If the user explicitly wants automatic **local** usage measurements, append `--telemetry`. Otherwise keep their existing preference. New installations default to off.
3. Check the exit status and the version and enabled state of `apr-inline@apr-local` in `codex plugin list --json` or `claude plugin list --json`. For Claude Desktop check only the `APR` entry in its local MCP configuration. Never print the entire configuration. Report conflicts or disabled plugins without overwriting them.
4. Tell the user to start a new session and fully quit and reopen Claude Desktop if it was updated. After a task, say **“Rate this task.”** Only the person selects ratings or skips a review.

| Client | Command from the checkout |
| --- | --- |
| Codex | `python3 -I -B install.py codex` |
| Claude Code | `python3 -I -B install.py claude-code` |
| Claude Desktop on macOS | `python3 -I -B install.py claude-desktop` |
| Both Claude clients on macOS | `python3 -I -B install.py claude-code claude-desktop` |

The installer builds a self-contained bundle in `~/.local/share/apr-plugin/bundle`, tests its local MCP server on temporary data, then registers the selected clients. Codex and Claude Code use a local plugin marketplace. Claude Desktop starts the same server through its local MCP configuration. The source checkout is no longer needed by the new plugin. Keep any checkout used by the legacy service.

## Reviews and run details

- Open **Success criteria and run details** for the rubric and available measurements. **Back to review** keeps your draft. For a retrospective review, the agent derives criteria from your request and APR labels their origin.
- To reopen saved or pending tasks, run `~/.local/share/apr-plugin/bundle/review`. The launcher uses a temporary loopback server. Use `--demo` to try the form with disposable samples.
- APR keeps the public SQLite database and the earlier local trial database in place. When both exist, the launcher shows both histories. A customized store can be selected with `--data-dir "/absolute/path/to/directory"` pointing to an existing directory containing `reviews.db`.
- With measurements enabled, APR reads the matched local Codex or Claude Code session for the selected completed turns at review time. It saves available counters, model and tool labels separately from the review. Claude Desktop may have no matching usage records. Missing values stay unknown. Use `--no-telemetry` to turn this off for the plugin.

[Plugin setup, privacy and OmniNode compatibility](docs/operators/apr-plugin.md) · [Legacy local MCP service](docs/operators/local-mcp.md) · [MIT License](LICENSE)

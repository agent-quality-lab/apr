# APR · Agent Performance Review plugin

APR is a local plugin for reviewing agent work in chat. After a task, say **“APR”** or **“Rate this task.”** Compare your goal with what the agent delivered, check how long it took, and save a private rating. APR opens reviews only inside the chat. If a client cannot display an interactive card, APR stops and explains what’s missing.

**Codex · Claude Code · Claude Desktop on macOS**
APR runs locally with Python 3.11+ and SQLite. No APR account, hosted database, or remote MCP connector is required.

## Install or update with one prompt

Paste this into Codex or Claude Code on the computer where you work.

> Install or update APR for this client from https://github.com/agent-quality-lab/apr. Follow the installer instructions on main, keep my existing installation source and reviews, verify the plugin, and tell me how to open a review.

To include Claude Desktop, ask Claude Code to set up **both Claude Code and Claude Desktop**. To enable local timing, add **“Enable local task measurements.”** Start a fresh session after installing. Fully quit and reopen Claude Desktop if you updated it.

## Install directly from GitHub

For **new installations**, use the commands for your client with Git and Python 3.11+ on your PATH. Both clients install the same [self-contained plugin](plugins/apr/). The display name is **APR**. The ID stays `apr-inline@apr-local` so existing installations keep their identity.

**Already have APR?** Use the prompt above or update through your existing source. Adding a second source with the same name can cause Codex to reject it or Claude Code to replace the previous source.

### Codex

```sh
codex plugin marketplace add agent-quality-lab/apr
codex plugin add apr-inline@apr-local
```

### Claude Code

```sh
claude plugin marketplace add agent-quality-lab/apr
claude plugin install apr-inline@apr-local --scope user
```

### Claude Desktop

Claude Desktop uses the same server through its local MCP configuration. Use the Mac installer below. The Claude Code plugin alone does not register a server for standalone Desktop chats.

<a id="local-mcp-setup"></a>

## Plugin installer instructions for the agent

1. Check the client's `plugin marketplace list --json` and `plugin list --json` for `apr-local` and `apr-inline@apr-local`. Keep existing reviews, custom data directories and unrelated client settings. Never print private configurations.
2. For an existing GitHub installation from this repo, use the [client update commands](docs/operators/apr-plugin.md#github-installs). For a fresh install, the direct commands above work. Use the local installer below for an existing local bundle, a trial, or a Mac setup that includes Claude Desktop. If Claude Code already uses GitHub, install only the Desktop part locally. Stop on an unknown source.
3. For local setup, use a fresh temporary checkout of this repository and run the appropriate command from its root. Use normal client approvals. Add `--telemetry` only on explicit request. Otherwise keep the current preference. New installations default to off.
4. Confirm the expected version and enabled state using the client's plugin list. For Claude Desktop check only its `APR` entry. Report disabled or conflicting registrations. Ask the user to start a fresh chat and say **“Rate this task.”** Only the person selects ratings or skips a review.

| Client | Local installer |
| --- | --- |
| Codex | `python3 -I -B install.py codex` |
| Claude Code | `python3 -I -B install.py claude-code` |
| Claude Desktop on macOS | `python3 -I -B install.py claude-desktop` |
| Both Claude clients on macOS | `python3 -I -B install.py claude-code claude-desktop` |

## Time and review history

**Task duration** runs from the first selected prompt (or turn start) through the final response (or last turn completion). It includes pauses between follow-ups and excludes the wait for APR. When Codex records when the final answer began, the card also shows that interval from the first prompt. **Time in completed turns** adds up recorded turn durations without gaps between turns. Older cards can show this sum when task duration is unavailable.

In **Success criteria and run details**, expand **Tool calls** to see what the agent did and how often. Expand **Subagents and workers** to see who helped, their assignment, and any available model and reasoning settings. One **execution turn** can include several **user messages** sent while the agent works. The counts cover the selected task turns and exclude the rating request.

To enable local timing after a direct install, run `python3 -I -B install.py settings --telemetry` from a checkout of this repo. Use `--no-telemetry` to turn it off. The settings command does not register plugins. Measurements require a matching local Codex or Claude Code session with usable timestamps. APR keeps aggregate measurements separate from reviews.

The plugin opens existing public and trial SQLite histories in place. To reopen an existing review, ask APR to show the saved card using its task ID.

## Using reviews for evaluations

The plugin can export saved ratings and skips to a private JSONL file. The default evaluation format preserves partial reviews. For the four-score OmniMarket v1 rubric, use the plugin’s native backend. [Export instructions and compatibility](docs/operators/apr-plugin.md#evaluation-exports) explain which records qualify and what data leaves the database.

[Plugin and storage guide](docs/operators/apr-plugin.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)

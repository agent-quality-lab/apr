# Agent Performance Review

Paste this prompt into **Codex** or **Claude Code** on your computer.

> Install Agent Performance Review from https://github.com/agent-quality-lab/apr for this client. Follow the repository’s installer instructions, verify the local APR MCP registration, and tell me how to start a review.

Use a signed-in local client with its CLI on your PATH, Git, and Python 3.11 or later on macOS or Linux. APR needs no account or Python packages.

Approve the download and user configuration changes if prompted. After setup, start a new session or restart the client. Add **“Review this task”** to a request. When the agent finishes, open **Rate this task** and give your own rating. APR stores tasks and reviews on your machine.

<a id="local-mcp-setup"></a>

## Installer instructions for the agent

1. Clone the public repository into `~/.local/share/apr`. Reuse that path only if it already contains a checkout of this repository.
2. From the checkout, run `python3 install.py codex` in Codex or `python3 install.py claude-code` in Claude Code. The installer registers the local stdio MCP server and copies the review skill for the current user.
3. Confirm `agent-performance-review` with the client’s `mcp get` command. Use the client’s normal approval flow if it blocks the download or user configuration changes. Tell the user to start a new session.

[Local MCP operator guide](docs/operators/local-mcp.md) · [MIT License](LICENSE)

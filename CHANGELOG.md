# APR changelog

## 0.3.3 (local preview)

- Stop task timing at the final response. Show when Codex began its final answer when available.
- Exclude the wait for APR from the card, including when reopening older reviews.

## 0.3.2 (local preview)

- Fix Codex MCP discovery after local installation. Test card registration through the Codex app server.
- Recognize “APR” as a request to review the completed task in chat. Stop if the inline card is unavailable.
- Keep the standalone developer preview outside the installed plugin.

## 0.3.1 (local preview)

- Separate user messages from completed execution turns and explain tool calls with counts.
- Expand the worker count to see new and reused Codex and Claude Code agents, visible Droid and Amp launches, and labeled assignment summaries.
- Keep worker details in optional local measurements and preserve earlier cards and the OmniMarket v1 format.

## 0.3.0

- Install APR directly from GitHub in Codex or Claude Code. The package now contains its full standalone runtime and local browser form.
- Keep the one-prompt installer, macOS Claude Desktop registration, existing SQLite histories and OmniMarket v1 integration.
- Display APR in the client manifests while retaining the previous plugin ID.
- Show elapsed time through the review request separately from the sum of completed turn durations when local measurements are enabled and timestamps are available.

## 0.2.2

- Documented shared installation for Codex, Claude Code and Claude Desktop.

## 0.2.1

- Released the local APR plugin with an inline review card, optional usage measurements and in-place access to earlier reviews.

# APR changelog

## 0.3.3

- Measure task duration from the first selected prompt through the final response. Exclude the wait for APR. Show when Codex started its final answer when available.
- Say “APR” to review the last task inside chat. APR stops if the client cannot display the card. The standalone developer preview stays outside the plugin.
- Fix local Codex plugin discovery and verify card registration through the Codex app server.
- Distinguish user messages from execution turns. Expand tool calls for counts and plain-language explanations.
- Expand the worker count to see new and reused Codex and Claude Code agents, detected Droid and Amp launches, and short assignment summaries.
- Keep optional measurements separate from saved reviews and preserve the OmniMarket v1 format.

## 0.3.0

- Install APR directly from GitHub in Codex or Claude Code. The package now contains its full standalone runtime and local browser form.
- Keep the one-prompt installer, macOS Claude Desktop registration, existing SQLite histories and OmniMarket v1 integration.
- Display APR in the client manifests while retaining the previous plugin ID.
- Show elapsed time through the review request separately from the sum of completed turn durations when local measurements are enabled and timestamps are available.

## 0.2.2

- Documented shared installation for Codex, Claude Code and Claude Desktop.

## 0.2.1

- Released the local APR plugin with an inline review card, optional usage measurements and in-place access to earlier reviews.

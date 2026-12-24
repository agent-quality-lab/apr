# APR changelog

## 0.4.2 alpha

- Keep Claude Code task timing, token counts, and tool counts when a skill adds metadata to the conversation.
- Keep the inline card waiting for slow saves and confirm a successful retry without saving the review twice. A database lock leaves the ticket available to retry.

## 0.4.1 alpha

- Show time in completed turns next to task duration on the main review card. Keep final answer start time in run details.

## 0.4.0 alpha

- Ship one APR plugin with a bundled local MCP server. Retire the separate browser service, capture hooks and duplicate installer.
- Start a fresh `apr-plugin.sqlite` database with one task record and immutable delivery receipts. Previous databases stay on disk without migration.
- Export human ratings and skips for local evaluations. Validate strict v1 exports against OmniMarket and keep partial scores in the APR evaluation format.
- Save one-call deliveries atomically, enforce database access checks, and recover cleanly from malformed MCP requests. The review card is unchanged.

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

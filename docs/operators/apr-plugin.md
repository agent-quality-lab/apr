# APR plugin operations

Use the [one-prompt installer](../../README.md#local-mcp-setup) from a clean public checkout. To install into all three clients on a Mac in one pass, run the following command.

```sh
python3 -I -B install.py codex claude-code claude-desktop
```

The installer registers the current user only. The stable identifier is `apr-inline@apr-local` and the display name is APR. Codex and Claude Code run a bundled stdio server called `apr_inline`. Claude Desktop gets an `APR` entry in `~/Library/Application Support/Claude/claude_desktop_config.json`. When changing an existing Desktop config the installer saves a private copy beside it in `.apr-backups`. Keep backups private.

## GitHub installs

The Codex catalog at `.agents/plugins/marketplace.json` and the Claude Code catalog at `.claude-plugin/marketplace.json` both point to `plugins/apr/`. The folder is self-contained. The one-prompt local installer uses these same catalogs with the historical bundle path. Keep a single source per client. Check the named marketplace before updating. Run the following only if `apr-local` already points to this GitHub repository.

| Client | Refresh the GitHub source | Update the plugin |
| --- | --- | --- |
| Codex | `codex plugin marketplace upgrade apr-local` | `codex plugin add apr-inline@apr-local` |
| Claude Code | `claude plugin marketplace update apr-local` | `claude plugin update apr-inline@apr-local --scope user` |

Codex launches `python3` from PATH with `-I -B ./server.py`. Keep the bare executable name in `mcp.json`. An absolute interpreter path can leave the plugin enabled while Codex rejects the MCP server. The local installer pins the interpreter separately in Claude Code’s `.mcp.json` and the Claude Desktop registration. Use Python 3.11+.

For GitHub installs, run `python3 -I -B install.py settings --telemetry` from a clean checkout to enable local measurements, or `python3 -I -B install.py settings --no-telemetry` to disable them. Settings mode also supports `--data-dir` for existing custom stores. It leaves client registrations and caches alone.

## Upgrades and recovery

- Leave previous installations in place until you have checked saved reviews. The installer accepts the known local trial and its own public bundle. It stops on unknown marketplace locations and conflicting Desktop entries. Check which installation owns a conflict before changing it.
- Use the same stable Python interpreter for repeat installations. The installer checks the installed file inventory and refuses to overwrite local edits. Registration runs separately for each client. If one fails, completed registrations and the checked bundle stay in place. Fix the reported cause and rerun the same command.
- Existing browser links still use the [legacy service](local-mcp.md). Keep its source path and settings. Use the plugin's `show_review` for an existing task ID. Avoid creating a second task for the same work.
- In a new chat, say “APR” after a completed task. If the card tool is missing, stop. Check for `review_task` and `show_review` on `apr_inline` in the host. Never use a browser or shell command to rate a task.

## Data selection

Standalone uses the existing APR SQLite format. The default database is `~/Library/Application Support/Agent Performance Review/reviews.db` on macOS or `$XDG_DATA_HOME/agent-performance-review/reviews.db` on Linux (normally under `~/.local/share`). If only the trial store at `~/.apr-inline/standalone/reviews.db` exists, it stays active. When both stores exist, new tasks go to the public store. APR uses `public:` and `trial:` prefixes to route reads and saves. Ambiguous unqualified IDs fail safely.

An explicit `APR_INLINE_HOME` selects its `standalone` subdirectory. Otherwise `APR_DATA_DIR` takes precedence over the installer's saved `--data-dir` preference. An explicit location limits the plugin to that store. These settings do not move or combine databases. The installer checks the server with isolated temporary data.

## Local usage and privacy

Plugin preferences live in `~/.local/share/apr-plugin/preferences.json`. Use `--telemetry` or `--no-telemetry` when installing or updating. This preference is shared by the installed clients. An explicit `APR_TELEMETRY=1` or `0` in the server environment overrides it. Legacy hooks and other servers have independent settings.

For a requested retrospective review, the agent specifies how many immediately preceding completed turns belong to the work. The default is one. Zero disables measurement for that review. APR requires a matching Codex thread or a bound Claude Code session ID. It reads local session records, excludes the current rating request and writes available aggregate metrics and labels under `measurements/` alongside the database. It does not copy transcripts there. Host availability and turn selection limit coverage. The card separates measured usage from agent-reported details. Keep sensitive material out of task summaries and rubrics. The chat client still processes tool inputs and results.

**Task duration** runs from the first selected prompt (or turn start) through the final response (or last turn completion). It includes pauses between follow-ups and excludes the wait for APR. When Codex records when the final answer began, the card also shows that interval from the first prompt. **Time in completed turns** adds up recorded turn durations without gaps between turns. Older cards can show this sum when task duration is unavailable. Timing requires ordered, timezone-aware boundaries. APR stores durations in milliseconds and leaves timestamps in the session. Reopening a card does not restart timing. Standalone Desktop chats may supply no usable session data.

### Workers and tools

With local measurement enabled, APR counts user messages separately from completed execution turns when the host supplies them. **Tool calls** shows host operations and their frequencies. One operation can run several commands. **Software used** lists additional tools reported by the agent.

**Subagents and workers** counts identifiable Codex and Claude Code workers assigned during the selected turns. Reassigning the same worker counts once. Earlier launches in the same session can supply its name, model and reasoning setting. Direct Droid and Amp CLI requests count when visible. Tool listings and help requests do not count. Launch settings can differ from the eventual runtime. Token totals come from the host session. APR does not add separate worker token estimates.

For `review_task` or `finish_task`, the reviewing agent can supply `worker_notes` with a name such as `codex:checks` or `droid:1`, a short, non-sensitive assignment summary, and known model or effort. APR labels these summaries and distinguishes reported settings from recorded launch data. When no launch is visible for a CLI provider, APR can show separately labeled reports for it. Hidden wrappers and incomplete logs can leave gaps. Without a summary APR may infer a broad category or show that the assignment is unavailable.

APR stores up to 64 worker entries in a local measurement file. Never include prompts, paths, commands or secrets in notes. The parser keeps no raw commands or prompt excerpts. Existing measurements stay unchanged when a review reopens. Worker notes stay outside the OmniMarket v1 review format.

## OmniNode

Standalone maps v1 `goal_met`, `run_overall` and `failure_reasons` to the existing APR `completion`, `overall` and `gap_reasons` fields. Usage measurements stay outside the shared v1 schema. The native adapter accepts an existing OmniMarket store via `Native.from_store`. Native submissions require all four ratings. Standalone requires the overall score and accepts the other ratings when provided.

For an isolated native server, use an interpreter with the OmniMarket APR models available and run `APR_INLINE_BACKEND=native python3 -I -B plugins/apr/server.py`. Its store is under `$APR_INLINE_HOME/native` (default `~/.apr-inline/native`). Use `show_review` in an interactive client with the same interpreter and home. This mode does not synchronize or import standalone data.

## Verification from source

```sh
python3 -B -m unittest discover -s tests
python3 -B scripts/smoke_local_alpha.py
PYTHONPATH=plugins/apr python3 -B -m unittest discover -s plugin_tests
```

The plugin suite exercises disposable host configurations and stores. CLI tests skip when their binaries are unavailable. Run it with an OmniMarket-enabled Python for native coverage. Protocol tests simulate the host. Confirm inline rendering in a new conversation on the target desktop app.

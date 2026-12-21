# APR plugin operations

Use the [one-prompt installer](../../README.md#local-mcp-setup) from a clean public checkout. To install into all three clients on a Mac in one pass, run the following command.

```sh
python3 -I -B install.py codex claude-code claude-desktop
```

The installer registers the current user only. The stable identifier is `apr-inline@apr-local` and the display name is APR. Codex and Claude Code run a bundled stdio server called `apr_inline`. Claude Desktop gets an `APR` entry in `~/Library/Application Support/Claude/claude_desktop_config.json`. When changing an existing Desktop config the installer saves a private copy beside it in `.apr-backups`. Keep backups private.

## Upgrades and recovery

- Leave previous installations in place until you have checked saved reviews. The installer accepts the known local trial and its own public bundle. It stops on unknown marketplace locations and conflicting Desktop entries. Check which installation owns a conflict before changing it.
- Use the same stable Python interpreter for repeat installations. The installer checks the installed file inventory and refuses to overwrite local edits. Registration runs separately for each client. If one fails, completed registrations and the checked bundle stay in place. Fix the reported cause and rerun the same command.
- Existing browser links still use the [legacy service](local-mcp.md). Keep its source path and settings. Use the plugin's `show_review` for an existing task ID. Avoid creating a second task for the same work.
- Run `~/.local/share/apr-plugin/bundle/review` to check prior reviews. The launcher lists finished tasks. It opens a local page with a temporary access key. Keep that URL private. If a chat already loaded older tools, start a fresh session.

## Data selection

Standalone uses the existing APR SQLite format. The default database is `~/Library/Application Support/Agent Performance Review/reviews.db` on macOS or `$XDG_DATA_HOME/agent-performance-review/reviews.db` on Linux (normally under `~/.local/share`). If only the trial store at `~/.apr-inline/standalone/reviews.db` exists, it stays active. When both stores exist, new tasks go to the public store. APR uses `public:` and `trial:` prefixes to route reads and saves. Ambiguous unqualified IDs fail safely.

An explicit `APR_INLINE_HOME` selects its `standalone` subdirectory. Otherwise `APR_DATA_DIR` takes precedence over the installer's saved `--data-dir` preference. An explicit location limits the plugin to that store. These settings do not move or combine databases. The installer checks the server with isolated temporary data.

## Local usage and privacy

Plugin preferences live in `~/.local/share/apr-plugin/preferences.json`. Use `--telemetry` or `--no-telemetry` when installing or updating. This preference is shared by the installed clients. An explicit `APR_TELEMETRY=1` or `0` in the server environment overrides it. Legacy hooks and other servers have independent settings.

For a requested retrospective review, the agent specifies how many immediately preceding completed turns belong to the work. The default is one. Zero disables measurement for that review. APR requires a matching Codex thread or a bound Claude Code session ID. It reads local session records, excludes the current rating request and writes available aggregate metrics and labels under `measurements/` alongside the database. It does not copy transcripts there. Host availability and turn selection limit coverage. The card separates measured usage from agent-reported details. Keep sensitive material out of task summaries and rubrics. The chat client still processes tool inputs and results.

## OmniNode

Standalone maps v1 `goal_met`, `run_overall` and `failure_reasons` to the existing APR `completion`, `overall` and `gap_reasons` fields. Usage measurements stay outside the shared v1 schema. The native adapter accepts an existing OmniMarket store via `Native.from_store`. Native submissions require all four ratings. Standalone requires the overall score and accepts the other ratings when provided.

For an isolated native server, use an interpreter with the OmniMarket APR models available and run `APR_INLINE_BACKEND=native python3 -I -B plugin/server.py`. Its store is under `$APR_INLINE_HOME/native` (default `~/.apr-inline/native`). Use `python3 -I -B local_review.py --native --task ID` with the same interpreter and home for the browser form. This mode does not synchronize or import standalone data.

## Verification from source

```sh
python3 -B -m unittest discover -s tests
python3 -B scripts/smoke_local_alpha.py
PYTHONPATH=plugin python3 -B -m unittest discover -s plugin_tests
```

The plugin suite exercises disposable host configurations and stores. CLI tests skip when their binaries are unavailable. Run it with an OmniMarket-enabled Python for native coverage. Protocol tests simulate the host. Confirm inline rendering in a new conversation on the target desktop app.

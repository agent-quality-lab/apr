#!/usr/bin/env python3
"""Install or upgrade the private APR plugin from a trusted public checkout."""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from installers.claude_plugin_install import install_code
from installers.codex_plugin_install import install_codex
from installers.install_claude import install_desktop

INSTALLERS = {"codex": install_codex, "claude-code": install_code, "claude-desktop": install_desktop}
SOURCE = ROOT / "plugins/apr"
CORE = ("review_store.py", "task_schema.py", "task_store.py")
PLUGIN = ("plugin.json", "mcp.json", ".mcp.json", ".claude-plugin/plugin.json",
          "skills/apr-inline/SKILL.md", "README.md", "server.py", "review.html",
          "standalone.py", "storage.py", "contracts.py", "settings.py", "native.py",
          "usage.py", "telemetry.py", "workers.py", "export_reviews.py")


def copy(source, target):
    if not source.is_file() or source.resolve() != source:
        raise ValueError(f"Unexpected source file {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def inventory(path):
    files = {}
    for item in sorted(path.rglob("*")):
        if item.is_symlink():
            raise ValueError("Symlink in installed bundle")
        if item.is_file() and item != path / ".apr-bundle.json":
            files[str(item.relative_to(path))] = hashlib.sha256(item.read_bytes()).hexdigest()
    return files


def assemble(stage):
    # Only include source files. Never copy a checkout's databases, credentials,
    # hooks, generated output, private settings or unrelated working files.
    for item in PLUGIN:
        copy(SOURCE / item, stage / "plugin" / item)
    for item in CORE:
        copy(SOURCE / "apr_core" / item, stage / "plugin/apr_core" / item)
    copy(ROOT / "LICENSE", stage / "plugin/LICENSE")
    # Use the same catalogs as GitHub, retaining the installed bundle's
    # historical path so existing Desktop configurations keep working.
    for file in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
        path = stage / file
        copy(ROOT / file, path)
        catalog = json.loads(path.read_text())
        entry, = catalog["plugins"]
        if file.startswith(".agents"):
            entry["source"]["path"] = "./plugin"
        else:
            entry["source"] = "./plugin"
        path.write_text(json.dumps(catalog, indent=2) + "\n")
    # Codex requires a bare command or a contained ./ path. Preserve mcp.json
    # verbatim. Only Claude Code uses the installer's absolute interpreter.
    path = stage / "plugin/.mcp.json"
    config = json.loads(path.read_text())
    config["mcpServers"]["apr_inline"]["command"] = sys.executable
    path.write_text(json.dumps(config, indent=2) + "\n")
    (stage / ".apr-bundle.json").write_text(json.dumps(inventory(stage), sort_keys=True))


def check_server(plugin):
    """Check an actual stdio round trip without opening an existing database."""
    codex = json.loads((plugin / "mcp.json").read_text())["mcpServers"]["apr_inline"]
    if codex["command"] != "python3" or codex["args"] != ["-I", "-B", "./server.py"]:
        raise ValueError("Unexpected Codex APR launch command")
    requests = [("initialize", {"protocolVersion": "2025-11-25", "clientInfo": {"name": "apr-check"},
                  "capabilities": {"extensions": {"io.modelcontextprotocol/ui": {}}}}),
                ("tools/list", {}), ("resources/list", {}),
                ("tools/call", {"name": "review_task", "arguments": {
                    "request_id": "install-check", "category": "other", "title": "Sample",
                    "goal": "Check setup", "success_criteria": ["Card returned"],
                    "result": "Server responded", "completed_turns": 0}})]
    lines = "".join(json.dumps(dict(jsonrpc="2.0", id=n, method=m, params=p)) + "\n"
                    for n, (m, p) in enumerate(requests))
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, APR_INLINE_HOME=tmp, APR_INLINE_BACKEND="standalone", APR_TELEMETRY="0")
        reply = subprocess.run([codex["command"], *codex["args"]], cwd=plugin,
                               input=lines, env=env, capture_output=True, text=True,
                               timeout=20, check=True)
    results = [json.loads(line)["result"] for line in reply.stdout.splitlines()]
    tools = {tool["name"]: tool for tool in results[1]["tools"]}
    if (tools["review_task"]["_meta"]["ui"]["resourceUri"] != results[2]["resources"][0]["uri"]
            or results[3].get("isError") or results[3]["_meta"]["card"]["status"] != "awaiting_review"):
        raise ValueError("APR server self-check failed")


def configure(base, args):
    path = base / "preferences.json"
    if path.is_symlink():
        raise ValueError("Unexpected preferences symlink")
    prefs = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(prefs, dict):
        raise ValueError("Invalid APR preferences")
    if args.telemetry is not None:
        prefs["telemetry"] = args.telemetry
    if args.data_dir:
        location = Path(args.data_dir).expanduser()
        from plugins.apr.apr_core.review_store import check_database, history_version
        try:
            db = check_database(location, "reviews.db")
            if location.resolve().is_relative_to((base / "bundle").resolve()):
                raise ValueError("Managed plugin directory")
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                history_version(conn)
        except (OSError, ValueError, sqlite3.Error):
            raise ValueError("--data-dir requires a private, absolute APR history directory "
                             "outside the installed bundle") from None
        prefs["data_dir"] = str(location)
    return prefs


def install(args):
    base = Path.home() / ".local/share/apr-plugin"
    if base.is_symlink():
        raise ValueError("Unexpected APR installation symlink")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if base.stat().st_mode & 0o077:
        raise ValueError("APR installation directory must be private")
    lock = os.open(base / "install.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        prefs = configure(base, args)
        if args.hosts == ["settings"]:
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                f = Path(tmp) / "preferences.json"
                f.write_text(json.dumps(prefs) + "\n")
                f.replace(base / "preferences.json")
            print("Local measurements:", "enabled" if prefs.get("telemetry") else "off")
            return
        bundle = base / "bundle"
        if bundle.is_symlink() or (bundle.exists() and (
                not (bundle/".apr-bundle.json").is_file() or
                inventory(bundle) != json.loads((bundle/".apr-bundle.json").read_text()))):
            raise ValueError("Existing bundle is unmanaged or changed. Inspect it before upgrading.")
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "new"
            assemble(stage)
            check_server(stage / "plugin")
            same = bundle.exists() and inventory(bundle) == inventory(stage)
            if bundle.exists() and not same:
                def version(directory):
                    return json.loads((directory / "plugin/plugin.json").read_text())["version"]
                if version(bundle) == version(stage):
                    raise ValueError("Build or Python path changed for the same APR version. "
                                     "Use the original interpreter and the published checkout.")
            f = Path(tmp) / "preferences.json"
            f.write_text(json.dumps(prefs) + "\n")
            # Activate the checked bundle and preferences before registering any host.
            # Keep the previous build outside the staging directory until activation succeeds.
            previous = base / ".previous"
            if previous.exists() or previous.is_symlink():
                raise ValueError("Interrupted installation. Inspect the .previous directory before retrying.")
            if not same and bundle.exists():
                bundle.rename(previous)
            try:
                if not same:
                    stage.rename(bundle)
                f.replace(base / "preferences.json")
            except BaseException:
                if not same and bundle.exists():
                    bundle.rename(stage)
                if previous.exists():
                    previous.rename(bundle)
                raise
            if previous.exists():
                shutil.rmtree(previous)

        # Each CLI commits its own settings. Never roll the shared bundle back
        # underneath a successful registration if another host fails.
        completed = []
        for host in dict.fromkeys(args.hosts):
            try:
                status = INSTALLERS[host](bundle)
            except Exception as exc:
                done = ", ".join(completed) or "none"
                raise RuntimeError(f"{host} registration failed. Completed hosts: {done}. "
                                   f"The verified bundle and preferences remain installed. "
                                   f"Resolve the error and rerun the installer. {exc}") from exc
            completed.append(host)
            print(host, status)
    finally:
        os.close(lock)
    print("APR local server verified. Reviews and old links remain in place.")
    print("Local measurements:", "enabled" if prefs.get("telemetry") else "off")
    print("Start a new session. Fully restart Claude Desktop if updated. Say “Rate this task”.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hosts", nargs="+", choices=(*INSTALLERS, "settings"))
    parser.add_argument("--telemetry", action=argparse.BooleanOptionalAction, default=None,
                        help="Opt in or out of local usage measurement on requested reviews")
    parser.add_argument("--data-dir", help="Select a previously customized public APR database directory")
    args = parser.parse_args()
    if sys.version_info < (3, 11) or sys.platform not in ("darwin", "linux"):
        parser.error("Use Python 3.11+ on macOS or Linux")
    if "settings" in args.hosts and (args.hosts != ["settings"] or
                                      (args.telemetry is None and not args.data_dir)):
        parser.error("Use settings alone with --telemetry, --no-telemetry or --data-dir")
    if "claude-desktop" in args.hosts and sys.platform != "darwin":
        parser.error("Claude Desktop registration is supported on macOS")
    for host, cli in (("codex", "codex"), ("claude-code", "claude")):
        if host in args.hosts and not shutil.which(cli):
            parser.error(f"Install {cli} on your PATH first")
    os.umask(0o077)
    try:
        install(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"APR installation could not finish. {exc}\n")


if __name__ == "__main__":
    main()

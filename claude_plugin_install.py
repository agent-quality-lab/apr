"""Register the bundled local marketplace and install APR for Claude Code."""
import json
from pathlib import Path
import shutil
import subprocess


PLUGIN = "apr-inline@apr-local"


def install_code(bundle: Path):
    bundle = Path(bundle).expanduser().resolve()
    marketplace = json.loads((bundle / ".claude-plugin/marketplace.json").read_text())
    manifest = json.loads((bundle / "plugin/.claude-plugin/plugin.json").read_text())
    entries = marketplace.get("plugins", [])
    if (marketplace.get("name") != "apr-local" or manifest.get("name") != "apr-inline"
            or not isinstance(manifest.get("version"), str) or not manifest["version"]
            or not isinstance(entries, list) or len(entries) != 1
            or entries[0].get("name") != "apr-inline" or entries[0].get("source") != "./plugin"):
        raise ValueError("Unexpected APR marketplace contents")
    cli = shutil.which("claude")
    if not cli:
        raise RuntimeError("Claude Code CLI was not found")

    def run(*args):
        result = subprocess.run([cli, "plugin", *args], capture_output=True, text=True,
                                timeout=60, stdin=subprocess.DEVNULL)
        if result.returncode:
            raise RuntimeError("Claude Code plugin command failed: " + (result.stderr or result.stdout).strip())
        return result.stdout

    markets = json.loads(run("marketplace", "list", "--json"))
    plugins = json.loads(run("list", "--json"))
    matches = [m for m in markets if m.get("name") == "apr-local"]
    if len(matches) > 1 or (matches and (matches[0].get("source") != "directory"
                                      or Path(matches[0].get("path", "")).resolve() != bundle)):
        raise ValueError("An unrelated apr-local marketplace already exists")
    existing = [p for p in plugins if p.get("id") == PLUGIN]
    if len(existing) > 1 or (existing and existing[0].get("scope") != "user"):
        raise ValueError("APR is already installed at a conflicting scope")
    if not matches and existing:
        raise ValueError("APR plugin exists without its expected marketplace")
    if not matches:
        run("marketplace", "add", str(bundle), "--json")
    if existing:
        run("marketplace", "update", "apr-local")
        run("update", PLUGIN, "--scope", "user", "--json")
    else:
        try:
            run("install", PLUGIN, "--scope", "user", "--json")
        except Exception:
            if not matches and not any(p.get("id", "").endswith("@apr-local")
                                       for p in json.loads(run("list", "--json"))):
                run("marketplace", "remove", "apr-local")
            raise
    installed = [p for p in json.loads(run("list", "--json")) if p.get("id") == PLUGIN]
    if (len(installed) != 1 or installed[0].get("scope") != "user"
            or installed[0].get("version") != manifest["version"]
            or type(installed[0].get("enabled")) is not bool):
        raise RuntimeError("Claude Code did not confirm the expected APR plugin version and state")
    if existing and installed[0]["enabled"] != existing[0].get("enabled"):
        raise RuntimeError("Claude Code changed the APR plugin enabled state")
    return ("updated" if existing else "installed") + (" (disabled)" if not installed[0]["enabled"] else "")

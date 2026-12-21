"""Safely register APR in the macOS Claude Desktop local MCP configuration."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile


def trusted_python(command, interpreter):
    if not isinstance(command, str) or not Path(command).is_absolute():
        return False
    try:
        if os.path.samefile(command, interpreter):
            return True
    except OSError:
        pass
    return bool(re.fullmatch(r"/(?:opt/homebrew|usr/local)/(?:bin/python3(?:\.\d+)?|opt/python@3\.\d+/bin/python3(?:\.\d+)?)", command))


def install(config, plugin, interpreter):
    config, plugin, interpreter = Path(config), Path(plugin), Path(interpreter)
    if config.is_symlink() or not (plugin / "server.py").is_file():
        raise ValueError("Expected regular configuration and APR server paths")
    entry = {"command": str(interpreter), "args": ["-I", "-B", str(plugin / "server.py")],
             "env": {"APR_DESKTOP": "claude"}}
    original = config.read_bytes() if config.exists() else None
    settings = json.loads(original) if original is not None else {}
    if not isinstance(settings, dict):
        raise ValueError("Claude configuration must be an object")
    servers = settings.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("Claude mcpServers must be an object")
    if any(name != "APR" and name.casefold() in {"apr", "apr_inline", "apr-inline"} for name in servers):
        raise ValueError("Check for an existing APR registration before installing")
    old = servers.get("APR")
    if old == entry:
        return "already installed"
    trial_args = ["-I", "-B", str(Path.home() / "Developer/apr-inline-local/plugin/server.py")]
    trial = (isinstance(old, dict) and set(old) == {"command", "args", "env"}
             and trusted_python(old["command"], interpreter) and old["args"] == trial_args
             and old["env"] == {"APR_TELEMETRY": "1", "APR_DESKTOP": "claude"})
    public = (isinstance(old, dict) and set(old) == {"command", "args", "env"}
              and trusted_python(old["command"], interpreter) and old["args"] == entry["args"]
              and old["env"] == entry["env"])
    if "APR" in servers and not (trial or public):
        raise ValueError("A different server is already registered as APR")
    servers["APR"] = entry
    config.parent.mkdir(parents=True, exist_ok=True)
    # Keep a private, uniquely named recovery copy, never inside the source bundle.
    if original is not None:
        backup_dir = config.parent / ".apr-backups"
        if backup_dir.is_symlink():
            raise ValueError("Backup directory must not be a symlink")
        backup_dir.mkdir(mode=0o700, exist_ok=True)
        if not backup_dir.is_dir() or (backup_dir.stat().st_mode & 0o077):
            raise ValueError("Backup directory must be private")
        fd, backup = tempfile.mkstemp(dir=backup_dir, prefix="claude-config-", suffix=".json")
        with os.fdopen(fd, "wb") as f:
            f.write(original)
            f.flush()
            os.fsync(f.fileno())
    fd, temp = tempfile.mkstemp(dir=config.parent, prefix=".apr-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if config.is_symlink() or (config.read_bytes() if config.exists() else None) != original:
            raise RuntimeError("Claude settings changed during installation")
        os.replace(temp, config)
    finally:
        Path(temp).unlink(missing_ok=True)
    return "upgraded" if trial or public else "installed"


def install_desktop(bundle: Path):
    bundle = Path(bundle).expanduser().resolve()
    config = Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"
    return install(config, bundle / "plugin", Path(sys.executable))


if __name__ == "__main__":
    raise SystemExit("Use python3 -I -B install.py claude-desktop from the repository root.")

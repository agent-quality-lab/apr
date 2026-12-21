#!/usr/bin/env python3
"""Register this APR checkout and its review skill in a local coding agent."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

NAME = "agent-performance-review"
ROOT = Path(__file__).resolve().parent


def register_mcp(host, cli, launch):
    command = [cli, "mcp"]
    get = [*command, "get", NAME]
    if host == "codex":
        get.append("--json")
    current = subprocess.run(get, capture_output=True, text=True, timeout=30)
    if current.returncode == 0:
        if host == "codex":
            config = json.loads(current.stdout)
            transport = config["transport"]
            matches = (
                config["enabled"]
                and transport["type"] == "stdio"
                and transport["command"] == launch[0]
                and transport["args"] == launch[1:]
            )
        else:
            lines = current.stdout.splitlines()
            matches = all(line in lines for line in (
                "  Scope: User config (available in all your projects)",
                "  Type: stdio",
                f"  Command: {launch[0]}",
                f"  Args: {' '.join(launch[1:])}",
            ))
        if matches:
            print(f"APR is already registered in {host}.", flush=True)
            return
        raise ValueError(f"{host} already has a different {NAME} entry. "
                         "Inspect it before replacing it.")

    # A config or CLI error must not be mistaken for a missing entry.
    if "No MCP server named" not in current.stderr + current.stdout:
        raise ValueError((current.stderr or current.stdout).strip()
                         or f"Could not read {host} MCP configuration.")
    add = [*command, "add"]
    if host == "claude-code":
        add.extend(("--scope", "user", "--transport", "stdio"))
    subprocess.run([*add, NAME, "--", *launch], check=True, timeout=30)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=("codex", "claude-code"))
    host = parser.parse_args().host
    if os.name != "posix" or sys.version_info < (3, 11):
        parser.error("APR requires a Unix-like system and Python 3.11 or newer.")
    cli_name = "codex" if host == "codex" else "claude"
    cli = shutil.which(cli_name)
    if cli is None:
        parser.error(f"Install {cli_name} and make it available on PATH first.")

    home = Path.home()
    if host == "codex":
        skills = home / ".agents" / "skills"
    else:
        config_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
        skills = config_dir.expanduser() / "skills"
    source = ROOT / "skill" / NAME
    target = skills / NAME

    try:
        if target.is_symlink():
            raise ValueError(f"An existing skill uses a symlink at {target}. Inspect it first.")
        if target.exists():
            if not all((target / file.relative_to(source)).is_file()
                       and (target / file.relative_to(source)).read_bytes() == file.read_bytes()
                       for file in source.rglob("*") if file.is_file()):
                raise ValueError(f"A different skill exists at {target}. Back it up before retrying.")

        launch = [sys.executable, "-I", str(ROOT / "mcp_server.py")]
        register_mcp(host, cli, launch)
        if not target.exists():
            shutil.copytree(source, target)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"APR setup could not finish. {error}\n")

    print(f"APR is ready in {host}. Start a new session and say “Review this task” "
          "with your next request.")


if __name__ == "__main__":
    main()

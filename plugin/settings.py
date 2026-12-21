"""Machine-local preferences shared by the installed launcher and cached plugins."""
import json
import os
from pathlib import Path

def preferences():
    path = Path.home() / ".local/share/apr-plugin/preferences.json"
    if path.is_symlink():
        raise ValueError("Unsafe APR preferences path")
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Invalid APR preferences")
    return value


def measurements_enabled():
    if "APR_TELEMETRY" in os.environ:
        return os.environ["APR_TELEMETRY"] == "1"
    try:
        return preferences().get("telemetry") is True
    except (OSError, ValueError):
        return False

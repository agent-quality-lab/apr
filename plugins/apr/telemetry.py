"""Optional on-request measurements. Never select a session by modification time."""
import hashlib
import json
import math
import os
import re
import stat
import tempfile
from pathlib import Path

from usage import collect
from workers import clean_workers
from settings import measurements_enabled

SESSION = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,119}")
COUNTERS = ("turns", "user_messages", "worker_count", "input_tokens", "output_tokens", "total_tokens", "cached_input_tokens",
            "cache_creation_tokens", "reasoning_output_tokens", "duration_ms", "completion_ms", "answer_start_ms", "tool_calls", "subagent_calls", "retry_events")


def _session(root, pattern, identity):
    if not isinstance(identity, str) or not SESSION.fullmatch(identity):
        return None
    root = root.resolve(strict=True)
    matches = list(root.glob(pattern.format(identity)))
    if len(matches) != 1:
        return None
    candidate = matches[0]
    if (candidate.resolve() != candidate or not candidate.is_file()
            or candidate.stat().st_uid != os.getuid()):
        return None
    return candidate


def _label(value):
    return (isinstance(value, str) and LABEL.fullmatch(value)
            and not value.lower().startswith(("sk-", "ghp_", "xox", "github_pat_", "eyj")))


def _clean(values):
    data = {k: values[k] for k in COUNTERS if type(values.get(k)) in (int, float)
            and 0 <= values[k] <= 2**53-1 and math.isfinite(values[k])}
    for key in ("models", "tools"):
        names = [s for s in values.get(key, []) if _label(s)]
        if names:
            data[key] = names[:64]
    counts = values.get("tool_counts")
    if isinstance(counts, dict):
        data["tool_counts"] = {n: counts[n] for n in data.get("tools", [])
                               if type(counts.get(n)) is int and counts[n] > 0}
    if "worker_count" in data:
        data["workers"] = clean_workers(values.get("workers"))
    if _label(values.get("effort")):
        data["effort"] = values["effort"]
    return data


def measure(client, meta, turns):
    """Accept identity from the host transport only, never from tool arguments."""
    if not turns or not measurements_enabled():
        return {}
    try:
        if client == "codex-mcp-client":
            source = "codex"
            root = Path(os.environ.get("CODEX_HOME", Path.home()/".codex"))
            path = _session(root/"sessions", "*/*/*/rollout-*-{}.jsonl", meta.get("threadId"))
        elif os.environ.get("CLAUDE_CODE_SESSION_ID") and client in ("claude-code", "claude-cli"):
            source = "claude-code"
            root = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home()/".claude"))
            path = _session(root/"projects", "*/{}.jsonl", os.environ["CLAUDE_CODE_SESSION_ID"])
        else:
            return {}
        if not path:
            return {}
        raw = collect(path, source, turns, require_open=True)
        if not raw:
            return {}
        return dict(_clean(raw), source=source, scope=raw["scope"])
    except (OSError, TypeError, ValueError, OverflowError, LookupError, AttributeError, RuntimeError):
        return {}


class Measurements:
    """Store aggregate measurements and short worker notes outside the v1 schema."""
    def __init__(self, directory):
        self.directory = directory / "measurements"

    def _file(self, task_id):
        if self.directory.is_symlink():
            raise ValueError("Invalid measurements directory")
        return self.directory / (hashlib.sha256(task_id.encode()).hexdigest() + ".json")

    def record(self, task_id, data):
        if not data:
            return
        try:
            if data.get("source") not in ("codex", "claude-code") or data.get("scope") not in ("turn", "task"):
                return
            data = dict(_clean(data), source=data["source"], scope=data["scope"])
            dest = self._file(task_id)
            self.directory.mkdir(mode=0o700, exist_ok=True)
            info = self.directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                return
            with tempfile.NamedTemporaryFile(dir=self.directory, mode="w", encoding="utf-8") as f:
                json.dump(data, f, allow_nan=False, ensure_ascii=False)
                f.flush()
                os.link(f.name, dest)  # A retry cannot replace the original measurement.
        except (OSError, TypeError, ValueError):
            pass  # A missing measurement must never lose a review.

    def read(self, task_id):
        try:
            path = self._file(task_id)
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_size > 131072
                    or info.st_uid != os.getuid() or info.st_nlink != 1):
                return None
            data = json.loads(path.read_text(encoding="utf-8"))
            if (data["source"] in ("codex","claude-code") and data["scope"] in ("turn","task")):
                return dict(_clean(data), source=data["source"], scope=data["scope"])
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            pass
        return None

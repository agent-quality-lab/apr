"""Reduce delegation events to local display metadata. Never save command lines or prompts."""
import ast
import json
import re
import shlex
from pathlib import PurePath

MAX_WORKERS = 64
PROVIDERS = ("codex", "claude-code", "droid", "amp")
_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}(?:/[A-Za-z0-9][A-Za-z0-9_.+-]{0,63})?")
_SECRET = re.compile(r"(?i)(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-|eyJ|AKIA|password|secret|token=|bearer |https?://|@|[/\\]Users[/\\]|[\w-]{36,})")
# Only literal command strings inside recognized tool calls. Never evaluate shell or JS.
_COMMAND = re.compile(r"""\btools\.exec_command\s*\(\s*\{\s*["']?cmd["']?\s*:\s*(['"`])((?:\\.|(?!\1)[^\\])*)\1""", re.S)


def label(value):
    if isinstance(value, str) and _SAFE.fullmatch(value) and not _SECRET.search(value):
        return value
    return ""


def clean_summary(value):
    if (not isinstance(value, str) or len(value) > 160 or _SECRET.search(value)
            or not value.isprintable() or any(c in value for c in "/\\`<>={}")):
        return ""
    return value.strip()


# Safe fallback when the reviewing agent supplies no task-specific description.
# Output only fixed phrases. No extracted user or repository text leaves this function.
_TOPICS = (
    (r"marketplace|catalogs?", "plugin installation and discovery"),
    (r"telemetry|usage\.py|elapsed_ms|token count", "usage and timing measurements"),
    (r"review\.html|user interface|layout|review card", "the review interface"),
    (r"sqlite|database|migration", "data storage and migration"),
    (r"authenticat|security|permissions", "access controls"),
    (r"readme|documentation", "the documentation"),
    (r"tests?|regression", "the tests"),
    (r"pull request|code review|review the (?:code|diff)", "the code changes"),
)


def assignment(prompt):
    if not isinstance(prompt, str):
        return ""
    text = prompt[:12000].lower()
    if not any(c.isspace() for c in text):
        return ""
    action = ("Check" if re.search(r"read.only|^review\b|^audit\b|^verify\b", text)
              else "Work on")
    for pattern, topic in _TOPICS:
        if re.search(pattern, text):
            return f"{action} {topic}."
    return ""


def _option(argv, *flags):
    for i, word in enumerate(argv):
        if word == "--":
            break
        flag, equals, value = word.partition("=")
        if flag in flags:
            return value if equals else (argv[i+1] if i+1 < len(argv) else "")
    return ""


def _commands(name, args, code):
    if name in ("Bash", "bash", "shell", "shell_command", "exec_command"):
        command = args.get("cmd") or args.get("command")
        if isinstance(command, str):
            yield command
        elif isinstance(command, list) and all(isinstance(x, str) for x in command):
            yield command[-1] if len(command) >= 3 and command[-2] in ("-c", "-lc") else shlex.join(command)
    elif name == "exec" and isinstance(code, str):
        for match in _COMMAND.finditer(code[:65536]):
            quote, body = match.groups()
            if quote == "`":
                yield body
            else:
                try:
                    yield ast.literal_eval(quote + body + quote)
                except (SyntaxError, ValueError):
                    continue


def _cli(command):
    if not isinstance(command, str) or len(command) > 65536:
        return
    try:
        args = shlex.split(command, comments=True)
    except ValueError:
        return
    if args and args[0] == "env":
        args.pop(0)
    while args and re.match(r"^[a-zA-Z_]\w*=", args[0]):
        args.pop(0)
    if not args or "--help" in args or "--version" in args:
        return
    provider = PurePath(args[0]).name
    if provider == "droid" and args[1:2] == ["exec"]:
        model = _option(args, "--model", "-m")
        effort = _option(args, "--reasoning-effort", "-r")
        resume = _option(args, "--session-id", "-s")
    elif provider == "amp" and any(x in ("-x", "-ox", "--execute") or x.startswith("--execute=") for x in args):
        model = _option(args, "--model")
        effort = _option(args, "--effort")
        resume = ""
    else:
        return
    return provider, model, effort, resume


def _parameters(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
            if isinstance(value, dict):
                return value
        except (ValueError, RecursionError):
            pass
    return {}


class Delegations:
    """Keep transient worker identities across turns. Count only selected assignments."""

    def __init__(self):
        self.known = {}
        self.pending = {}
        self.seq = 0

    def capture(self, turn, name, raw, call_id=None, code=None):
        if not isinstance(name, str):
            return
        name = name.split(".")[-1]
        if name not in ("spawn_agent", "followup_task", "send_input", "Agent", "Task",
                        "exec", "Bash", "bash", "shell", "shell_command", "exec_command"):
            return
        args = _parameters(raw)
        if name in ("spawn_agent", "followup_task", "send_input"):
            reuse = name != "spawn_agent"
            target = (args.get("target") or args.get("id")) if reuse else args.get("task_name")
            self.add(turn, "codex", target, args.get("model"), args.get("reasoning_effort"),
                     args.get("message"), reuse, call_id)
        elif name in ("Agent", "Task"):
            resume = args.get("resume")
            self.add(turn, "claude-code", resume or args.get("name"), args.get("model"),
                     args.get("effort"), args.get("description") or args.get("prompt"), bool(resume), call_id)
        else:
            for command in _commands(name, args, code):
                cli = _cli(command)
                if cli:
                    provider, model, effort, resume = cli
                    self.add(turn, provider, resume, model, effort, command, bool(resume), call_id)

    def add(self, turn, provider, target, model, effort, prompt, reuse, call_id):
        target = target.removeprefix("/root/") if isinstance(target, str) else ""
        key = (provider, target)
        prior = self.known.get(key) if reuse and target else None
        if not prior:
            self.seq += 1
            prior = dict(identity=self.seq, provider=provider, model=label(model), effort=label(effort),
                         name=label(target) if not reuse and provider in ("codex", "claude-code") else "")
            if target:
                self.known[key] = prior
        item = dict(prior, reused=reuse, summary=assignment(prompt))
        turn.setdefault("delegations", []).append(item)
        if isinstance(call_id, str) and call_id:
            self.pending.setdefault(call_id, []).append(item)

    def result(self, call_id, output, failed=False):
        if not isinstance(call_id, str):
            return
        items = self.pending.pop(call_id, [])
        if not items:
            return
        data = _parameters(output)
        for item in items:
            if failed or data.get("error") or data.get("isError") or data.get("status") in ("failed", "errored"):
                item["failed"] = True
                continue
            for field in ("agent_id", "agentId", "task_name"):
                alias = data.get(field)
                if isinstance(alias, str) and alias:
                    self.known[(item["provider"], alias.removeprefix("/root/"))] = item


def aggregate(turns):
    workers = {}
    for turn in turns:
        for item in turn.get("delegations", []):
            if item.get("failed"):
                continue
            key = item["identity"]
            if key not in workers:
                workers[key] = dict(provider=item["provider"], reused=item["reused"],
                                    assignments=0, model=item["model"], effort=item["effort"],
                                    name=item["name"], summary="")
            workers[key]["assignments"] += 1
            if item["summary"]:
                workers[key]["summary"] = item["summary"]
    return {"worker_count": len(workers), "workers": list(workers.values())[:MAX_WORKERS]}


def clean_workers(rows):
    if not isinstance(rows, list):
        return []
    result = []
    for row in rows[:MAX_WORKERS]:
        if not isinstance(row, dict) or row.get("provider") not in PROVIDERS:
            continue
        count = row.get("assignments")
        result.append(dict(provider=row["provider"], name=label(row.get("name")),
                           model=label(row.get("model")), effort=label(row.get("effort")),
                           reused=row.get("reused") is True, reported=row.get("reported") is True,
                           reported_only=row.get("reported_only") is True,
                           reported_config=row.get("reported_config") is True,
                           assignments=count if type(count) is int and count > 0 else 1,
                           summary=clean_summary(row.get("summary"))))
    return result


def annotate(stats, notes):
    """Keep agent-written notes distinguishable from observed launch metadata."""
    if not notes or "worker_count" not in stats:
        return
    workers = stats["workers"]
    counts = {}
    for worker in workers:
        provider = worker["provider"]
        counts[provider] = counts.get(provider, 0) + 1
        key = provider + ":" + (worker["name"] or str(counts[provider]))
        note = next((n for n in notes if n["name"] == key), None)
        if note and clean_summary(note["summary"]):
            worker.update(summary=note["summary"].strip(), reported=True)
            for field in ("model", "effort"):
                if not worker.get(field) and label(note.get(field)):
                    worker[field] = note[field]
                    worker["reported_config"] = True
    # A CLI wrapper may appear only as an opaque exec. Allow separately labelled
    # reports for that provider only when no measured workers could be duplicated.
    for note in notes:
        provider, _, name = note["name"].partition(":")
        summary = clean_summary(note["summary"])
        if (provider not in ("amp", "droid") or provider in counts or not summary
                or len(workers) >= MAX_WORKERS or not name.isdigit()):
            continue
        workers.append(dict(provider=provider, name="", model=label(note.get("model")),
                            effort=label(note.get("effort")), summary=summary,
                            assignments=1, reused=False, reported=True, reported_only=True))
        stats["worker_count"] += 1

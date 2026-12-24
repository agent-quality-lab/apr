"""APR. Local stdio MCP App with an isolated store per backend."""
import json
import os
import secrets
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from contracts import START, FINISH, TASK, SUBMIT, REVIEW, SCORES, obj, validate

from apr_core.review_store import StoreError, ensure_private_dir
from apr_core.task_schema import reject_credentials, is_credential_key
from telemetry import Measurements, measure
from workers import annotate

URI = "ui://apr/review-v9.html"
NO_UI = ("APR needs the inline plugin UI. Start a fresh chat with APR enabled in a client "
         "that supports interactive cards. Stop here. Do not open an external form or run commands.")
MIME = "text/html;profile=mcp-app"
RESOURCE = dict(uri=URI, name="Task review", mimeType=MIME)
VERSION = "0.4.2"
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def tool(name, description, schema, read=False, meta=None):
    item = dict(name=name, description=description, inputSchema=schema,
                annotations=dict(readOnlyHint=read, destructiveHint=False, openWorldHint=False))
    if meta:
        item["_meta"] = meta
    return item


TOOLS = [
    tool("review_task", "When the user says APR alone or asks to rate this task, open the APR card in chat once. "
         "Summarize the task in this conversation, including gaps. Use a unique request_id per delivery. "
         "Include only known model and tools in run_details. Measurements default to the previous "
         "completed turn. Include worker_notes for delegated assignments, including reused agents and external workers. Never submit scores. Reopen an existing card with show_review.",
         REVIEW, meta={"ui": {"resourceUri": URI, "visibility": ["model", "app"]},
                       "openai/outputTemplate": URI}),
    tool("start_task", "Opt in one task for local APR. For late review set baseline_missing true. "
         "Use a unique request_id and reuse it for identical retries.", START),
    tool("finish_task", "Record delivery for an opted-in task. Never rates it. "
         "Use the same event_id on retry. Next call show_review.", FINISH),
    tool("show_review", "Display the human review card for a finished task or reopen a saved review.",
         obj({"task_id": TASK}), True, {"ui": {"resourceUri": URI, "visibility": ["model", "app"]},
                                       "openai/outputTemplate": URI}),
    tool("submit_review", "Only the reviewer can save or skip via the card.", SUBMIT,
         meta={"ui": {"visibility": ["app"]}, "openai/widgetAccessible": True}),
]
SCHEMAS = {t["name"]: t["inputSchema"] for t in TOOLS}


def response(text, data=None, meta=None, error=False):
    result = {"content": [{"type": "text", "text": text}], "isError": error}
    if data is not None:
        result["structuredContent"] = data
    if meta is not None:
        result["_meta"] = meta
    return result


def summary(card):
    return {field: card[field] for field in ("task_id", "status", "revision")}


def open_backend(mode):
    if mode == "standalone":
        from storage import open_standalone
        return open_standalone()
    if mode != "native":
        raise ValueError("Unknown mode")
    from native import Native, native_directory
    directory = native_directory()
    ensure_private_dir(directory)
    backend = Native(directory)
    backend.measurements = Measurements(directory)
    return backend


@dataclass
class ReviewTicket:
    task_id: str
    revision: int
    expires_at: float
    receipt: tuple[dict, dict] | None = None


class App:
    def __init__(self, mode="standalone"):
        if mode not in ("native", "standalone"):
            raise ValueError("Unknown backend")
        self.mode = mode
        self.backend = None
        self.tickets: dict[str, ReviewTicket] = {}
        self.initialized = False
        self.inline = False
        self.client = ""

    def show(self, task_id):
        if not self.inline:
            return response(NO_UI, error=True)
        card = self.backend.get(task_id)
        if not card or card["status"] == "in_progress":
            return response("Finish the task before opening its review.", error=True)
        task_id = card["task_id"]
        fields = ("title", "goal", "success_criteria", "runtime", "baseline_missing", "baseline_source",
                  "result", "run_details", "review")
        view = {**summary(card), **{k: card.get(k) for k in fields}, "mode": self.mode}
        store = getattr(self.backend, "measurements", None)
        if store:
            view["telemetry"] = store.read(task_id)
        ticket = ""
        if not card.get("review"):
            now = time.monotonic()
            self.tickets = {k:v for k,v in self.tickets.items() if v.expires_at > now}
            if len(self.tickets) >= 128:
                self.tickets.pop(next(iter(self.tickets)))
            ticket = secrets.token_urlsafe(32)
            self.tickets[ticket] = ReviewTicket(task_id, card["revision"], now + 3600)
        return response("APR review ready.", summary(card), {"card": view, "ticket": ticket})

    def submit(self, ticket, submission):
        grant = self.tickets.get(ticket)
        if grant and grant.expires_at > time.monotonic():
            if grant.receipt is None:
                return self._save_review(grant, submission)
            saved_submission, result = grant.receipt
            if saved_submission == submission:
                return result
        return response("Review expired. Reopen this task to check its current state.", error=True)

    def _save_review(self, grant, submission):
        task_id, revision = grant.task_id, grant.revision
        current = self.backend.get(task_id)
        if (current.get("review") or current["revision"] != revision or
                submission.get("revision", revision) != revision):
            return response("This task changed. Reopen the review before saving.", error=True)
        skip = submission.get("skip") is True
        if not skip:
            if (submission["goal_met"] == "no") != bool(submission.get("failure_reasons")):
                return response("Choose a reason only when the goal was missed.", error=True)
            if self.mode == "native" and set(submission["ratings"]) != set(SCORES):
                return response("OmniMarket requires all four ratings.", error=True)
        if self.mode == "standalone":
            saved = self.backend.submit(task_id, submission, expected_revision=revision)
        else:
            saved = self.backend.submit(task_id, submission)
        if not skip and not saved.get("review"):
            return response("Save unconfirmed. Reopen this task.", error=True)
        result = response("Review skipped." if skip else "Review saved locally.",
                          {**summary(saved), "action": "skipped" if skip else "saved"})
        grant.receipt = (submission, result)
        return result

    def deliver(self, args, meta, turns, notes):
        store = getattr(self.backend, "measurements", None)
        stats = {}
        if store and turns and self.backend.get(args["task_id"])["status"] == "in_progress":
            stats = measure(self.client, meta, turns)
        saved = self.backend.finish(args)
        if stats:
            annotate(stats, notes)
            store.record(saved["task_id"], stats)
        return saved

    def review_task(self, args, meta):
        start = {k: v for k, v in args.items() if k in START["properties"]}
        start.update(baseline_missing=True, baseline_source="agent-reported")
        if "runtime" not in start:
            runtimes = {"codex-mcp-client": "Codex", "claude-ai": "Claude Desktop",
                        "claude-code": "Claude Code", "claude-cli": "Claude Code"}
            desktop = os.environ.get("APR_DESKTOP") == "claude"
            start["runtime"] = "Claude Desktop" if desktop else runtimes.get(self.client, "MCP")
        finish = {k: args[k] for k in ("result", "interrupted", "run_details") if k in args}
        finish["event_id"] = args["request_id"]
        turns, notes = args.get("completed_turns", 1), args.get("worker_notes", [])
        if self.mode == "standalone":
            task, first = self.backend.record_delivery(start, finish)
            # A replay or a later delivery must never attach new measurements.
            if first and turns:
                stats = measure(self.client, meta, turns)
                if stats:
                    annotate(stats, notes)
                    self.backend.measurements.record(task["task_id"], stats)
        else:
            task = self.backend.start(start)
            finish["task_id"] = task["task_id"]
            self.deliver(finish, meta, turns, notes)
        return self.show(task["task_id"])

    def call(self, name, args, meta=None):
        if not self.inline and name in ("review_task", "show_review", "submit_review"):
            return response(NO_UI, error=True)
        if name not in SCHEMAS:
            return response("Unknown APR tool.", error=True)
        try:
            validate(SCHEMAS[name], args)
            if name != "submit_review":
                reject_credentials(args)
            if any(is_credential_key(r["name"]) for r in (args.get("run_details") or {}).get("resources", [])):
                raise ValueError("Invalid resource name")
        except (ValueError, TypeError, OverflowError):
            return response("Invalid APR input. Check required fields and rating values.", error=True)
        try:
            if self.backend is None:
                self.backend = open_backend(self.mode)
            if name == "review_task":
                return self.review_task(args, meta or {})
            if name == "show_review":
                return self.show(**args)
            if name == "submit_review":
                return self.submit(**args)
            if name == "start_task":
                data = summary(self.backend.start(args))
            else:
                finish = dict(args)
                turns = finish.pop("completed_turns", 0)
                notes = finish.pop("worker_notes", [])
                data = summary(self.deliver(finish, meta or {}, turns, notes))
            return response(json.dumps(data), data)
        except (StoreError, sqlite3.Error, OSError) as exc:
            print("APR:", name, type(exc).__name__, file=sys.stderr, flush=True)
            return response("APR storage unavailable. Check the selected local directory, owner-only "
                            "permissions, free space and database locks, then retry.", error=True)
        except Exception as exc:
            # Never return arbitrary exception text containing task evidence or storage paths.
            print("APR:", name, type(exc).__name__, file=sys.stderr, flush=True)
            return response("APR could not complete that operation. Check the task ID, input, "
                            "and local store. Reopen the task before retrying a save.", error=True)

    def handle(self, method, params):
        if method == "initialize":
            version = params.get("protocolVersion")
            # Current Codex Desktop shares its stdio client with CLI and does not
            # advertise the extension. Other hosts must explicitly negotiate Apps.
            caps = params.get("capabilities", {})
            extensions = caps.get("extensions", {}) if isinstance(caps, dict) else {}
            info = params.get("clientInfo", {})
            self.client = info.get("name", "") if isinstance(info, dict) else ""
            self.inline = ((isinstance(info, dict) and info.get("name") == "codex-mcp-client")
                           or (isinstance(extensions, dict) and
                               "io.modelcontextprotocol/ui" in extensions))
            self.initialized = True
            self.tickets.clear()
            return dict(protocolVersion=version if version in VERSIONS else VERSIONS[0],
                        capabilities={"tools": {}, "resources": {}},
                        serverInfo={"name": "apr", "title": "APR", "version": VERSION},
                        instructions="For APR alone or a request to rate this task, call review_task once in chat. "
                        "Use show_review for a prior card. Only the person rates the work. "
                        "If the inline card is unavailable, stop. Never open a browser or run a command.")
        if method == "ping":
            return {}
        if method == "tools/list":
            if not self.inline:
                return {"tools": [{k:v for k,v in t.items() if k != "_meta"}
                                  for t in TOOLS if t["name"] != "submit_review"]}
            return {"tools": TOOLS}
        if method == "resources/list":
            return {"resources": [RESOURCE]}
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        if method == "resources/read":
            if params.get("uri") != URI:
                raise ValueError
            ui = {"prefersBorder": False, "csp": {"connectDomains": [], "resourceDomains": []}}
            return {"contents": [{"uri": params["uri"], "mimeType": MIME, "_meta": {"ui": ui},
                                  "text": (ROOT / "review.html").read_text(encoding="utf-8")}]}
        if method == "tools/call":
            if not self.initialized:
                raise ValueError("Initialize first")
            meta = params.get("_meta")
            return self.call(params["name"], params.get("arguments", {}), meta if isinstance(meta, dict) else {})
        raise NotImplementedError


# Includes the maximum 200 criteria even when each Unicode scalar is escaped.
MAX_MESSAGE = 12 * 1024 * 1024


def serve(app):
    stream = sys.stdin.buffer
    while raw := stream.readline(MAX_MESSAGE + 1):
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            if len(raw) > MAX_MESSAGE:
                while raw and not raw.endswith(b"\n"):
                    raw = stream.readline(65536)
                raise ValueError("Request too large")
            msg = json.loads(raw)
            if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
                raise ValueError
            if "id" not in msg or "method" not in msg:
                continue
            if type(msg["id"]) not in (int, str):
                raise ValueError
            reply["id"] = msg["id"]
            params = msg.get("params", {})
            if not isinstance(params, dict):
                raise ValueError
            reply["result"] = app.handle(msg["method"], params)
        except (json.JSONDecodeError, UnicodeDecodeError):
            reply["error"] = dict(code=-32700, message="Parse error")
        except NotImplementedError:
            reply["error"] = dict(code=-32601, message="Unknown method")
        except (KeyError, TypeError, ValueError, RecursionError):
            reply["error"] = dict(code=-32602, message="Invalid request or parameters")
        except Exception:
            reply["error"] = dict(code=-32603, message="Local APR error")
        try:
            output = json.dumps(reply, allow_nan=False)
        except (ValueError, TypeError, RecursionError):
            output = json.dumps(dict(jsonrpc="2.0", id=reply["id"],
                                     error=dict(code=-32603, message="Invalid local record")))
        print(output, flush=True)


def main():
    os.umask(0o077)
    app = App(os.environ.get("APR_INLINE_BACKEND", "standalone"))
    try:
        serve(app)
    finally:
        if app.mode == "standalone" and app.backend is not None:
            app.backend.close()


if __name__ == "__main__":
    main()

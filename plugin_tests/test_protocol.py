"""Black-box stdio JSON-RPC integration tests for the standalone APR plugin."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

SERVER = (Path(__file__).resolve().parent / ".." / "plugins/apr" / "server.py").resolve()
PROTOCOL = "2025-11-25"
APP_MIME = "text/html;profile=mcp-app"
GOAL = "Fixture goal: add a greeting function"
RESULT = "Fixture result: greeting function added"


class Server:
    def __init__(self, home, mode="standalone"):
        env = dict(os.environ, APR_INLINE_HOME=home, APR_INLINE_BACKEND=mode)
        self.proc = subprocess.Popen(
            [sys.executable, "-B", str(SERVER)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env,
        )
        self.next_id = 0

    def request(self, method, params=None):
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise AssertionError("server exited: " + self.proc.stderr.read())
            reply = json.loads(line)
            if reply.get("id") == self.next_id:
                return reply

    def notify(self, method):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def initialize(self):
        reply = self.request("initialize", {
            "protocolVersion": PROTOCOL,
            "capabilities": {"extensions":{"io.modelcontextprotocol/ui":{"mimeTypes":[APP_MIME]}}},
            "clientInfo": {"name": "apr-test", "version": "0"},
        })
        self.notify("notifications/initialized")
        return reply

    def call(self, name, arguments):
        reply = self.request("tools/call", {"name": name, "arguments": arguments})
        if "error" in reply:
            return {"isError": True, "error": reply["error"]}
        return reply["result"]

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()
        self.proc.stderr.close()


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = self.start()

    def start(self):
        server = Server(self.tmp.name)
        self.addCleanup(server.close)
        self.assertEqual(server.initialize()["result"]["protocolVersion"], PROTOCOL)
        return server

    def restart(self):
        self.server.close()
        self.server = self.start()

    def ok(self, name, arguments):
        result = self.server.call(name, arguments)
        self.assertFalse(result.get("isError"), f"{name} failed: {result}")
        return result

    def err(self, name, arguments):
        result = self.server.call(name, arguments)
        self.assertTrue(result.get("isError"), f"{name} should fail: {result}")
        return result

    def finished_task(self):
        started = self.ok("start_task", {
            "request_id": str(uuid.uuid4()), "title": "Fixture task", "goal": GOAL,
            "success_criteria": ["greeting returns hello"], "category": "coding",
            "runtime": "Codex", "baseline_missing": True,
        })["structuredContent"]
        self.assertIn("revision", started)
        finished = self.ok("finish_task", {
            "task_id": started["task_id"], "event_id": str(uuid.uuid4()), "result": RESULT,
        })["structuredContent"]
        self.assertEqual(finished["task_id"], started["task_id"])
        self.assertIn("revision", finished)
        return started["task_id"]

    def show(self, task_id):
        result = self.ok("show_review", {"task_id": task_id})
        visible = json.dumps([result.get("content"), result.get("structuredContent")])
        ticket = result["_meta"]["ticket"]
        if not ticket: self.assertEqual(result["_meta"]["card"]["status"], "reviewed")
        for hidden in (GOAL, RESULT, ticket or "ticket", '"ticket"'):
            self.assertNotIn(hidden, visible, "model-visible output leaks UI data")
        card = result["_meta"]["card"]
        for key in ("task_id", "revision", "status", "goal", "result", "review"):
            self.assertIn(key, card)
        self.assertEqual((card["task_id"], card["goal"], card["result"]), (task_id, GOAL, RESULT))
        return card, ticket

    def verdict(self, revision, run_overall=4, goal_met="yes", reasons=()):
        return {"revision": revision, "goal_met": goal_met,
                "failure_reasons": list(reasons), "ratings": {"run_overall": run_overall}}

    def test_lists_tools_and_app_resource(self):
        tools = {t["name"]: t for t in self.server.request("tools/list")["result"]["tools"]}
        self.assertTrue({"start_task", "finish_task", "show_review", "submit_review"} <= tools.keys())
        self.assertEqual(tools["submit_review"]["_meta"]["ui"]["visibility"], ["app"])
        for name in ("start_task", "finish_task", "show_review"):
            self.assertIn("model", tools[name].get("_meta", {}).get("ui", {}).get("visibility", ["model"]))
        resources = self.server.request("resources/list")["result"]["resources"]
        apps = [r for r in resources if r.get("mimeType") == APP_MIME]
        self.assertTrue(apps)
        contents = self.server.request("resources/read", {"uri": apps[0]["uri"]})["result"]["contents"]
        self.assertEqual(contents[0]["mimeType"], APP_MIME)
        self.assertIn("<", contents[0]["text"])

    def test_current_card_keeps_ratings_visible(self):
        tool = next(t for t in self.server.request("tools/list")["result"]["tools"] if t["name"] == "show_review")
        current = tool["_meta"]["ui"]["resourceUri"]
        self.assertIn("error", self.server.request("resources/read", {"uri": "ui://apr/unknown.html"}))
        payload = self.server.request("resources/read", {"uri": current})["result"]["contents"][0]
        self.assertEqual(payload["uri"], current)
        form = payload["text"].split('<form id="answers">')[1].split("</form>")[0]
        self.assertIn('id="metrics"', form)
        self.assertNotIn("<details", form)

    def test_criteria_and_optional_scores(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        self.assertTrue(card["baseline_missing"])
        self.assertEqual(card["baseline_source"], "agent-reported")
        self.assertEqual(card["success_criteria"], ["greeting returns hello"])
        submission = dict(revision=card["revision"], goal_met="yes", ratings={"run_overall": 4})
        self.ok("submit_review", {"ticket": ticket, "submission": submission})
        saved, _ = self.show(task_id)
        self.assertEqual(saved["review"]["ratings"], submission["ratings"])

    def test_identical_review_retry_returns_original_receipt(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        args = {"ticket": ticket, "submission": self.verdict(card["revision"])}
        first = self.ok("submit_review", args)
        saved, _ = self.show(task_id)
        self.assertEqual(self.ok("submit_review", args), first)
        reopened, _ = self.show(task_id)
        self.assertEqual(reopened["review"], saved["review"])

    def test_identical_skip_retry_returns_original_receipt(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        args = {"ticket": ticket, "submission": {"skip": True}}
        first = self.ok("submit_review", args)
        self.assertEqual(first["structuredContent"]["revision"], card["revision"] + 1)
        self.assertEqual(self.ok("submit_review", args), first)
        reopened, _ = self.show(task_id)
        self.assertEqual(reopened["revision"], card["revision"] + 1)

    def test_review_ticket_can_retry_after_database_lock(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        args = {"ticket": ticket, "submission": self.verdict(card["revision"])}
        database = Path(self.tmp.name, "standalone", "apr-plugin.sqlite")
        with closing(sqlite3.connect(database)) as competing_writer:
            competing_writer.execute("BEGIN IMMEDIATE")
            failed = self.err("submit_review", args)
            self.assertIn("APR storage unavailable", failed["content"][0]["text"])
            competing_writer.rollback()
        self.assertEqual(self.ok("submit_review", args)["structuredContent"]["action"], "saved")
        reopened, _ = self.show(task_id)
        self.assertEqual(reopened["review"]["ratings"], args["submission"]["ratings"])

    def test_review_survives_restart_without_duplicate_or_overwrite(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        self.ok("submit_review", {"ticket": ticket, "submission": self.verdict(card["revision"])})
        self.err("submit_review", {"ticket": ticket, "submission": self.verdict(card["revision"], 1)})
        self.restart()
        card, ticket = self.show(task_id)
        self.assertEqual(card["review"]["ratings"]["run_overall"], 4)
        self.err("submit_review", {"ticket": ticket, "submission": self.verdict(card["revision"], 2)})
        card, _ = self.show(task_id)
        self.assertEqual(card["review"]["ratings"]["run_overall"], 4)

    def test_bogus_ticket_rejected(self):
        task_id = self.finished_task()
        card, _ = self.show(task_id)
        self.err("submit_review", {"ticket": "bogus", "submission": self.verdict(card["revision"])})

    def test_stale_revision_rejected(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        self.err("submit_review", {"ticket": ticket, "submission": self.verdict(card["revision"] - 1)})

    def test_goal_not_met_requires_native_failure_reasons(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        for reasons in ([], ["not_a_native_reason"]):
            self.err("submit_review", {"ticket": ticket,
                                       "submission": self.verdict(card["revision"], 2, "no", reasons)})

    def test_invalid_scores_rejected(self):
        task_id = self.finished_task()
        card, ticket = self.show(task_id)
        for score in (0, 6, 4.5, "4", None, True):
            self.err("submit_review", {"ticket": ticket, "submission": self.verdict(card["revision"], score)})
        self.ok("submit_review", {"ticket": ticket, "submission": self.verdict(card["revision"])})

    def test_explicit_skip_then_reopen(self):
        task_id = self.finished_task()
        _, ticket = self.show(task_id)
        self.ok("submit_review", {"ticket": ticket, "submission": {"skip": True}})
        self.restart()
        card, ticket = self.show(task_id)
        self.assertFalse(card["review"] and card["review"].get("ratings"))
        self.ok("submit_review", {"ticket": ticket, "submission": self.verdict(card["revision"], 3)})
        card, _ = self.show(task_id)
        self.assertEqual(card["review"]["ratings"]["run_overall"], 3)

    def test_valid_missed_goal_and_frozen_evidence(self):
        task = self.finished_task()
        card, ticket = self.show(task)
        self.ok("submit_review", {"ticket": ticket, "submission":
            self.verdict(card["revision"], 2, "no", ["incorrect"])})
        self.ok("finish_task", {"task_id": task, "event_id": "later", "result": "New result"})
        saved, _ = self.show(task)
        self.assertEqual(saved["review"]["failure_reasons"], ["incorrect"])
        self.assertEqual(saved["result"], RESULT)

    def test_stale_ticket_cannot_skip_new_delivery(self):
        task = self.finished_task()
        card, ticket = self.show(task)
        self.ok("finish_task", {"task_id": task, "event_id": "later", "result": "New result"})
        self.err("submit_review", {"ticket": ticket, "submission": {"skip": True}})

    def test_text_only_host_gets_no_ticket(self):
        task = self.finished_task()
        self.server.request("initialize", {"clientInfo":{"name":"plain-client"}, "capabilities":{}})
        for method, args in (("show_review", {"task_id": task}),
                             ("review_task", dict(request_id="plain", title="Test", goal=GOAL,
                                category="coding", success_criteria=["Check"], result=RESULT))):
            response = self.err(method, args)
            self.assertNotIn("_meta", response)
            self.assertNotIn("structuredContent", response)
            self.assertIn("inline", response["content"][0]["text"])
            self.assertNotIn("local_review", str(response))
        available = self.server.request("tools/list")["result"]["tools"]
        self.assertNotIn("submit_review", [t["name"] for t in available])

    def test_unknown_task_errors(self):
        self.err("show_review", {"task_id": "missing"})
        self.err("finish_task", {"task_id": "missing", "event_id": "e", "result": RESULT})


if __name__ == "__main__":
    unittest.main()

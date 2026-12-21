"""Claude Desktop MCP Apps protocol coverage using isolated stores."""

import tempfile
import unittest
from importlib.util import find_spec
import uuid

from test_protocol import APP_MIME, PROTOCOL, Server


class DesktopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def connect(self, mode="standalone"):
        server = Server(self.tmp.name, mode)
        self.addCleanup(server.close)
        result = server.request("initialize", {
            "protocolVersion": PROTOCOL,
            "capabilities": {"extensions": {"io.modelcontextprotocol/ui": {"mimeTypes": [APP_MIME]}}},
            "clientInfo": {"name": "claude-ai", "version": "1"},
        })
        self.assertEqual(result["result"]["protocolVersion"], PROTOCOL)
        server.notify("notifications/initialized")
        return server

    def payload(self):
        return {"request_id": str(uuid.uuid4()), "title": "Desktop task", "category": "coding",
                "goal": "Implement greeting", "success_criteria": ["Greeting returns hello"],
                "result": "Greeting implemented", "runtime": "Claude Desktop"}

    def ok(self, server, name, args):
        result = server.call(name, args)
        self.assertFalse(result.get("isError"), result)
        return result

    def exercise_review(self, mode):
        server = self.connect(mode)
        tools = {t["name"]: t for t in server.request("tools/list")["result"]["tools"]}
        self.assertIn("review_task", tools)
        self.assertEqual(tools["submit_review"]["_meta"]["ui"]["visibility"], ["app"])
        uri = tools["review_task"]["_meta"]["ui"]["resourceUri"]
        content = server.request("resources/read", {"uri": uri})["result"]["contents"][0]
        self.assertEqual(content["mimeType"], APP_MIME)
        self.assertIn("<", content["text"])

        args = self.payload()
        first = self.ok(server, "review_task", args)
        again = self.ok(server, "review_task", args)
        task = first["structuredContent"]["task_id"]
        self.assertEqual(again["structuredContent"]["task_id"], task)
        card = again["_meta"]["card"]
        self.assertFalse(card.get("review"))
        # Absence of host measurements must not turn into invented counts.
        run = card.get("run_details") or {}
        for key in ("input_tokens", "output_tokens", "total_tokens", "cached_input_tokens",
                    "cache_creation_tokens", "reasoning_output_tokens", "tool_calls"):
            for container in (card, run, card.get("telemetry") or {}, run.get("telemetry") or {}):
                self.assertIsNone(container.get(key), key)

        ratings = {"run_overall": 4}
        if mode == "native":
            ratings.update(quality=4, speed=3, resource_efficiency=5)
        self.ok(server, "submit_review", {"ticket": again["_meta"]["ticket"], "submission": {
            "revision": card["revision"], "goal_met": "yes", "ratings": ratings,
        }})
        reopened = self.ok(server, "show_review", {"task_id": task})["_meta"]["card"]
        self.assertEqual(reopened["review"]["ratings"], ratings)

    def test_standalone_review(self):
        self.exercise_review("standalone")

    @unittest.skipUnless(find_spec("omnimarket"), "Optional OmniMarket integration")
    def test_native_review(self):
        self.exercise_review("native")

    def test_required_fields_and_completed_turn_bounds(self):
        server = self.connect()
        for field in ("request_id", "title", "category", "goal", "success_criteria", "result"):
            args = self.payload()
            del args[field]
            self.assertTrue(server.call("review_task", args).get("isError"), field)
        for value in (-1, 33, True, 1.5, "1"):
            args = self.payload() | {"completed_turns": value}
            self.assertTrue(server.call("review_task", args).get("isError"), value)
        for value in (0, 32):
            self.ok(server, "review_task", self.payload() | {"completed_turns": value})
        self.ok(server, "review_task", self.payload() | {
            "run_details": {"model": "reported model", "source": "agent-reported"},
        })


if __name__ == "__main__":
    unittest.main()

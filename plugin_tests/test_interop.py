"""Exercise the actual installed OmniMarket types, with no shared user data."""
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from importlib.util import find_spec
if not find_spec("omnimarket"):
    raise unittest.SkipTest("OmniMarket is optional for standalone installs")

from native import Native
from server import App
from test_protocol import Server


class Interop(unittest.TestCase):
    def test_host_supplied_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = Native(Path(tmp) / "owned")
            t = owner.start(dict(request_id="hello", title="Sort", goal="Sort CSV",
                                 success_criteria=["Names sorted"], category="coding"))
            task_id = t["task_id"]
            owner.finish(dict(task_id=task_id, event_id="final", result="Sorted by name"))
            app = App("native")
            app.backend = Native.from_store(owner._store)
            app.handle("initialize", {"clientInfo": {"name": "codex-mcp-client"}})
            meta = app.call("show_review", dict(task_id=task_id))["_meta"]
            payload = dict(revision=meta["card"]["revision"], goal_met="yes", ratings=dict(
                run_overall=4, quality=4, speed=5, resource_efficiency=3))
            reply = app.call("submit_review", dict(ticket=meta["ticket"], submission=payload))
            self.assertEqual(reply["structuredContent"]["action"], "saved")
            self.assertEqual(owner.get(task_id)["review"]["ratings"], payload["ratings"])

    def test_native_stdio(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, APR_INLINE_BACKEND="native"):
            client = Server(tmp, "native")
            try:
                client.initialize()
                data = dict(request_id="test", title="Sort", goal="Sort CSV",
                            success_criteria=["Names sorted"], category="coding",
                            runtime="Codex",baseline_missing=True)
                start = client.call("start_task", data)["structuredContent"]
                key = dict(task_id=start["task_id"])
                self.assertEqual(client.call("start_task", data)["structuredContent"],start)
                args = dict(**key, event_id="e", result="Missing rows", interrupted=True,
                            run_details=dict(resources=[dict(name="duration",value=30,unit="s")]))
                r = client.call("finish_task",args)["structuredContent"]
                self.assertEqual(r,client.call("finish_task",args)["structuredContent"])
                meta = client.call("show_review",key)["_meta"]
                self.assertEqual(meta["card"]["status"], "interrupted")
                self.assertEqual(meta["card"]["run_details"]["resources"][0]["value"],30)
                answer = dict(revision=r["revision"],goal_met="no",failure_reasons=["incomplete"],
                              ratings={"run_overall":3})
                inp = dict(ticket=meta["ticket"], submission=answer)
                self.assertTrue(client.call("submit_review",inp)["isError"])
                answer["ratings"].update(quality=3,speed=5,resource_efficiency=4)
                self.assertEqual(client.call("submit_review",inp)["structuredContent"]["action"],"saved")
                self.assertEqual(client.call("show_review",key)["_meta"]["card"]["review"]["goal_met"],"no")
            finally:
                client.close()

    def test_serialized_native_requests_and_reopened_export(self):
        from omnimarket.models.agent_performance_review.model_agent_performance_review_requests import (
            ModelAgentPerformanceReviewStartRequest as Start,
            ModelAgentPerformanceReviewFinishRequest as Finish,
        )
        from omnimarket.models.agent_performance_review.model_agent_performance_review_records import (
            ModelAgentPerformanceReviewExportLine as Line,
        )
        with tempfile.TemporaryDirectory() as home:
            client = Server(home, "native")
            try:
                client.initialize()
                start = Start(request_id="native", title="Fix", goal="Fix input",
                              success_criteria=["Handles empty input"], category="coding")
                result = client.call("start_task", start.model_dump(mode="json"))
                key = result["structuredContent"]["task_id"]
                finish = Finish(task_id=key, event_id="done", result="Handled",
                                run_details={"tools": ["test"]})
                self.assertFalse(client.call("finish_task", finish.model_dump(mode="json"))["isError"])
                meta = client.call("show_review", {"task_id": key})["_meta"]
                answer = dict(revision=meta["card"]["revision"], goal_met="yes", ratings=dict(
                    run_overall=4, quality=4, speed=5, resource_efficiency=3))
                saved = client.call("submit_review", dict(ticket=meta["ticket"], submission=answer))
                self.assertFalse(saved["isError"])
            finally:
                client.close()
            owner = Native(Path(home) / "native")
            owner.finish(dict(task_id=key, event_id="later", result="New work"))
            out = Path(home) / "native.jsonl"
            script = Path(__file__).resolve().parents[1] / "plugins/apr/export_reviews.py"
            subprocess.run([sys.executable, "-I", "-B", script, "--store", "native", "--out", out],
                           env=dict(os.environ, APR_INLINE_HOME=home), check=True, capture_output=True)
            record = Line.model_validate_json(out.read_text())
            self.assertEqual(record.task_id, key)
            self.assertEqual(record.review.ratings.model_dump(), answer["ratings"])
            self.assertEqual(record.result, "Handled")
            self.assertEqual(record.run_details, finish.run_details)

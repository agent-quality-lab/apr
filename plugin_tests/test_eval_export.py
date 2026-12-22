"""Check actual plugin output against the consumer, including incomplete history."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from export_reviews import export
from test_protocol import Server

TASK = dict(request_id="one", title="Sort", goal="Sort rows", success_criteria=["All rows"],
            category="coding", result="Sorted two rows", runtime="Codex",
            run_details=dict(model="test-model", tools=["sort"],
                             resources=[dict(name="duration", value=2, unit="s")]))
FULL = dict(run_overall=3, quality=4, speed=2, resource_efficiency=5)


class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, APR_INLINE_HOME=tmp.name, APR_TELEMETRY="0")
        env.start()
        self.addCleanup(env.stop)
        self.out = self.root / "eval.jsonl"
        self.client = Server(tmp.name)
        self.addCleanup(self.client.close)
        self.client.initialize()

    def call(self, name, **args):
        reply = self.client.call(name, args)
        self.assertFalse(reply["isError"], reply)
        return reply.get("_meta", {})

    def review(self, key, scores=None):
        item = self.call("review_task", **dict(TASK, request_id=key))
        self.call("submit_review", ticket=item["ticket"], submission={"skip": True})
        task = item["card"]["task_id"]
        if scores:
            item = self.call("show_review", task_id=task)
            self.call("submit_review", ticket=item["ticket"], submission=dict(
                goal_met="no", failure_reasons=["incomplete"], ratings=scores,
                revision=item["card"]["revision"]))
            self.call("finish_task", task_id=task, event_id="later", result="Unrated change")
        return task

    def test_skip_belongs_to_displayed_delivery_until_new_feedback(self):
        key = self.review("skipped")
        self.call("finish_task", task_id=key, event_id="later", result="New delivery")
        card = self.call("show_review", task_id=key)
        self.assertEqual(card["card"]["result"], "New delivery")
        self.assertEqual(export(self.out), (1, 0))
        row = json.loads(self.out.read_text())
        self.assertEqual(row["result"], TASK["result"])
        self.assertEqual(row["run_details"], TASK["run_details"])
        self.assertEqual(row["revision"], 2)
        self.call("submit_review", ticket=card["ticket"], submission={"skip": True})
        out = self.root / "second.jsonl"
        self.assertEqual(export(out), (1, 0))
        row = json.loads(out.read_text())
        self.assertEqual(row["skip_count"], 2)
        self.assertEqual(row["result"], "New delivery")
        self.assertEqual(row["revision"], card["card"]["revision"])

    def test_eval_keeps_missing_data_and_original_evidence(self):
        task = self.review("partial", {"run_overall": 2})
        skip = self.review("skipped")
        self.call("review_task", **dict(TASK, request_id="untouched"))
        self.assertEqual(export(self.out), (2, 0))
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        data = self.out.read_text()
        rows = {r["task_id"]: r for r in map(json.loads, data.splitlines())}
        self.assertEqual(rows[task]["schema_version"], "apr.eval.v1")
        self.assertEqual(rows[task]["missing_ratings"], ["quality", "speed", "resource_efficiency"])
        self.assertEqual(rows[task]["result"], TASK["result"])
        self.assertEqual(rows[task]["run_details"], TASK["run_details"])
        self.assertTrue(rows[task]["baseline_missing"])
        self.assertEqual(rows[task]["review"]["ratings"], {"run_overall": 2})
        self.assertEqual(rows[task]["review"]["failure_reasons"], ["incomplete"])
        self.assertIsNone(rows[skip]["review"])
        self.assertEqual(rows[skip]["skip_count"], 1)
        for key in ("Unrated change", "ticket", "telemetry", "harness", "worker_notes"):
            self.assertNotIn(key, data)
        with self.assertRaises(FileExistsError):
            export(self.out)
        self.assertEqual(self.out.read_text(), data)

    @unittest.skipUnless(find_spec("omnimarket"), "OmniMarket is optional")
    def test_strict_export_validates_each_line_with_omnimarket(self):
        from omnimarket.models.agent_performance_review.model_agent_performance_review_records import (
            ModelAgentPerformanceReviewExportLine as Line,
        )
        full = self.review("full", FULL)
        skipped = self.review("skip")
        self.review("partial", {"run_overall": 4})
        self.assertEqual(export(self.out, omnimarket=True), (2, 1))
        rows = {r.task_id: r for r in map(Line.model_validate_json, self.out.read_text().splitlines())}
        self.assertEqual(rows[full].review.ratings.model_dump(), FULL)
        self.assertEqual(rows[full].request_id, "full")
        self.assertEqual(rows[full].run_details.model, TASK["run_details"]["model"])
        self.assertEqual(rows[full].skip_count, 1)
        self.assertEqual(rows[full].review.rubric_version, "v1")
        self.assertIsNone(rows[skipped].review)

    def test_corrupt_record_does_not_publish_partial_file(self):
        self.review("a", FULL)
        self.review("b", FULL)
        with sqlite3.connect(self.root / "standalone/apr-plugin.sqlite") as db:
            db.execute("DELETE FROM deliveries WHERE task_id=(SELECT max(task_id) FROM tasks)")
        db.close()
        with self.assertRaises(ValueError):
            export(self.out)
        self.assertFalse(self.out.exists())

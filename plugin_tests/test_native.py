import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from importlib.util import find_spec
if not find_spec("omnimarket"):
    raise unittest.SkipTest("OmniMarket is optional for standalone installs")

from pydantic import ValidationError

from native import Native


def start_args(request_id: str) -> dict:
    return {
        "request_id": request_id,
        "title": "Fix parser",
        "goal": "Make the parser accept empty input",
        "success_criteria": ["Empty input parses"],
        "category": "coding",
    }


class NativeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.native = Native(self.root / "store")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def finish(self, task_id: str, event_id: str) -> dict:
        return self.native.finish(
            {"task_id": task_id, "event_id": event_id, "result": "Parser fixed"}
        )

    def test_review_flow_and_jsonl_export(self) -> None:
        started = self.native.start(start_args("req-1"))
        self.assertEqual(started["status"], "in_progress")
        self.assertGreaterEqual(started["revision"], 1)
        task_id = started["task_id"]
        json.dumps(started)
        self.assertNotIn("token", json.dumps(started))
        self.assertNotIn("review_url", started)

        finished = self.finish(task_id, "evt-1")
        self.assertEqual(finished["status"], "awaiting_review")
        self.assertEqual(finished["result"], "Parser fixed")
        got = self.native.get(task_id)
        self.assertEqual(got["revision"], finished["revision"])
        self.assertEqual(got["success_criteria"], ["Empty input parses"])

        with self.assertRaises(ValidationError):
            self.native.submit(task_id, {"goal_met": "yes", "revision": got["revision"]})

        reviewed = self.native.submit(
            task_id,
            {
                "goal_met": "no",
                "failure_reasons": ["incomplete"],
                "ratings": {
                    "run_overall": 2,
                    "quality": 3,
                    "speed": 4,
                    "resource_efficiency": 5,
                },
                "revision": got["revision"],
            },
        )
        self.assertEqual(reviewed["status"], "reviewed")
        self.assertEqual(reviewed["review"]["failure_reasons"], ["incomplete"])
        json.dumps(reviewed)

        skipped_id = self.native.start(start_args("req-2"))["task_id"]
        self.finish(skipped_id, "evt-2")
        with self.assertRaises(ValidationError):
            self.native.submit(skipped_id, {"skip": 1})
        skipped = self.native.submit(skipped_id, {"skip": True})
        self.assertEqual(skipped["task_id"], skipped_id)
        self.assertIn("revision", skipped)

        out = self.native.export(self.root / "export.jsonl")
        self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
        lines = [json.loads(line) for line in out.read_text().splitlines()]
        by_id = {line["task_id"]: line for line in lines}
        self.assertEqual(set(by_id), {task_id, skipped_id})
        self.assertEqual(by_id[task_id]["review"]["goal_met"], "no")
        self.assertEqual(by_id[skipped_id]["skip_count"], 1)
        self.assertIsNone(by_id[skipped_id]["review"])
        self.assertNotIn("token", out.read_text())


if __name__ == "__main__":
    unittest.main()

"""Only the configured plugin store may participate in a session."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from apr_core.review_store import DATABASE, resolve_data_dir
from storage import open_standalone


class StorageSelection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, {"HOME": tmp.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_fresh_history_does_not_read_or_change_other_databases(self):
        default = resolve_data_dir()
        other = self.home / ".apr-inline/standalone"
        for folder in (default, other):
            folder.mkdir(parents=True, mode=0o700)
            (folder / "reviews.db").write_bytes(b"unrelated")
        store = open_standalone()
        self.addCleanup(store.close)
        self.assertEqual(store.store.data_dir, default)
        self.assertTrue((default / DATABASE).is_file())
        self.assertEqual(list(other.iterdir()), [other / "reviews.db"])
        for folder in (default, other):
            self.assertEqual((folder / "reviews.db").read_bytes(), b"unrelated")

    def test_explicit_directory_isolates_tasks_and_measurements(self):
        os.environ["APR_DATA_DIR"] = str(self.home / "selected")
        backend = open_standalone()
        self.addCleanup(backend.close)
        task, _ = backend.record_delivery(
            dict(request_id="local", title="Sort", goal="Sort rows",
                 success_criteria=["Sorted"], category="coding"),
            dict(event_id="done", result="Sorted"))
        key = task["task_id"]
        backend.measurements.record(key, dict(input_tokens=7, source="codex", scope="turn"))
        self.assertEqual(backend.measurements.read(key)["input_tokens"], 7)
        os.environ["APR_INLINE_HOME"] = str(self.home / "isolated")
        isolated = open_standalone()
        self.addCleanup(isolated.close)
        self.assertIsNone(isolated.measurements.read(key))
        with self.assertRaises(ValueError):
            isolated.get(key)

    def test_read_and_save_use_only_the_database(self):
        backend = open_standalone()
        self.addCleanup(backend.close)
        task, _ = backend.record_delivery(
            dict(request_id="local", title="Sort", goal="Sort rows",
                 success_criteria=["Sorted"], category="coding"),
            dict(event_id="done", result="Sorted"))
        with patch("builtins.open", side_effect=AssertionError("unexpected file access")):
            self.assertEqual(backend.get(task["task_id"]), task)
            saved = backend.submit(task["task_id"], dict(revision=task["revision"], goal_met="yes",
                                   ratings=dict(run_overall=4)), expected_revision=task["revision"])
            self.assertEqual(saved["status"], "reviewed")

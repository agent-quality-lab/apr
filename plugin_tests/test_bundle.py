"""Install using disposable homes, without accessing the user's host settings."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import install
from storage import open_standalone
from standalone import Standalone
from review_store import resolve_data_dir


class BundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="apr test ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"HOME": str(self.home), "XDG_DATA_HOME": str(self.home / "xdg")})
        env.start()
        self.addCleanup(env.stop)
        for key in ("APR_INLINE_HOME", "APR_DATA_DIR", "APR_TELEMETRY"):
            os.environ.pop(key, None)
        self.base = self.home / ".local/share/apr-plugin"
        self.bundle = self.base / "bundle"
        self.args = argparse.Namespace(hosts=["claude-desktop"], telemetry=None, data_dir=None)

    def run_install(self):
        with contextlib.redirect_stdout(io.StringIO()):
            install.install(self.args)

    def test_install_and_repeat_preserve_both_histories(self):
        saved = {}
        for name, directory in (("public", resolve_data_dir()), ("trial", self.home / ".apr-inline/standalone")):
            store = Standalone(directory)
            try:
                task = store.start(dict(request_id="a", title="Test", goal="Goal",
                                        success_criteria=["done"], category="coding"))
                task = store.finish(dict(task_id=task["task_id"], result="Done", event_id="done"))
                reviewed = store.submit(task["task_id"], dict(revision=task["revision"], goal_met="yes",
                                        ratings=dict(run_overall=4)), expected_revision=task["revision"])
                saved[name + ":" + task["task_id"]] = reviewed["review"]
            finally:
                store.store.close()
        self.args.telemetry = True
        self.run_install()
        self.args.telemetry = None
        self.run_install()
        self.assertTrue(json.loads((self.base / "preferences.json").read_text())["telemetry"])
        self.assertFalse(list(self.bundle.rglob("reviews.db*")))
        backend = open_standalone()
        for store in backend.stores.values():
            self.addCleanup(store.store.close)
        self.assertEqual({r["task_id"]: backend.get(r["task_id"])["review"]
                          for r in backend.list_tasks()}, saved)

    def test_failed_second_host_can_resume(self):
        self.run_install()
        old = self.bundle / "plugin/plugin.json"
        old.write_text(json.dumps({"version": "0.1.0"}))
        (self.bundle / ".apr-bundle.json").write_text(json.dumps(install.inventory(self.bundle)))
        self.args.hosts.append("codex")
        def fail(path):
            raise RuntimeError("unavailable")
        with patch.dict(install.INSTALLERS, codex=fail):
            with self.assertRaisesRegex(RuntimeError, "Completed hosts: claude-desktop"):
                self.run_install()
        self.assertEqual(old.read_bytes(), (install.ROOT / "plugin/plugin.json").read_bytes())
        with patch.dict(install.INSTALLERS, codex=lambda path: "installed"):
            self.run_install()
        self.assertTrue((self.bundle / "plugin/server.py").exists())

    def test_refuse_modified_or_unknown_bundle(self):
        self.run_install()
        extra = self.bundle / "unmanaged"
        extra.write_text("keep me")
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            self.run_install()
        self.assertEqual(extra.read_text(), "keep me")

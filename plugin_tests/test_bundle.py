"""Install using disposable homes, without accessing the user's host settings."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import install
from storage import open_standalone
from standalone import Standalone
from apr_core.review_store import resolve_data_dir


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

    def test_settings_check_history_before_replacing_preference(self):
        self.args.hosts = ["settings"]
        location = self.home / "my data"
        Standalone(location).store.close()
        self.args.data_dir = str(location)
        self.run_install()
        prefs = self.base / "preferences.json"
        self.assertEqual(json.loads(prefs.read_text())["data_dir"], str(location))
        unrelated = self.home / "other"
        unrelated.mkdir(mode=0o700)
        (unrelated / "reviews.db").write_text("unrelated file")
        self.args.data_dir = str(unrelated)
        with self.assertRaises(ValueError):
            self.run_install()
        self.assertEqual(json.loads(prefs.read_text())["data_dir"], str(location))
        self.assertEqual((unrelated / "reviews.db").read_text(), "unrelated file")

    def test_direct_install_settings_only(self):
        self.args.hosts = ["settings"]
        for enabled in (True, False):
            self.args.telemetry = enabled
            self.run_install()
            self.assertEqual(json.loads((self.base / "preferences.json").read_text()), {"telemetry": enabled})
            self.assertFalse(self.bundle.exists())
            self.assertFalse((self.home / ".claude").exists())
            self.assertFalse((self.home / ".codex").exists())

    def test_installer_uses_same_name_and_core_as_marketplaces(self):
        self.run_install()
        for manifest in (".claude-plugin/plugin.json", "plugin.json"):
            self.assertEqual((self.bundle / "plugin" / manifest).read_bytes(),
                             (install.SOURCE / manifest).read_bytes())
        for sub in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
            deployed = json.loads((self.bundle / sub).read_text())
            catalog = json.loads((install.ROOT / sub).read_text())
            self.assertEqual(deployed["plugins"][0]["name"], catalog["plugins"][0]["name"])
            self.assertEqual(deployed["name"], catalog["name"])
        self.assertEqual(json.loads((self.bundle / ".claude-plugin/marketplace.json").read_text())
                         ["plugins"][0]["displayName"], "APR")
        for f in (install.SOURCE / "apr_core").glob("*.py"):
            self.assertEqual((self.bundle / "plugin/apr_core" / f.name).read_bytes(), f.read_bytes())

    def test_no_browser_in_installed_plugin(self):
        self.run_install()
        self.assertFalse((self.bundle / "review").exists())
        self.assertFalse((self.bundle / "plugin/local_review.py").exists())
        skill = (self.bundle / "plugin/skills/apr-inline/SKILL.md").read_text()
        self.assertIn('“APR”', skill)
        self.assertNotIn("local_review.py", skill)
        self.assertNotIn("launcher", (self.bundle / "plugin/review.html").read_text())

    @unittest.skipUnless(shutil.which("codex"), "Codex CLI not installed")
    def test_codex_loads_installed_card_tools(self):
        # A plugin can be listed and enabled even if Codex rejected its MCP manifest.
        codex_home = self.home / ".codex"
        codex_home.mkdir()
        with patch.dict(os.environ, CODEX_HOME=str(codex_home)):
            self.args.hosts = ["codex"]
            self.run_install()
            config = json.loads((self.bundle / "plugin/mcp.json").read_text())
            self.assertEqual(config["mcpServers"]["apr_inline"]["command"], "python3")
            with subprocess.Popen(["codex", "app-server"], cwd=self.home,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True) as proc:
                timer = threading.Timer(20, proc.kill)
                timer.start()
                try:
                    def rpc(method, params, ident=None):
                        msg = dict(method=method, params=params)
                        if ident is not None:
                            msg["id"] = ident
                        print(json.dumps(msg), file=proc.stdin, flush=True)
                        if ident is None:
                            return
                        for line in proc.stdout:
                            reply = json.loads(line)
                            if reply.get("id") == ident:
                                self.assertNotIn("error", reply)
                                return reply["result"]
                        self.fail("Codex did not return " + method)
                    rpc("initialize", {"clientInfo": {"name":"apr_test", "version":"1"},
                                       "capabilities":{"experimentalApi":True}}, 0)
                    rpc("initialized", {})
                    servers = rpc("mcpServerStatus/list", {}, 1)["data"]
                    apr, = [s for s in servers if s["name"] == "apr_inline"]
                    for tool in ("review_task", "show_review"):
                        uri = apr["tools"][tool]["_meta"]["ui"]["resourceUri"]
                        self.assertIn(uri, [r["uri"] for r in apr["resources"]])
                    self.assertEqual(apr["tools"]["submit_review"]["_meta"]["ui"]["visibility"], ["app"])
                finally:
                    timer.cancel()
                    proc.kill()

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
        self.assertEqual(old.read_bytes(), (install.SOURCE / "plugin.json").read_bytes())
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

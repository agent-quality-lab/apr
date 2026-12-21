import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from installers import claude_plugin_install
from installers import install_claude


class ClaudeInstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {"HOME": str(self.home),
                                           "CLAUDE_CONFIG_DIR": str(self.home / "claude"),
                                           "DISABLE_AUTOUPDATER": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.bundle = self.home / "bundle"
        (self.bundle / "plugin/.claude-plugin").mkdir(parents=True)
        (self.bundle / ".claude-plugin").mkdir()
        (self.bundle / "plugin/server.py").write_text("# fixture")
        (self.bundle / "plugin/.claude-plugin/plugin.json").write_text(json.dumps({"name": "apr-inline", "version": "1.0.0"}))
        (self.bundle / ".claude-plugin/marketplace.json").write_text(json.dumps({
            "name": "apr-local", "owner": {"name": "APR"},
            "plugins": [{"name": "apr-inline", "source": "./plugin"}]}))
        self.config = self.home / "Library/Application Support/Claude/claude_desktop_config.json"

    def test_trial_upgrade_and_backup(self):
        self.config.parent.mkdir(parents=True)
        trial = {"command": "/opt/homebrew/opt/python@3.14/bin/python3.14", "args": ["-I", "-B", str(self.home / "Developer/apr-inline-local/plugin/server.py")],
                 "env": {"APR_TELEMETRY": "1", "APR_DESKTOP": "claude"}}
        old = {"mcpServers": {"APR": trial, "other": {"command": "ok"}}, "theme": "blue"}
        before = json.dumps(old).encode()
        self.config.write_bytes(before)
        self.assertEqual(install_claude.install_desktop(self.bundle), "upgraded")
        updated = json.loads(self.config.read_text())
        self.assertEqual(updated["mcpServers"]["other"], old["mcpServers"]["other"])
        self.assertEqual(updated["theme"], "blue")
        self.assertEqual(updated["mcpServers"]["APR"]["env"], {"APR_DESKTOP": "claude"})
        backup = next((self.config.parent / ".apr-backups").iterdir())
        self.assertEqual(backup.read_bytes(), before)
        self.assertEqual(backup.stat().st_mode & 0o077, 0)
        self.assertEqual(install_claude.install_desktop(self.bundle), "already installed")

    def test_upgrade_public_interpreter_and_reject_untrusted(self):
        self.config.parent.mkdir(parents=True)
        entry = {"command": "/opt/homebrew/opt/python@3.13/bin/python3.13",
                 "args": ["-I", "-B", str(self.bundle.resolve() / "plugin/server.py")],
                 "env": {"APR_DESKTOP": "claude"}}
        self.config.write_text(json.dumps({"mcpServers": {"APR": entry}}))
        self.assertEqual(install_claude.install_desktop(self.bundle), "upgraded")
        self.assertEqual(json.loads(self.config.read_text())["mcpServers"]["APR"]["command"], sys.executable)
        entry["command"] = "/tmp/other-python"
        before = json.dumps({"mcpServers": {"APR": entry}})
        self.config.write_text(before)
        with self.assertRaises(ValueError):
            install_claude.install_desktop(self.bundle)
        self.assertEqual(self.config.read_text(), before)

    def test_desktop_conflicts_untouched(self):
        self.config.parent.mkdir(parents=True)
        for servers in ({"APR": {"command": "other"}}, {"apr-inline": {"command": "other"}}, []):
            before = json.dumps({"mcpServers": servers})
            self.config.write_text(before)
            with self.assertRaises(ValueError):
                install_claude.install_desktop(self.bundle)
            self.assertEqual(self.config.read_text(), before)

    @unittest.skipUnless(shutil.which("claude"), "Claude Code CLI unavailable")
    def test_code_install_repeat_in_isolated_home(self):
        self.assertEqual(claude_plugin_install.install_code(self.bundle), "installed")
        self.assertEqual(claude_plugin_install.install_code(self.bundle), "updated")
        import subprocess
        subprocess.run([shutil.which("claude"), "plugin", "disable", "apr-inline@apr-local", "--scope", "user"],
                       check=True, capture_output=True)
        self.assertEqual(claude_plugin_install.install_code(self.bundle), "updated (disabled)")
        result = subprocess.run([shutil.which("claude"), "plugin", "list", "--json"],
                                check=True, capture_output=True, text=True)
        plugin = next(p for p in json.loads(result.stdout) if p.get("id") == "apr-inline@apr-local")
        self.assertFalse(plugin["enabled"])

    @unittest.skipUnless(shutil.which("claude"), "Claude Code CLI unavailable")
    def test_code_marketplace_conflict(self):
        import subprocess
        other = self.home / "other"
        shutil.copytree(self.bundle, other)
        subprocess.run([shutil.which("claude"), "plugin", "marketplace", "add", str(other)],
                       check=True, capture_output=True)
        with self.assertRaises(ValueError):
            claude_plugin_install.install_code(self.bundle)


if __name__ == "__main__":
    unittest.main()

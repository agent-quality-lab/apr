import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installer", root / "installers/install_claude.py")
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class ConfigTest(unittest.TestCase):
    def test_preserve_and_repeat(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"settings.json"
            original = {"preferences":{"color":"blue"},"mcpServers":{"other":{"command":"example"}}}
            path.write_text(json.dumps(original))
            args = path, root/"plugins/apr", Path(sys.executable)
            self.assertEqual(installer.install(*args),"installed")
            self.assertEqual(installer.install(*args),"already installed")
            saved = json.loads(path.read_text())
            self.assertIn(str(root/"plugins/apr/server.py"), saved["mcpServers"].pop("APR")["args"])
            self.assertEqual(original,saved)
            path.write_text('{"mcpServers":{"APR":{}}}')
            with self.assertRaises(ValueError):
                installer.install(*args)
            self.assertEqual(path.read_text(),'{"mcpServers":{"APR":{}}}')

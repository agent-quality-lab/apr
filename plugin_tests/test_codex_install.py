import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from installers.codex_plugin_install import install_codex, _cli

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('codex'), 'Codex CLI is required')
class CodexInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        self.codex = Path(self.tmp.name) / 'codex'
        self.codex.mkdir()
        self.env = patch.dict(os.environ, {'HOME': str(self.home), 'CODEX_HOME': str(self.codex)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.bundle = self.home / '.local/share/apr-plugin/bundle'
        self.make_bundle(self.bundle, '0.2.1')

    def make_bundle(self, path, version):
        (path / '.agents/plugins').mkdir(parents=True)
        shutil.copytree(ROOT / 'plugins/apr', path / 'plugin')
        plugin = path / 'plugin/plugin.json'
        manifest = json.loads(plugin.read_text())
        manifest['version'] = version
        plugin.write_text(json.dumps(manifest))
        (path / '.agents/plugins/marketplace.json').write_text(json.dumps({
            'name': 'apr-local', 'interface': {'displayName': 'APR Local'},
            'plugins': [{'name': 'apr-inline', 'source': {'source': 'local', 'path': './plugin'},
                         'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'},
                         'category': 'Productivity'}]}))

    def test_install_and_idempotence(self):
        self.assertEqual(install_codex(self.bundle), 'installed')
        self.assertEqual(install_codex(self.bundle), 'already installed')
        market = _cli('marketplace', 'list')['marketplaces'][0]
        self.assertEqual(Path(market['marketplaceSource']['source']).resolve(), self.bundle.resolve())
        installed = _cli('list')['installed'][0]
        self.assertEqual(installed['version'], '0.2.1')
        self.assertTrue(installed['enabled'])

    def test_unknown_source_is_untouched(self):
        other = self.home / 'other'
        self.make_bundle(other, '0.2.0')
        _cli('marketplace', 'add', str(other))
        before = _cli('marketplace', 'list')
        with self.assertRaisesRegex(RuntimeError, 'unknown location'):
            install_codex(self.bundle)
        self.assertEqual(_cli('marketplace', 'list'), before)

    def test_failed_install_rolls_back_added_source(self):
        def fail_new_plugin(*args):
            if args == ('add', 'apr-inline@apr-local'):
                raise RuntimeError('simulated failure')
            return _cli(*args)
        with patch('installers.codex_plugin_install._cli', side_effect=fail_new_plugin):
            with self.assertRaisesRegex(RuntimeError, 'simulated failure'):
                install_codex(self.bundle)
        self.assertFalse(_cli('marketplace', 'list')['marketplaces'])

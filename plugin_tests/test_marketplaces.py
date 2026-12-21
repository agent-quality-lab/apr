"""Repository catalogs and portable local plugin installations."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class MarketplacesTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bundle = self.root / 'source'
        (self.bundle / '.agents/plugins').mkdir(parents=True)
        (self.bundle / '.claude-plugin').mkdir()
        (self.bundle / 'plugins').mkdir()
        shutil.copy2(ROOT / '.agents/plugins/marketplace.json', self.bundle / '.agents/plugins/marketplace.json')
        shutil.copy2(ROOT / '.claude-plugin/marketplace.json', self.bundle / '.claude-plugin/marketplace.json')
        shutil.copytree(ROOT / 'plugins/apr', self.bundle / 'plugins/apr', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        self.home = self.root / 'home'
        self.home.mkdir()
        (self.root / 'codex').mkdir()
        self.env = dict(os.environ, HOME=str(self.home), CODEX_HOME=str(self.root / 'codex'),
                        CLAUDE_CONFIG_DIR=str(self.root / 'claude'), APR_INLINE_HOME=str(self.root / 'data'),
                        DISABLE_AUTOUPDATER='1')

    def run_cli(self, program, *args):
        proc = subprocess.run([program, *args], env=self.env, cwd=self.root,
                              text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f'{args}: {proc.stdout} {proc.stderr}')
        return proc.stdout

    def test_catalogs_point_to_same_plugin(self):
        codex = json.loads((self.bundle / '.agents/plugins/marketplace.json').read_text())
        claude = json.loads((self.bundle / '.claude-plugin/marketplace.json').read_text())
        self.assertEqual(codex['name'], 'apr-local')
        self.assertEqual(claude['name'], 'apr-local')
        self.assertEqual(codex['plugins'][0]['name'], 'apr-inline')
        self.assertEqual(claude['plugins'][0]['name'], 'apr-inline')
        self.assertEqual(claude['plugins'][0]['displayName'], 'APR')
        plugin = self.bundle / 'plugins/apr'
        for file in ('.claude-plugin/plugin.json', 'plugin.json'):
            manifest = json.loads((plugin / file).read_text())
            self.assertEqual(manifest['name'], 'apr-inline')
            fields = (manifest['extensions']['com.openai']['interface']
                      if file == 'plugin.json' else manifest)
            self.assertEqual(fields['displayName'], 'APR')
        self.assertEqual(codex['plugins'][0]['source']['path'], './plugins/apr')
        self.assertEqual(claude['plugins'][0]['source'], './plugins/apr')
        plugin = self.bundle / 'plugins/apr'
        codex_version = json.loads((plugin / 'plugin.json').read_text())['version']
        claude_version = json.loads((plugin / '.claude-plugin/plugin.json').read_text())['version']
        self.assertEqual(codex_version, claude_version)

    def test_copy_runs_review_without_source_checkout(self):
        script = self.bundle / 'plugins/apr/server.py'
        messages = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2025-11-25', 'capabilities': {'extensions': {'io.modelcontextprotocol/ui': {}}}, 'clientInfo': {'name': 'test', 'version': '1'}}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'review_task', 'arguments': {
                'request_id': 'portable-fixture', 'title': 'Fixture', 'category': 'coding',
                'goal': 'Say hello', 'success_criteria': ['Greeting works'], 'result': 'Greeting works'}}},
        ]
        proc = subprocess.run([sys.executable, '-I', '-B', str(script)], cwd=self.root, env=self.env,
                              input=''.join(json.dumps(m) + '\n' for m in messages),
                              text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(replies), 2, proc.stderr)
        self.assertNotIn('error', replies[0])
        self.assertFalse(replies[1].get('result', {}).get('isError'), replies[1])
        self.assertIn('task_id', replies[1]['result']['structuredContent'])

    @unittest.skipUnless(shutil.which('codex'), 'Codex CLI not installed')
    def test_codex_local_discovery_and_install(self):
        cli = shutil.which('codex')
        self.run_cli(cli, 'plugin', 'marketplace', 'add', str(self.bundle), '--json')
        self.run_cli(cli, 'plugin', 'add', 'apr-inline@apr-local', '--json')
        result = json.loads(self.run_cli(cli, 'plugin', 'list', '--json'))
        self.assertTrue(any(p.get('id') == 'apr-inline@apr-local' or p.get('name') == 'apr-inline'
                            for p in result['installed']), result)

    @unittest.skipUnless(shutil.which('claude'), 'Claude Code CLI not installed')
    def test_claude_local_discovery_and_install(self):
        cli = shutil.which('claude')
        self.run_cli(cli, 'plugin', 'marketplace', 'add', str(self.bundle), '--json')
        self.run_cli(cli, 'plugin', 'install', 'apr-inline@apr-local', '--scope', 'user', '--json')
        result = json.loads(self.run_cli(cli, 'plugin', 'list', '--json'))
        self.assertTrue(any(p.get('id') == 'apr-inline@apr-local' for p in result), result)


if __name__ == '__main__':
    unittest.main()

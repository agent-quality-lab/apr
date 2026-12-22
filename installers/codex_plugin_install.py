"""Install APR into Codex without disturbing other plugin marketplaces."""
import json
from pathlib import Path
import subprocess

MARKET = 'apr-local'
PLUGIN = 'apr-inline@apr-local'


def _cli(*args):
    result = subprocess.run(['codex', 'plugin', *args, '--json'], text=True, capture_output=True,
                            timeout=60, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError('Codex plugin command failed: ' + (result.stderr.strip() or result.stdout.strip()))
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError('Codex returned invalid plugin JSON') from exc


def install_codex(bundle: Path):
    bundle = Path(bundle).resolve()
    try:
        manifest = json.loads((bundle / '.agents/plugins/marketplace.json').read_text())
        plugin = json.loads((bundle / 'plugin/plugin.json').read_text())
        entries = [p for p in manifest['plugins'] if p['name'] == 'apr-inline']
        if (manifest['name'] != MARKET or plugin['name'] != 'apr-inline' or
                not isinstance(plugin['version'], str) or not plugin['version'] or
                len(entries) != 1 or entries[0]['source'] != {'source': 'local', 'path': './plugin'}):
            raise ValueError('unexpected APR manifest')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError('Invalid APR bundle: ' + str(exc)) from exc
    version = plugin['version']
    markets = _cli('marketplace', 'list').get('marketplaces', [])
    matches = [m for m in markets if m.get('name') == MARKET]
    if len(matches) > 1:
        raise RuntimeError('Conflicting apr-local marketplace registrations')
    old = None
    if matches:
        source = matches[0].get('marketplaceSource', {})
        if source.get('sourceType') != 'local' or not source.get('source'):
            raise RuntimeError('apr-local belongs to another marketplace; refusing to replace it')
        old = Path(source['source']).resolve()
        if old != bundle:
            raise RuntimeError('apr-local points to an unknown location; refusing to replace it')
    installed = _cli('list', '--marketplace', MARKET).get('installed', []) if matches else []
    matches = [p for p in installed if p.get('pluginId') == PLUGIN]
    if len(matches) > 1:
        raise RuntimeError('Conflicting APR plugin registrations')
    previous = matches[0] if matches else None
    if any(p.get('marketplaceName') == MARKET and p.get('pluginId') != PLUGIN for p in installed):
        raise RuntimeError('apr-local contains other installed plugins; refusing to replace it')
    if previous and not previous.get('enabled'):
        raise RuntimeError('APR plugin is disabled; refusing to change its state automatically')
    if old == bundle and previous and previous.get('version') == version:
        return 'already installed'
    added = False
    try:
        if old is None:
            _cli('marketplace', 'add', str(bundle))
            added = True
        result = _cli('add', PLUGIN)
        if result.get('pluginId') != PLUGIN or result.get('version') != version:
            raise RuntimeError('Codex did not install the expected APR version')
        current = [p for p in _cli('list', '--marketplace', MARKET).get('installed', []) if p.get('pluginId') == PLUGIN]
        if len(current) != 1 or not current[0].get('enabled') or current[0].get('version') != version:
            raise RuntimeError('Codex could not confirm the installed APR version is enabled')
    except Exception as exc:
        if added:
            try:
                _cli('marketplace', 'remove', MARKET)
            except Exception as rollback:
                raise RuntimeError(f'APR install failed: {exc}; rollback failed: {rollback}') from exc
        raise
    return 'installed'

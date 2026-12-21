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
        trial = (Path.home() / 'Developer/apr-inline-local').resolve()
        if old not in (bundle, trial):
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
    switching = old is not None and old != bundle
    if switching and (not (old / '.agents/plugins/marketplace.json').is_file() or
                      not (old / 'plugin/plugin.json').is_file()):
        raise RuntimeError('Previous trial source is unavailable; cannot safely switch')
    if switching:
        try:
            old_manifest = json.loads((old / '.agents/plugins/marketplace.json').read_text())
            old_plugin = json.loads((old / 'plugin/plugin.json').read_text())
            if old_manifest.get('name') != MARKET or [p.get('name') for p in old_manifest.get('plugins', [])] != ['apr-inline'] or old_plugin.get('name') != 'apr-inline' or (previous and old_plugin.get('version') != previous.get('version')):
                raise ValueError('trial contents differ from the installed plugin')
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError('Cannot safely restore trial: ' + str(exc)) from exc
    removed = False
    added = False
    try:
        if switching:
            _cli('marketplace', 'remove', MARKET)
            removed = True
        if old is None or switching:
            _cli('marketplace', 'add', str(bundle))
            added = True
        result = _cli('add', PLUGIN)
        if result.get('pluginId') != PLUGIN or result.get('version') != version:
            raise RuntimeError('Codex did not install the expected APR version')
        current = [p for p in _cli('list', '--marketplace', MARKET).get('installed', []) if p.get('pluginId') == PLUGIN]
        if len(current) != 1 or not current[0].get('enabled') or current[0].get('version') != version:
            raise RuntimeError('Codex could not confirm the installed APR version is enabled')
    except Exception as exc:
        if removed or added:
            try:
                if added:
                    _cli('marketplace', 'remove', MARKET)
                if removed:
                    _cli('marketplace', 'add', str(old))
                if removed and previous:
                    restored = _cli('add', PLUGIN)
                    if restored.get('version') != previous.get('version'):
                        raise RuntimeError('Previous APR version could not be restored')
            except Exception as rollback:
                raise RuntimeError(f'APR install failed: {exc}; rollback failed: {rollback}') from exc
        raise
    return 'installed'

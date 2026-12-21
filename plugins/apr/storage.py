"""Route independent APR stores without copying or merging their records."""
from contextlib import ExitStack
import os
from pathlib import Path

from standalone import Standalone
from apr_core.review_store import resolve_data_dir
from telemetry import Measurements
from settings import preferences


class Federated:
    def __init__(self, primary, trial=None, primary_name='public'):
        self.primary_name = primary_name
        self.stores = {primary_name: Standalone(primary)}
        if trial is not None:
            try:
                self.stores['trial'] = Standalone(trial)
            except BaseException:
                self.close()
                raise
        self.measurements = RoutedMeasurements(self, {name: Measurements(store.store.data_dir)
                                                     for name, store in self.stores.items()})

    def close(self):
        with ExitStack() as stack:
            for store in self.stores.values():
                stack.callback(store.store.close)

    def record_delivery(self, start, finish):
        name = self.primary_name
        task, first = self.stores[name].record_delivery(start, finish)
        return self._external(name, task), first

    def _resolve(self, task_id):
        matches = set()
        for name, store in self.stores.items():
            prefix = name + ':'
            candidates = [task_id]
            if task_id.startswith(prefix):
                candidates.append(task_id[len(prefix):])
            for raw in candidates:
                try:
                    exists = store.tasks.has_task(raw)
                except (ValueError, TypeError):
                    exists = False
                if exists:
                    matches.add((name, raw))
        if len(matches) != 1:
            raise ValueError('Unknown or ambiguous task')
        return next(iter(matches))

    def _external(self, name, row):
        row = dict(row)
        if len(self.stores) > 1:
            row['task_id'] = name + ':' + row['task_id']
        return row

    def list_tasks(self):
        items = [self._external(name, row) for name, store in self.stores.items()
                 for row in store.list_tasks()]
        return items

    def start(self, args):
        args = dict(args)
        if args.get('parent_task_id'):
            name, raw = self._resolve(args['parent_task_id'])
            if name != self.primary_name:
                raise ValueError('Parent task belongs to a different store')
            args['parent_task_id'] = raw
        return self._external(self.primary_name, self.stores[self.primary_name].start(args))

    def get(self, task_id):
        name, raw = self._resolve(task_id)
        return self._external(name, self.stores[name].get(raw))

    def finish(self, args):
        name, raw = self._resolve(args['task_id'])
        return self._external(name, self.stores[name].finish({**args, 'task_id': raw}))

    def submit(self, task_id, submission, *, expected_revision):
        name, raw = self._resolve(task_id)
        return self._external(name, self.stores[name].submit(raw, submission, expected_revision=expected_revision))


class RoutedMeasurements:
    def __init__(self, backend, stores):
        self.backend, self.stores = backend, stores

    def read(self, task_id):
        name, raw = self.backend._resolve(task_id)
        return self.stores[name].read(raw)

    def record(self, task_id, data):
        name, raw = self.backend._resolve(task_id)
        return self.stores[name].record(raw, data)


def store_paths():
    inline = os.environ.get('APR_INLINE_HOME')
    if inline:
        base = Path(inline).expanduser()
        if not base.is_absolute() or base.is_symlink() or (base / 'standalone').is_symlink():
            raise ValueError('Invalid APR home')
        return dict(public=base / 'standalone')
    primary = resolve_data_dir()
    if os.environ.get('APR_DATA_DIR'):
        return dict(public=primary)
    configured = preferences().get('data_dir')
    if configured:
        directory = Path(configured)
        if not directory.is_absolute():
            raise ValueError('Expected absolute data directory')
        if not (directory / 'reviews.db').is_file():
            raise ValueError('Configured APR history unavailable')
        return dict(public=directory)
    trial = Path.home() / '.apr-inline' / 'standalone'
    # An inaccessible history must not look like an absent one and silently
    # redirect writes to the other store.
    def present(path):
        try:
            (path / 'reviews.db').lstat()
        except FileNotFoundError:
            return False
        return True

    if trial == primary or not present(trial):
        return dict(public=primary)
    if trial.parent.is_symlink():
        raise ValueError('Invalid trial home')
    if not present(primary):
        return dict(trial=trial)
    return dict(public=primary, trial=trial)


def open_standalone():
    paths = store_paths()
    name = next(iter(paths))
    return Federated(paths[name], paths.get('trial') if name == 'public' else None, name)

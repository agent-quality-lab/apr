import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from standalone import Standalone
from storage import Federated, open_standalone


class PreservationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def create(self, path, request, reviewed=False, interrupted=False):
        store = Standalone(path)
        task = store.start({'request_id': request, 'title': request, 'goal': 'Goal',
                            'success_criteria': ['done'], 'category': 'coding'})
        task = store.finish({'task_id': task['task_id'], 'event_id': 'finish',
                             'result': 'Done', 'interrupted': interrupted})
        if reviewed:
            task = store.submit(task['task_id'], {'revision': task['revision'], 'goal_met': 'yes',
                                'ratings': {'run_overall': 5}}, expected_revision=task['revision'])
        store.store.close()
        return task

    def test_both_stores_keep_ratings_and_measurements(self):
        public, trial = self.root / 'public', self.root / 'trial'
        a = self.create(public, 'one', reviewed=True)
        b = self.create(trial, 'two', interrupted=True)
        backend = Federated(public, trial)
        self.addCleanup(lambda: [x.store.close() for x in backend.stores.values()])
        rows = backend.list_tasks()
        self.assertEqual([r['task_id'] for r in rows], ['public:' + a['task_id'], 'trial:' + b['task_id']])
        self.assertEqual(backend.get(a['task_id'])['review']['ratings']['run_overall'], 5)
        self.assertEqual(backend.get('public:' + a['task_id'])['review']['ratings']['run_overall'], 5)
        self.assertEqual(backend.get('trial:' + b['task_id'])['status'], 'interrupted')
        backend.measurements.record('trial:' + b['task_id'], {'input_tokens': 7, 'source': 'codex', 'scope': 'turn'})
        self.assertEqual(backend.measurements.read(b['task_id'])['input_tokens'], 7)
        self.assertFalse((public / 'measurements').exists())

    def test_get_and_save_do_not_collect_desktop_resources(self):
        path = self.root / 'saved'
        task = self.create(path, 'private')
        backend = Federated(path)
        self.addCleanup(backend.stores['public'].store.close)
        with patch.object(backend.stores['public'].tasks, '_include_desktop_resources',
                          side_effect=AssertionError('unexpected transcript access')):
            self.assertEqual(backend.get(task['task_id'])['task_id'], task['task_id'])
            saved = backend.submit(task['task_id'], {'revision': task['revision'], 'goal_met': 'yes',
                                   'ratings': {'run_overall': 4}}, expected_revision=task['revision'])
            self.assertEqual(saved['status'], 'reviewed')

    def test_unqualified_request_binds_to_the_displayed_store(self):
        from server import App
        item = self.create(self.root / 'trial', 'pending')
        app = App()
        app.inline = True
        app.backend = Federated(self.root / 'public', self.root / 'trial')
        for store in app.backend.stores.values():
            self.addCleanup(store.store.close)
        data = app.show(item['task_id'])['_meta']
        self.assertEqual(app.tickets[data['ticket']][0], 'trial:' + item['task_id'])
        result = app.submit(data['ticket'], {'revision': item['revision'], 'goal_met': 'yes',
                                             'ratings': {'run_overall': 4}})
        self.assertEqual(result['structuredContent']['task_id'], data['card']['task_id'])
        self.assertEqual(app.backend.stores['public'].list_tasks(), [])

    def test_trial_only_and_explicit_overrides(self):
        home = self.root / 'home'
        trial = home / '.apr-inline' / 'standalone'
        existing = self.create(trial, 'trial')
        env = {'HOME': str(home), 'XDG_DATA_HOME': str(self.root / 'xdg')}
        with patch.dict(os.environ, env, clear=True), patch('review_store.sys_platform', return_value='linux'):
            backend = open_standalone()
            self.assertEqual(backend.get('trial:' + existing['task_id'])['task_id'], existing['task_id'])
            backend.stores['trial'].store.close()
            self.assertFalse((self.root / 'xdg' / 'agent-performance-review' / 'reviews.db').exists())
            with patch.dict(os.environ, {'APR_DATA_DIR': str(self.root / 'explicit')}):
                explicit = open_standalone()
                self.assertEqual(explicit.list_tasks(), [])
                explicit.stores['public'].store.close()
            with patch.dict(os.environ, {'APR_INLINE_HOME': str(self.root / 'inline'), 'APR_DATA_DIR': str(self.root / 'ignored')}):
                explicit = open_standalone()
                self.assertEqual(explicit.stores['public'].store.data_dir, self.root / 'inline' / 'standalone')
                explicit.stores['public'].store.close()

    def test_colliding_legacy_ids_fail_closed(self):
        public, trial = self.root / 'public', self.root / 'trial'
        a = self.create(public, 'one')
        self.create(trial, 'two')
        backend = Federated(public, trial)
        self.addCleanup(lambda: [x.store.close() for x in backend.stores.values()])
        # Simulate identical persisted IDs without touching user data.
        other = backend.stores['trial']
        with other.store._lock:
            row = other.tasks.db.execute('SELECT task_id, task_json FROM task_records').fetchone()
            import json
            data = json.loads(row[1]); data['task_id'] = a['task_id']
            other.tasks.db.execute('DELETE FROM task_events')
            other.tasks.db.execute('UPDATE task_records SET task_id=?, task_json=?', (a['task_id'], json.dumps(data)))
        with self.assertRaises(ValueError):
            backend.get(a['task_id'])
        self.assertEqual(backend.get('trial:' + a['task_id'])['title'], 'two')
        self.assertEqual(backend.get('public:' + a['task_id'])['title'], 'one')


if __name__ == '__main__':
    unittest.main()

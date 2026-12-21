import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

from usage import collect


class UsageTest(unittest.TestCase):
    def write(self, rows):
        f = tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', delete=False)
        self.addCleanup(Path(f.name).unlink)
        with f:
            for row in rows:
                f.write(json.dumps(row) + '\n')
        return Path(f.name)

    def test_codex_delta_excludes_open_review(self):
        def event(t, **kw):
            return {'type': 'event_msg', 'payload': {'type': t, **kw}}
        def count(n):
            return event('token_count', info={'total_token_usage': {'input_tokens': n, 'output_tokens': n // 2, 'total_tokens': n + n // 2}})
        path = self.write([count(100), event('task_started'), {'type': 'turn_context', 'payload': {'model': 'model-a'}}, {'type': 'response_item', 'payload': {'type': 'function_call', 'name': 'shell', 'arguments': 'private'}}, count(120), event('task_complete'), event('task_started'), count(130)])
        got = collect(path, 'codex')
        self.assertEqual(got['input_tokens'], 20)
        self.assertEqual(got['total_tokens'], 30)
        self.assertEqual(got['tools'], ['shell'])
        self.assertEqual(got['tool_calls'], 1)
        self.assertEqual(got['models'], ['model-a'])

    def test_claude_deduplicates_and_ignores_tool_result(self):
        def assistant(mid, stop, content, usage):
            return {'type': 'assistant', 'message': {'id': mid, 'model': 'm', 'stop_reason': stop, 'content': content, 'usage': usage}}
        usage = {'input_tokens': 4, 'output_tokens': 3, 'cache_read_input_tokens': 2}
        tool = {'type': 'tool_use', 'id': 't1', 'name': 'Read', 'input': {'secret': 'not returned'}}
        path = self.write([{'type': 'user', 'message': {'content': 'work'}}, assistant('a', 'tool_use', [tool], usage), assistant('a', 'tool_use', [tool], usage), {'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': 'private'}]}}, assistant('b', 'end_turn', [], usage), {'type': 'user', 'message': {'content': 'review'}}])
        got = collect(path, 'claude-code')
        self.assertEqual(got['input_tokens'], 8)
        self.assertEqual(got['tool_calls'], 1)
        self.assertEqual(got['tools'], ['Read'])
        self.assertNotIn('total_tokens', got)
        self.assertNotIn('private', str(got))

    def test_incomplete_breaks_consecutive_turns(self):
        rows = [{'type': 'user', 'message': {'content': 'one'}}, {'type': 'assistant', 'message': {'id': 'a', 'stop_reason': 'end_turn'}}, {'type': 'user', 'message': {'content': 'unfinished'}}, {'type': 'user', 'message': {'content': 'review'}}]
        self.assertEqual(collect(self.write(rows), 'claude-code'), {})

    def test_direct_turn_usage_and_open_requirement(self):
        def event(kind, **fields):
            return {'type': 'event_msg', 'payload': {'type': kind, **fields}}
        rows = [event('task_started', turn_id='a'),
                {'type': 'turn_context', 'payload': {'effort': 'high'}},
                {'type': 'token_usage_record', 'payload': {'turn_id': 'other', 'turn_token_usage': {'input_tokens': 999}}},
                {'type': 'token_usage_record', 'payload': {'turn_id': 'a', 'model': 'm', 'turn_token_usage': {'input_tokens': 12, 'cache_write_input_tokens': 2}}},
                event('task_complete', turn_id='a', duration_ms=42)]
        self.assertEqual(collect(self.write(rows), 'codex', require_open=True), {})
        rows.append(event('task_started', turn_id='review'))
        got = collect(self.write(rows), 'codex', require_open=True)
        self.assertEqual((got['input_tokens'], got['cache_creation_tokens'], got['duration_ms'], got['effort']), (12, 2, 42, 'high'))
        self.assertEqual(got['models'], ['m'])

    def test_claude_duration_and_total(self):
        rows = [{'type': 'user', 'timestamp': '2026-01-01T00:00:00Z', 'message': {'content': 'work'}},
                {'type': 'assistant', 'timestamp': '2026-01-01T00:00:02Z', 'message': {'id': 'a', 'stop_reason': 'end_turn', 'usage': {'input_tokens': 1, 'output_tokens': 2, 'cache_read_input_tokens': 3, 'cache_creation_input_tokens': 4}}},
                {'type': 'user', 'message': {'content': 'review'}}]
        got = collect(self.write(rows), 'claude-code', require_open=True)
        self.assertEqual(got['total_tokens'], 10)
        self.assertEqual(got['duration_ms'], 2000)

    def test_elapsed_selected_turns_include_idle_for_both_sources(self):
        now = datetime(2026, 1, 1, 0, 0, 20, tzinfo=timezone.utc)
        def ts(n):
            return '2026-01-01T00:00:%02dZ' % n
        for source in ('codex', 'claude-code'):
            if source == 'codex':
                def start(n):
                    return {'timestamp': ts(n), 'type': 'event_msg', 'payload': {'type': 'task_started', 'turn_id': str(n)}}
                def end(n, started):
                    return {'timestamp': ts(n), 'type': 'event_msg', 'payload': {'type': 'task_complete', 'turn_id': str(started), 'duration_ms': 2000}}
            else:
                def start(n):
                    return {'timestamp': ts(n), 'type': 'user', 'message': {'content': 'private'}}
                def end(n, started):
                    return {'timestamp': ts(n), 'type': 'assistant', 'message': {'id': str(n), 'stop_reason': 'end_turn'}}
            rows = [start(0), end(2, 0), start(10), end(12, 10), start(15)]
            path = self.write(rows)
            got = collect(path, source, 2, require_open=True, invoked_at=now)
            self.assertEqual(got['elapsed_ms'], 20000)
            self.assertEqual(got['duration_ms'], 4000)
            self.assertEqual(collect(path, source, 1, require_open=True, invoked_at=now)['elapsed_ms'], 10000)
            self.assertNotIn('2026-', str(got))
            for bad in (None, 'not-a-time', ts(9), '2026-01-01T00:00:15'):
                broken = [dict(row) for row in rows]
                broken[-1]['timestamp'] = bad
                self.assertNotIn('elapsed_ms', collect(self.write(broken), source, 2, require_open=True, invoked_at=now))
            self.assertNotIn('elapsed_ms', collect(path, source, 2, require_open=True,
                                                   invoked_at=datetime(2026, 1, 1, 0, 0, 14, tzinfo=timezone.utc)))
            broken = [dict(row) for row in rows]
            broken[1]['timestamp'] = ts(11)
            self.assertNotIn('elapsed_ms', collect(self.write(broken), source, 2, require_open=True, invoked_at=now))

    def test_missing_and_invalid_inputs(self):
        self.assertEqual(collect(Path('/nonexistent'), 'codex'), {})
        self.assertEqual(collect(Path('/nonexistent'), 'other'), {})


if __name__ == '__main__':
    unittest.main()

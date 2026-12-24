import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone, timedelta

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

    def test_claude_meta_row_after_review_prompt_keeps_completed_turn(self):
        rows = [
            {'type': 'user', 'timestamp': '2026-01-01T00:00:00Z', 'message': {'content': 'work'}},
            {'type': 'assistant', 'timestamp': '2026-01-01T00:00:02Z', 'message': {'id': 'a', 'model': 'm', 'stop_reason': 'end_turn', 'usage': {'input_tokens': 1, 'output_tokens': 2, 'cache_read_input_tokens': 3, 'cache_creation_input_tokens': 4}}},
            {'type': 'user', 'timestamp': '2026-01-01T00:00:05Z', 'message': {'content': 'APR'}},
            {'type': 'user', 'isMeta': True, 'timestamp': '2026-01-01T00:00:06Z', 'message': {'content': [{'type': 'text', 'text': 'skill body'}]}},
        ]
        got = collect(self.write(rows), 'claude-code', require_open=True)
        self.assertEqual(got['total_tokens'], 10)
        self.assertEqual(got['duration_ms'], 2000)
        self.assertEqual(got['completion_ms'], 2000)
        self.assertEqual(got['models'], ['m'])
        self.assertEqual(got['user_messages'], 1)

    def test_claude_meta_row_mid_work_preserves_active_turn(self):
        rows = [
            {'type': 'user', 'timestamp': '2026-01-01T00:00:00Z', 'message': {'content': 'first'}},
            {'type': 'assistant', 'timestamp': '2026-01-01T00:00:01Z', 'message': {'id': 'a0', 'model': 'm', 'stop_reason': 'end_turn', 'usage': {'input_tokens': 1, 'output_tokens': 1, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': 0}}},
            {'type': 'user', 'timestamp': '2026-01-01T00:00:02Z', 'message': {'content': 'work'}},
            {'type': 'assistant', 'timestamp': '2026-01-01T00:00:03Z', 'message': {'id': 'a1', 'model': 'm', 'stop_reason': 'tool_use', 'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Skill', 'input': {'skill': 'demo'}}], 'usage': {'input_tokens': 4, 'output_tokens': 3, 'cache_read_input_tokens': 2, 'cache_creation_input_tokens': 1}}},
            {'type': 'user', 'timestamp': '2026-01-01T00:00:04Z', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'loaded'}]}},
            {'type': 'user', 'isMeta': True, 'timestamp': '2026-01-01T00:00:05Z', 'message': {'content': [{'type': 'text', 'text': 'skill instructions'}]}},
            {'type': 'assistant', 'timestamp': '2026-01-01T00:00:07Z', 'message': {'id': 'a2', 'model': 'm', 'stop_reason': 'end_turn', 'content': [], 'usage': {'input_tokens': 6, 'output_tokens': 7, 'cache_read_input_tokens': 8, 'cache_creation_input_tokens': 9}}},
            {'type': 'user', 'timestamp': '2026-01-01T00:00:10Z', 'message': {'content': 'review'}},
        ]
        path = self.write(rows)
        got = collect(path, 'claude-code', require_open=True)
        self.assertEqual(got['input_tokens'], 10)
        self.assertEqual(got['output_tokens'], 10)
        self.assertEqual(got['total_tokens'], 40)
        self.assertEqual(got['tool_calls'], 1)
        self.assertEqual(got['tools'], ['Skill'])
        self.assertEqual(got['duration_ms'], 5000)
        self.assertEqual(got['completion_ms'], 5000)
        task = collect(path, 'claude-code', 2, require_open=True)
        self.assertEqual(task['input_tokens'], 11)
        self.assertEqual(task['duration_ms'], 6000)
        self.assertEqual(task['completion_ms'], 7000)

    def test_task_span_includes_only_gaps_between_selected_turns(self):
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
            got = collect(path, source, 2, require_open=True)
            self.assertEqual(got['completion_ms'], 12000)
            self.assertEqual(got['duration_ms'], 4000)
            self.assertEqual(collect(path, source, 1, require_open=True)['completion_ms'], 2000)
            self.assertNotIn('2026-', str(got))
            for delay in (ts(13), '2026-01-03T01:00:00Z', None):
                rows[-1]['timestamp'] = delay
                self.assertEqual(collect(self.write(rows), source, 2, require_open=True), got)
            for bad in (None, 'not-a-time', ts(9), '2026-01-01T00:00:15'):
                broken = [dict(row) for row in rows]
                broken[3]['timestamp'] = bad
                self.assertNotIn('completion_ms', collect(self.write(broken), source, 2))
            rows[1]['timestamp'] = ts(11)
            self.assertNotIn('completion_ms', collect(self.write(rows), source, 2))

    def test_codex_final_answer_boundaries_ignore_review_delay(self):
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        def event(kind, ms, **fields):
            return dict(timestamp=(base + timedelta(milliseconds=ms)).isoformat(),
                        type='event_msg', payload=dict(type=kind, turn_id='a', **fields))
        def item(kind, start, end, phase=None):
            epoch = int(base.timestamp()) * 1000
            return event('item_completed', end, item=dict(type=kind, phase=phase),
                         started_at_ms=epoch+start, completed_at_ms=epoch+end)
        rows = [event('task_started', 0), item('UserMessage', 135, 135),
                item('AgentMessage', 1500, 2300, 'commentary'),
                item('UserMessage', 5000, 5000),
                item('AgentMessage', 47068, 62159, 'final_answer'),
                event('task_complete', 62186, duration_ms=62208),
                event('task_started', 510851)]
        def read():
            return collect(self.write(rows), 'codex', require_open=True)
        got = read()
        self.assertEqual(got['answer_start_ms'], 46933)
        self.assertEqual(got['completion_ms'], 62024)
        self.assertEqual(got['duration_ms'], 62208)
        self.assertNotIn('elapsed_ms', got)
        rows[-1] = event('task_started', 86400000)
        self.assertEqual(read(), got)
        # Only the last answer marks completion across a multi-turn task.
        rows[6:]=[event('task_started', 80000), item('UserMessage', 80100, 80100),
                  item('AgentMessage', 85000, 92000, 'final_answer'),
                  event('task_complete', 93000), event('task_started', 510851)]
        for row in rows[6:10]:
            row['payload']['turn_id'] = 'b'
        task = collect(self.write(rows), 'codex', 2, require_open=True)
        self.assertEqual((task['answer_start_ms'], task['completion_ms']), (84865, 91865))
        del rows[6:10]
        rows[4]['payload']['turn_id'] = 'other'
        self.assertNotIn('answer_start_ms', read())
        self.assertEqual(read()['completion_ms'], 62051)
        rows[4] = item('AgentMessage', 70000, 62159, 'final_answer')
        self.assertNotIn('answer_start_ms', read())

    def test_missing_and_invalid_inputs(self):
        self.assertEqual(collect(Path('/nonexistent'), 'codex'), {})
        self.assertEqual(collect(Path('/nonexistent'), 'other'), {})


if __name__ == '__main__':
    unittest.main()

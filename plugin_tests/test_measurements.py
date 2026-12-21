"""Task-bound host metadata, isolated fixtures, and replay protection."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone
from importlib.util import find_spec
from unittest.mock import patch
from uuid import uuid4

from test_protocol import Server, PROTOCOL
from telemetry import measure


class MeasurementsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.thread = str(uuid4())
        self.path = self.root / "sessions/2026/12/21" / ("rollout-date-" + self.thread + ".jsonl")
        self.path.parent.mkdir(parents=True)
        self.args = dict(request_id=str(uuid4()), title="test", category="coding",
                         goal="Count rows", result="3 rows", success_criteria=["All rows counted"])
        self.patch = patch.dict(os.environ, APR_TELEMETRY="1", CODEX_HOME=tmp.name)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.write()

    def write(self, delta=0):
        rows = []
        for t in range(3):
            rows.append(("event_msg", dict(type="task_started", turn_id=str(t))))
            rows.append(("turn_context", dict(model="test-model", effort="high")))
            rows.append(("response_item", dict(type="function_call", name="count", arguments="private-data")))
            rows.append(("token_usage_record", dict(turn_id=str(t), turn_token_usage=dict(total_tokens=11+t+delta))))
            if t < 2:
                rows.append(("event_msg", dict(type="task_complete", turn_id=str(t), duration_ms=340)))
        self.path.write_text("".join(json.dumps(dict(type=k,payload=p))+"\n" for k,p in rows))

    def send(self, mode, client="codex-mcp-client"):
        s = Server(str(self.root), mode)
        self.addCleanup(s.close)
        s.request("initialize", dict(clientInfo=dict(name=client), protocolVersion=PROTOCOL))
        return s

    def review(self, s, **changes):
        reply = s.request("tools/call", dict(name="review_task", arguments={**self.args, **changes},
                                          _meta=dict(threadId=self.thread)))["result"]
        self.assertFalse(reply["isError"])
        self.assertNotIn("total_tokens",str(reply["structuredContent"]))
        return reply["_meta"]["card"]

    def exercise(self, mode):
        s = self.send(mode)
        notes = [dict(name="droid:1", summary="Check the row count.")]
        first = self.review(s, completed_turns=2, worker_notes=notes)
        self.assertTrue(first["telemetry"]["workers"][0]["reported_only"])
        self.assertNotIn("worker_notes", first)
        self.assertEqual(first["telemetry"]["total_tokens"],23)
        self.assertEqual(first["telemetry"]["tool_calls"],2)
        self.assertEqual(first["telemetry"]["duration_ms"],680)
        self.assertNotIn("private-data", str(first))
        self.write(11)
        self.assertEqual(first["telemetry"],self.review(s, completed_turns=2)["telemetry"])
        card=self.send(mode).call("show_review",{"task_id":first["task_id"]})["_meta"]["card"]
        self.assertEqual(card["telemetry"], first["telemetry"])

        start = dict(self.args, request_id=str(uuid4()))
        result = start.pop("result")
        task = s.call("start_task", start)["structuredContent"]["task_id"]
        finish = dict(task_id=task, event_id=str(uuid4()), result=result,
                      completed_turns=1, worker_notes=notes)
        reply = s.request("tools/call", dict(name="finish_task", arguments=finish,
                                            _meta=dict(threadId=self.thread)))["result"]
        self.assertFalse(reply["isError"])
        self.assertNotIn("Check the row count", str(reply))
        reopened = s.call("show_review", {"task_id": task})["_meta"]["card"]
        self.assertEqual(reopened["telemetry"]["workers"][0]["summary"], notes[0]["summary"])

    def test_standalone(self):
        self.exercise("standalone")

    @unittest.skipUnless(find_spec("omnimarket"), "Optional OmniMarket integration")
    def test_native(self):
        self.exercise("native")

    def test_elapsed_capture_and_opt_out(self):
        def event(kind, sec, **extra):
            return {'type': 'event_msg', 'timestamp': '2026-01-01T00:00:%02dZ' % sec,
                    'payload': dict(type=kind, **extra)}
        rows = [event('task_started', 0, turn_id='a'), event('user_message', 1),
                event('task_complete', 3, turn_id='a', duration_ms=2500),
                event('task_started', 10, turn_id='review')]
        self.path.write_text(''.join(json.dumps(x) + '\n' for x in rows))
        with patch('telemetry.datetime') as clock:
            clock.now.return_value = datetime(2026, 1, 1, 0, 0, 20, tzinfo=timezone.utc)
            got = measure('codex-mcp-client', {'threadId': self.thread}, 1)
            self.assertEqual(got['elapsed_ms'], 19000)
            self.assertEqual(got['duration_ms'], 2500)
            self.assertNotIn('2026-', str(got))
            os.environ['APR_TELEMETRY'] = '0'
            self.assertEqual(measure('codex-mcp-client', {'threadId': self.thread}, 1), {})

    def test_claude_bound_session_elapsed(self):
        session = str(uuid4())
        projects = self.root / 'projects' / 'project'
        projects.mkdir(parents=True)
        rows = [{'type': 'user', 'timestamp': '2026-01-01T00:00:00Z', 'message': {'content': 'work'}},
                {'type': 'assistant', 'timestamp': '2026-01-01T00:00:03Z', 'message': {'id': 'a', 'stop_reason': 'end_turn'}},
                {'type': 'user', 'timestamp': '2026-01-01T00:00:10Z', 'message': {'content': 'review'}}]
        (projects / (session + '.jsonl')).write_text(''.join(json.dumps(x) + '\n' for x in rows))
        with patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.root), CLAUDE_CODE_SESSION_ID=session):
            with patch('telemetry.datetime') as clock:
                clock.now.return_value = datetime(2026, 1, 1, 0, 0, 20, tzinfo=timezone.utc)
                self.assertEqual(measure('claude-code', {}, 1)['elapsed_ms'], 20000)
                self.assertEqual(measure('claude-ai', {}, 1), {})

    def test_scope_and_consent(self):
        self.assertIsNone(self.review(self.send("standalone"),completed_turns=0)["telemetry"])
        for meta in ({}, {"threadId":"../.."},{'threadId': str(uuid4())}):
            self.assertFalse(measure("codex-mcp-client",meta,1))
        meta = dict(threadId=self.thread)
        self.assertFalse(measure("claude-ai",meta,1))
        self.assertEqual(measure("codex-mcp-client",meta,1)["total_tokens"],12)
        self.assertFalse(measure("codex-mcp-client",meta,3))
        os.environ["APR_TELEMETRY"]="0"
        self.assertFalse(measure("codex-mcp-client",meta,1))

"""Synthetic worker and task-scope fixtures. No worker processes or live profiles."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from server import App
from usage import collect
from workers import annotate


def event(kind, **fields):
    return {'type':'event_msg','payload':dict(type=kind, **fields)}


def item(kind, **fields):
    return {'type':'response_item','payload':dict(type=kind, **fields)}


def call(name, ident, **fields):
    return item('function_call', name=name, call_id=ident, arguments=json.dumps(fields))


class WorkerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.thread = str(uuid4())
        self.path = self.home / 'sessions/2026/12/21' / ('rollout-demo-' + self.thread + '.jsonl')
        self.path.parent.mkdir(parents=True)
        self.env = patch.dict(os.environ, APR_TELEMETRY='1', APR_INLINE_HOME=tmp.name, CODEX_HOME=tmp.name)
        self.env.start()
        self.addCleanup(self.env.stop)

    def read(self, rows, turns=1, source='codex'):
        self.path.write_text(''.join(json.dumps(r)+'\n' for r in rows))
        return collect(self.path, source, turns, require_open=True)

    def codex(self, *items):
        return [event('task_started'), *items, event('task_complete'), event('task_started')]

    def test_reuse_resolves_earlier_launch_without_counting_unrelated_work(self):
        launch=call('spawn_agent', 'a', task_name='checks', model='gpt-6.1-terra',
                    reasoning_effort='high', message='prior private assignment')
        rows=[event('task_started'),launch,item('function_call_output',call_id='a',output='{"agent_id":"worker-1"}'),
              call('spawn_agent','other',task_name='different'),event('task_complete')]
        rows+=self.codex(item('message',role='user'), item('message',role='user'), item('message',role='user'),
                         event('user_message'), call('list_agents','x'),call('wait_agent','y'),
                         call('followup_task','b',target='worker-1',message='Check the telemetry. PRIVATE'),
                         call('followup_task','b',target='worker-1'),call('followup_task','c',target='/root/checks'))
        rows.append(call('spawn_agent','ignored',task_name='unrelated'))
        got=self.read(rows)
        self.assertEqual((got['turns'], got['user_messages'], got['worker_count']), (1,3,1))
        self.assertEqual(got['tool_counts']['followup_task'],2)
        w,=got['workers']
        self.assertEqual((w['name'],w['model'],w['effort'],w['assignments']), ('checks','gpt-6.1-terra','high',2))
        self.assertTrue(w['reused'])
        self.assertNotIn('private',json.dumps(got).lower())
        both=self.read(rows,2)
        self.assertEqual(both['worker_count'],2)
        self.assertFalse(both['workers'][0]['reused'])
        self.assertEqual(both['workers'][0]['assignments'],3)

    def test_workers_from_cli_and_opaque_reports(self):
        rows=self.codex(call('exec_command','a',cmd='droid exec --model code-a -r high "check the tests private"'),
                        item('custom_tool_call',name='exec',input='await tools.exec_command({cmd:"amp -m smart --effort low -x private"})'),
                        call('shell','b',command=['bash','-lc','amp --model provider/code-b -x private']),
                        call('exec_command','c',cmd='droid exec --help'), call('exec_command','d',cmd='echo amp -x sample'),
                        call('exec_command','e',cmd='amp --version'))
        got=self.read(rows)
        self.assertEqual(got['worker_count'],3)
        a,b,c=got['workers']
        self.assertEqual((a['provider'],a['model'],a['effort']),('droid','code-a','high'))
        self.assertEqual((b['provider'],b['model'],b['effort']),('amp','','low'))
        self.assertEqual(c['model'],'provider/code-b')
        annotate(got,[dict(name='amp:1',summary='Verify the installer.',model='amp-model',effort='high'),
                      dict(name='amp:2',summary='Check the installation.')])
        self.assertEqual((b['model'], b['effort'], b['reported_config']), ('amp-model', 'low', True))
        self.assertTrue(c['reported'])
        self.assertNotIn('private',str(got))
        self.assertNotIn('cmd',str(got))
        self.assertNotIn('smart',str(got))

    def test_claude_streaming_resume_and_failures(self):
        agent=dict(type='tool_use',id='a',name='Agent',input=dict(name='qa',model='opus',description='Review the tests'))
        result=dict(type='user',message={'content':[dict(type='tool_result',tool_use_id='a')]},
                    toolUseResult={'agentId':'session-1'})
        rows=[dict(type='user',message={'content':'prompt'}),
              dict(type='assistant',message={'content':[agent,agent]}),result,
              dict(type='assistant',message={'content':[dict(agent,id='b',input={'resume':'session-1'}),dict(agent,id='c')]}),
              dict(type='user',message={'content':[dict(type='tool_result',tool_use_id='c',is_error=True)]}),
              dict(type='assistant',message={'stop_reason':'end_turn'}),dict(type='user',message={'content':'rating'})]
        got=self.read(rows,source='claude-code')
        self.assertEqual((got['worker_count'], got['user_messages']), (1,1))
        self.assertEqual(got['workers'][0]['assignments'],2)
        self.assertNotIn('session-1',str(got))

    def test_notes_are_local_only_and_reopenable(self):
        self.read(self.codex(call('spawn_agent','a',task_name='design',model='worker',message='PRIVATE')))
        app=App()
        app.handle('initialize',dict(clientInfo=dict(name='codex-mcp-client')))
        notes=[dict(name='codex:design', summary='Check the review form.'),
               dict(name='droid:1', summary='Test the new installation.',model='code-a',effort='high'),
               dict(name='amp:1', summary='Inspect /private/example.')]
        args=dict(request_id='test',category='coding',title='Test',goal='Test',success_criteria=['Check'],result='Done',
                  worker_notes=notes)
        response=app.call('review_task',args,{'threadId':self.thread})
        self.assertFalse(response['isError'],response)
        self.addCleanup(app.backend.stores['public'].store.close)
        card=response['_meta']['card']
        timing=card['telemetry']
        self.assertEqual(timing['worker_count'],2)
        self.assertEqual(timing['workers'][0]['summary'],notes[0]['summary'])
        self.assertTrue(timing['workers'][1]['reported_only'])
        self.assertNotIn('PRIVATE',str(timing))
        self.assertNotIn('private/example',str(timing))
        self.assertNotIn('review form',str(app.backend.get(card['task_id'])))
        self.assertNotIn('workers',str(response['structuredContent']))
        self.assertEqual(app.show(card['task_id'])['_meta']['card']['telemetry'],timing)
        with patch.dict(os.environ,APR_TELEMETRY='0'):
            retry=app.call('review_task',dict(args,request_id='optout'),{'threadId':self.thread})
            self.assertIsNone(retry['_meta']['card']['telemetry'])

    def test_failed_and_unrelated_calls(self):
        rows=self.codex(call('spawn_agent','x',task_name='failed'),
                        item('function_call_output', call_id='x', output='{"error":"no"}'),
                        call('list_agents','y'),call('wait_agent','z'))
        self.assertEqual(self.read(rows)['worker_count'],0)

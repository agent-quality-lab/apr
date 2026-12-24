"""Exercise delayed inline saves through the card's JSON-RPC reply handler."""
from pathlib import Path
import shutil
import subprocess
import unittest


class CardSaveTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is required to execute the card script')
    def test_save_keeps_waiting_and_handles_late_success(self):
        html = (Path(__file__).resolve().parents[1] / 'plugins/apr/review.html').read_text()
        script = html.split('<script>', 1)[1].split('</script>', 1)[0]
        subprocess.run(['node'], check=True, input="""
const assert = require('node:assert/strict');
const elements = new Map();
const listeners = new Map();
const messages = [];
const timers = new Map();
let now = 0, nextTimer = 0;
function setTimeout(callback, delay) {
  const id = ++nextTimer;
  timers.set(id, {callback, at: now + delay});
  return id;
}
function clearTimeout(id) { timers.delete(id); }
async function advance(to) {
  for (const [id, timer] of [...timers].sort((a, b) => a[1].at - b[1].at)) {
    if (timer.at > to || !timers.delete(id)) continue;
    now = timer.at;
    timer.callback();
    await Promise.resolve();
  }
  now = to;
}
function element() {
  return {append() {}, focus() {}};
}
const document = {
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  },
  createElement: element,
  addEventListener() {},
};
const window = {addEventListener: (name, callback) => listeners.set(name, callback)};
const parent = {postMessage: message => messages.push(message)};
function reply(id, result) {
  listeners.get('message')({source: parent, origin: 'null', data: {jsonrpc: '2.0', id, result}});
}
""" + script + """
(async () => {
  card = {task_id: 'fixture', revision: 1};
  ticket = 'fixture-ticket';
  const submission = {goal_met: 'yes', ratings: {run_overall: 4}, revision: 1};
  submit(submission);
  const call = messages.find(message => message.params?.name === 'submit_review');
  assert.equal(el('saveStatus').textContent, 'Saving…');
  await advance(21000);
  assert.equal(el('save').disabled, true);
  assert.equal(el('error').hidden, true);
  await advance(121000);
  assert.match(el('saveStatus').textContent, /Still waiting/);
  assert.equal(el('error').hidden, true);
  assert.equal(el('save').disabled, true);
  assert.equal(el('skip').disabled, true);
  submit(submission);
  assert.equal(messages.filter(message => message.params?.name === 'submit_review').length, 1);
  reply(call.id, {structuredContent: {task_id: 'fixture', action: 'saved'}});
  await Promise.resolve();
  assert.equal(el('done').hidden, false);
  assert.equal(el('headline').textContent, 'Review saved locally');
  assert.equal(el('saveStatus').textContent, '');
  assert.equal(el('error').hidden, true);
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
""", text=True, timeout=10)

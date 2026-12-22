"""Exercise the inline card's timing display without a browser or a live review."""
from pathlib import Path
import shutil
import subprocess
import unittest


class CardTimingTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is required to execute the card script')
    def test_timing_labels_and_legacy_cards(self):
        html = (Path(__file__).resolve().parents[1] / 'plugins/apr/review.html').read_text()
        summary = html[html.index('<p id="reviewTime">'):html.index('<div id="facts">')]
        self.assertLess(summary.index('Task duration'), summary.index('Time in completed turns'))
        self.assertNotIn('Final answer started after', summary)
        script = html[html.index('function validTime('):html.index('function node(')]
        subprocess.run(['node'], check=True, input=script + """
const assert = require('node:assert/strict');
let elements;
const el = id => elements[id] ??= {};
function render(values){
  elements={taskTime:{hidden:false},turnTime:{hidden:true},elapsed:{textContent:'Unavailable'}};
  showTiming(values);
  return elements;
}
const card=render({completion_ms:14400000,answer_start_ms:14399000,duration_ms:1394400});
assert.equal(card.elapsed.textContent,'4 hr 0 min');
assert.equal(card.taskTime.hidden,false);
assert.equal(card.turnDuration.textContent,'23 min 14.4 s');
assert.equal(card.turnTime.hidden,false);
const old=render({elapsed_ms:510851,duration_ms:62208});
assert.equal(old.taskTime.hidden,true);
assert.equal(old.turnTime.hidden,false);
assert.equal(old.turnDuration.textContent,'1 min 2.2 s');
assert.equal(render({elapsed_ms:510851}).elapsed.textContent,'Unavailable');
assert.equal(render({completion_ms:2600,answer_start_ms:1500}).turnTime.hidden,true);
assert.equal(render({completion_ms:62024,duration_ms:-1}).elapsed.textContent,'1 min 2 s');
assert.equal(render({completion_ms:62024,duration_ms:-1}).turnTime.hidden,true);
assert.equal(render({turns:1,completion_ms:50,duration_ms:0}).turnDuration.textContent,'0 s');
assert.equal(render().elapsed.textContent,'Unavailable');
""", text=True)

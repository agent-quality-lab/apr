"""Exercise the inline card's timing display without a browser or a live review."""
from pathlib import Path
import shutil
import subprocess
import unittest


class CardTimingTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is required to execute the card script')
    def test_timing_labels_and_legacy_cards(self):
        html = (Path(__file__).resolve().parents[1] / 'plugins/apr/review.html').read_text()
        script = html[html.index('function validTime('):html.index('function node(')]
        subprocess.run(['node'], check=True, input=script + """
const assert = require('node:assert/strict');
let elements;
const el = id => elements[id] ??= {};
function render(values){
  elements={answerStart:{hidden:true},elapsed:{textContent:'Unavailable'}};
  showTiming(values);
  return elements;
}
const card=render({completion_ms:62024,answer_start_ms:46933,duration_ms:62208});
assert.equal(card.elapsed.textContent,'1 min 2 s');
assert.equal(card.answerDelay.textContent,'47 s');
assert.equal(card.answerStart.hidden,false);
const old=render({elapsed_ms:510851,duration_ms:62208});
assert.equal(old.elapsed.textContent,'1 min 2 s');
assert.equal(old.timeLabel.textContent,'Time in completed turns');
assert.equal(old.answerStart.hidden,true);
assert.equal(render({elapsed_ms:510851}).elapsed.textContent,'Unavailable');
assert.equal(render({completion_ms:2600}).answerStart.hidden,true);
assert.equal(render().elapsed.textContent,'Unavailable');
""", text=True)

"""Comparison labels must not infer replay provenance from file names."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_comparison_does_not_invent_replay_or_live_provenance():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required for dashboard JavaScript tests")
    dashboard = (Path(__file__).resolve().parents[2] / "dashboard" / "index.html").read_text(encoding="utf-8")
    reason = "function compareReason(a, b) {" + dashboard.split("function compareReason(a, b) {", 1)[1].split("\n}\n", 1)[0] + "\n}"
    verdict = "function comparisonVerdict(a, b) {" + dashboard.split("function comparisonVerdict(a, b) {", 1)[1].split("\n}\n", 1)[0] + "\n}"
    program = r'''
const assert = require('assert');
const h = (tag, attrs, ...children) => ({tag, children});
const verdictChip = (label, verified) => ({label, verified: !!verified});
const isMeasured = (run) => run.source === 'qnx-target';
const fileGate = {source:'qnx-target', verdict:'Fix accepted'};
const gateFor = () => fileGate;
let gateVerified = false;
const verifiedGate = () => gateVerified ? fileGate : null;
''' + reason + '\n' + verdict + r'''
const selected = {id:'replay-fixed', source:'qnx-target', gateId:null};
const fix = {id:'fix-ceiling', label:'With the fix (ceiling): 1,000 replays of trial 1839', source:'qnx-target', gateId:'fix-ceiling'};
for (const [a,b] of [[selected,fix], [{id:'replay-a'}, {id:'replay-b'}], [{id:'a'}, {id:'b'}]]) {
  const text = compareReason(a,b);
  assert.doesNotMatch(text, /live run|live runs|both runs replay|same recorded failure/i);
  assert.match(text, /not.*verif|unverif/i);
  assert.match(text, /evidence gate/i);
}
let result = comparisonVerdict(selected,fix);
assert.equal(result[0].children[0].label, 'Unconfirmed');
const before = {id:'before', source:'qnx-target', gateId:'same-gate'};
const after = {id:'after', source:'qnx-target', gateId:'same-gate'};
gateVerified = true;
result = comparisonVerdict(before, after);
assert.equal(result[0].children[0].label, 'Fix accepted');
assert.equal(result[0].children[0].verified, true);
'''
    result = subprocess.run([node, "-e", program], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

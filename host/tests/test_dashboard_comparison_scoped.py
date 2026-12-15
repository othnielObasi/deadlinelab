"""Only the selected comparator's evidence notes appear in its panel."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_selected_comparator_evidence_notes_are_scoped_and_refresh():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required for dashboard JavaScript tests")
    source = (Path(__file__).resolve().parents[2] / "dashboard" / "index.html").read_text(encoding="utf-8")
    code = "function renderCompare(run, other) {" + source.split("function renderCompare(run, other) {", 1)[1].split("\n}\n", 1)[0] + "\n}"
    program = r'''
const assert = require('assert');
const panel = {children: [], replaceChildren(...children) {this.children = children;}};
const $ = () => panel;
const h = (tag, attrs, ...children) => ({tag, attrs, children: children.flat()});
const fmtInt = String, fmtPct = String, fmtMs = String, fmtSignedPct = String;
const newcombe = () => [0, 0, 0], comparisonVerdict = () => [];
''' + code + r'''
const summary = {trials:2, misses:0, missRate:0, p50:1, p99:1, max:1};
const run = {label:'Primary', deadlineUs:5, summary, unanswered:null,
             unansweredStatus:'missing', source:'qnx-target', warning:'PRIMARY ONLY'};
const other = {label:'Comparator', deadlineUs:5, summary, unanswered:null,
               unansweredStatus:'invalid', source:'linux-test-build',
               warning:'Unanswered-response count is invalid; fault clock differs'};
renderCompare(run, other);
let text = JSON.stringify(panel.children);
assert.match(text, /Compared run:/i);
assert.match(text, /count is invalid/i);
assert.match(text, /fault clock differs/i);
assert.match(text, /linux-test-build/i);
assert.doesNotMatch(text, /PRIMARY ONLY/i);
other.deadlineUs = 6;
renderCompare(run, other);
text = JSON.stringify(panel.children);
assert.match(text, /Compared run:/i);
assert.match(text, /fault clock differs/i);
other.deadlineUs = 5;
other.warning = null; other.unanswered = 0; other.unansweredStatus = 'reported'; other.source = 'qnx-target';
renderCompare(run, other);
text = JSON.stringify(panel.children);
assert.doesNotMatch(text, /Compared run:|fault clock differs|linux-test-build/i);
other.source = undefined;
renderCompare(run, other);
text = JSON.stringify(panel.children);
assert.match(text, /Compared run:/i);
assert.match(text, /unknown/i);
assert.doesNotMatch(text, /synthetic|live run/i);
other.source = 'qnx-target'; other.unanswered = null; other.unansweredStatus = 'invalid';
renderCompare(run, other);
text = JSON.stringify(panel.children);
assert.match(text, /Compared run:/i);
assert.match(text, /invalid/i);
'''
    result = subprocess.run([node, "-e", program], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

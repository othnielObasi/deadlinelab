"""Comparison tables distinguish missing from invalid unanswered counts."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_comparison_labels_invalid_missing_and_reported_counts():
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
const run = {label:'First', deadlineUs:5, summary, unanswered:null, unansweredStatus:'invalid'};
const other = {label:'Second', deadlineUs:5, summary, unanswered:null, unansweredStatus:'missing'};
// Find the table body at any depth: the table may sit inside a scroll wrapper.
const findTag = (node, tag) => {
  if (!node || typeof node !== 'object') return null;
  if (node.tag === tag) return node;
  for (const child of node.children || []) { const hit = findTag(child, tag); if (hit) return hit; }
  return null;
};
const values = () => {
  const tbody = findTag({children: panel.children}, 'tbody');
  const row = tbody.children.find(node => node.children[0].children[0] === 'Unanswered');
  return row.children.map(cell => cell.children[0]);
};
renderCompare(run, other);
assert.deepStrictEqual(values(), ['Unanswered', 'Invalid', 'Not reported']);
run.unanswered = 0; run.unansweredStatus = 'reported';
other.unanswered = 7; other.unansweredStatus = 'reported';
renderCompare(run, other);
assert.deepStrictEqual(values(), ['Unanswered', '0', '7']);
run.unanswered = null; run.unansweredStatus = 'missing';
other.unanswered = null; other.unansweredStatus = 'invalid';
renderCompare(run, other);
assert.deepStrictEqual(values(), ['Unanswered', 'Not reported', 'Invalid']);

// Only the selected comparator's evidence notes belong in this panel.
run.warning = 'Primary warning should stay on the primary run';
other.warning = 'Unanswered-response count is invalid; fault clock differs';
other.source = 'linux-test-build';
renderCompare(run, other);
let text = JSON.stringify(panel.children);
assert.match(text, /Compared run:/i);
assert.match(text, /count is invalid/i);
assert.match(text, /fault clock differs/i);
assert.match(text, /linux-test-build/i);
assert.doesNotMatch(text, /Primary warning should stay/i);

// Changing to a clean QNX comparator removes the previous comparator's notes.
other.warning = null; other.unanswered = 0; other.unansweredStatus = 'reported';
other.source = 'qnx-target';
renderCompare(run, other);
text = JSON.stringify(panel.children);
assert.doesNotMatch(text, /Compared run:|fault clock differs|linux-test-build/i);

// An unknown source is not evidence that a comparison is synthetic or live.
other.source = undefined;
renderCompare(run, other);
text = JSON.stringify(panel.children);
assert.match(text, /Compared run:/i);
assert.match(text, /unknown/i);
assert.doesNotMatch(text, /synthetic|live run/i);
'''
    result = subprocess.run([node, "-e", program], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

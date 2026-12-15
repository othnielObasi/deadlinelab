"""Browser-side evidence snapshots never survive expiry or a mode change."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_verification_snapshot_expires_and_requires_matching_gate():
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is needed for the browser logic test')
    html = (Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    code = html.split('function verifiedGate(gate) {', 1)[1].split('function selectTrial(', 1)[0]
    code = 'function verifiedGate(gate) {' + code
    harness = r'''
const assert = require('assert');
const state = {mode: 'live', live: {base: ''}, evidenceRevision: 1, verifiedEvidence: null};
const box = {children: [], replaceChildren(...children) { this.children = children; }};
const $ = () => box;
const h = (tag, attrs, ...children) => ({tag, children});
const verdictChip = () => ({});
const renderGate = () => {};
const renderTail = () => {};
const renderProof = () => {};
const renderLedger = () => {};
let expire;
const setTimeout = (fn, delay) => { assert.equal(delay, 30000); expire = fn; };
const gate = {baseline: 'before', variant: 'after', trial: 7};
const snapshot = {gates: [{verified: true, combined_match: true, gate}], scenarios: [],
  comparisons: [{name: 'selected', verified: true, matched: 2, cases: 2, problems: [], observations: []}],
  fidelity: [], locks: [], recordings: [{name: 'discovery.dlr', complete: true, components: {}, problems: []}], problems: []};
const fetchJson = async () => snapshot;
''' + code + r'''
(async () => {
  await verifyEvidence();
  const text = JSON.stringify(box.children);
  assert.match(text, /discovery mode cannot verify that every intended process joined/i);
  assert.match(text, /original captures are not authenticated/i);
  assert.strictEqual(verifiedGate(gate), gate);
  assert.equal(verifiedGate({...gate, trial: 8}), null);
  state.mode = 'files';
  assert.equal(verifiedGate(gate), null);
  state.mode = 'live';
  expire();
  assert.equal(state.verifiedEvidence, null);
  assert.equal(verifiedGate(gate), null);
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    run = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr

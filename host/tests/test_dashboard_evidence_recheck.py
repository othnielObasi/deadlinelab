"""A checked verdict is rechecked before its snapshot expires, so the check mark stays.

The snapshot still never outlives 30 seconds: a recheck that has not answered by then
lets it expire, and a hidden tab does not poll the server.
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


def test_checked_verdict_is_rechecked_before_it_expires():
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is needed for the browser logic test')
    dashboard = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html'))
    html = dashboard.read_text(encoding='utf-8')
    code = 'function verifiedGate(gate) {' + html.split('function verifiedGate(gate) {', 1)[1].split('function selectTrial(', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode: 'live', live: {base: ''}, evidenceRevision: 1, verifiedEvidence: null};
const box = {children: [], replaceChildren(...children) { this.children = children; }};
const $ = () => box;
const h = (tag, attrs, ...children) => ({tag, children});
const verdictChip = () => ({});
const renderGate = () => {}, renderTail = () => {}, renderProof = () => {}, renderLedger = () => {};
const document = {hidden: false};
const timers = [];
const setTimeout = (fn, delay) => { timers.push({fn, delay}); };
const gate = {baseline: 'before', variant: 'after', trial: 7};
let calls = 0, fail = false;
const fetchJson = async () => { calls++; if (fail) throw new Error('server unreachable');
  return {gates: [{verified: true, combined_match: true, gate}],
  scenarios: [], comparisons: [], fidelity: [], locks: [], recordings: [], problems: []}; };
const flush = () => new Promise((resolve) => setImmediate(resolve));
const due = (pick) => timers.filter(pick);
''' + code + r'''
(async () => {
  await verifyEvidence();
  assert.equal(calls, 1);
  const first = state.verifiedEvidence;
  assert.strictEqual(verifiedGate(gate), gate);

  const recheck = due((t) => t.delay < 30000)[0];
  assert.ok(recheck, 'a recheck must be scheduled before the 30-second expiry');
  recheck.fn();
  assert.strictEqual(state.verifiedEvidence, first, 'the checked verdict stays while the recheck runs');
  await flush();
  assert.equal(calls, 2);
  assert.notStrictEqual(state.verifiedEvidence, first, 'the recheck replaces the snapshot');
  due((t) => t.delay === 30000)[0].fn();          // the first snapshot's expiry no longer applies
  assert.strictEqual(verifiedGate(gate), gate, 'the check mark survives the first expiry');

  // A hidden tab does not poll: the snapshot expires, then is checked again when shown.
  document.hidden = true;
  due((t) => t.delay < 30000)[1].fn();
  await flush();
  assert.equal(calls, 2);
  due((t) => t.delay === 30000)[1].fn();
  assert.equal(state.verifiedEvidence, null);
  assert.equal(verifiedGate(gate), null);
  document.hidden = false;
  recheckEvidenceWhenShown();
  await flush();
  assert.equal(calls, 3);
  assert.strictEqual(verifiedGate(gate), gate);

  // A recheck that fails leaves the snapshot to expire on time.
  const fresh = state.verifiedEvidence;
  fail = true;
  due((t) => t.delay < 30000)[2].fn();
  await flush();
  assert.equal(calls, 4);
  assert.strictEqual(state.verifiedEvidence, fresh, 'a failed recheck does not clear the snapshot early');
  due((t) => t.delay === 30000)[2].fn();
  assert.equal(state.verifiedEvidence, null, 'a snapshot never outlives 30 seconds');
})().catch((error) => { console.error(error); process.exitCode = 1; });
'''
    run = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr


def test_a_button_click_is_a_full_check_not_a_quiet_recheck():
    """The buttons pass a click event; only an explicit recheck may skip the checking state."""
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is needed for the browser logic test')
    dashboard = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html'))
    html = dashboard.read_text(encoding='utf-8')
    code = 'function verifiedGate(gate) {' + html.split('function verifiedGate(gate) {', 1)[1].split('function selectTrial(', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode: 'live', live: {base: ''}, evidenceRevision: 1, verifiedEvidence: {gates: []}};
const box = {children: [], replaceChildren(...children) { this.children = children; }};
const $ = () => box;
const h = (tag, attrs, ...children) => ({tag, children});
const verdictChip = () => ({});
const renderGate = () => {}, renderTail = () => {}, renderProof = () => {}, renderLedger = () => {};
const setTimeout = () => {};
const fetchJson = () => new Promise(() => {});      // never answers: look at the state while checking
''' + code + r'''
verifyEvidence({type: 'click'});
assert.equal(state.evidenceChecking, true, 'a click must show the checking state');
assert.equal(state.verifiedEvidence, null, 'a click must drop the previous result first');
assert.match(JSON.stringify(box.children), /Checking the supplied evidence/);
'''
    run = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr

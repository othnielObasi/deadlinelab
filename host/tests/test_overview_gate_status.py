"""Overview verdicts require the specific checked gate and matching statistics."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


def test_overview_status_is_bound_to_checked_gate_and_stage():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for dashboard logic tests')
    path = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html'))
    html = path.read_text(encoding='utf-8')
    start = 'function overviewStepGate(s) {'
    assert start in html, 'overview gate must be bound to its underlying checked evidence'
    code = start + html.split(start, 1)[1].split('\nfunction noLedger(', 1)[0]
    harness = r'''
const assert = require('assert');
const gate = {source:'qnx-target', baseline:'before', variant:'after', trial:1839, verdict:'Fix accepted',
  stages:[{name:'Full', trials:1000, baseline_misses:1000, variant_misses:0}]};
const run = {id:'after',source:'qnx-target',gate};
const before = {id:'before',source:'qnx-target'};
const state = {mode:'live', runs:new Map([['after',run],['before',before]]),
  verifiedEvidence:{gates:[{verified:true, combined_match:true, gate}]}};
const isMeasured = run => run && run.source === 'qnx-target';
const verifiedGate = gate => {
 if (!gate || state.mode !== 'live' || !state.verifiedEvidence) return null;
 const found = state.verifiedEvidence.gates.find(item => item.verified && item.combined_match && item.gate &&
   item.gate.baseline === gate.baseline && item.gate.variant === gate.variant && item.gate.trial === gate.trial);
 return found ? found.gate : null;
};
const verdictChip = (label, verified) => ({label, verified});
const h = (tag, attrs, text) => ({tag, attrs, text});
''' + code + r'''
const step = {id:'prove',run:'after',verdict:'Fix accepted',numbers:{trials:1000,before:1000,after:0}};
assert.equal(stepTag(step).label, 'Fix accepted');
for (const field of ['trials','before','after']) {
 const bad = {...step,numbers:{...step.numbers,[field]:step.numbers[field]+1}};
 assert.equal(overviewStepGate(bad), null, field + ' mismatch must not be elevated');
}
assert.equal(overviewStepGate({...step,run:'other'}), null);
assert.equal(overviewStepGate({...step,id:'replay'}), null);
assert.equal(overviewStepGate({...step,id:'shrink'}), null);
state.verifiedEvidence.gates[0].gate = {...gate,trial:1840};
assert.equal(overviewStepGate(step), null);
state.verifiedEvidence.gates[0].gate = {...gate,baseline:'other'};
assert.equal(overviewStepGate(step), null);
state.verifiedEvidence.gates[0].gate = {...gate,source:'unknown'};
assert.equal(overviewStepGate(step), null);
state.verifiedEvidence.gates[0].gate = {...gate,verdict:'Unconfirmed'};
assert.equal(overviewStepGate(step), null, 'ledger and checked verdict must agree');
state.verifiedEvidence.gates[0].gate = gate;
state.verifiedEvidence.gates[0].combined_match = false;
assert.equal(overviewStepGate(step), null);
state.verifiedEvidence.gates[0].combined_match = true;
state.verifiedEvidence.gates[0].verified = false;
assert.equal(overviewStepGate(step), null);
state.verifiedEvidence.gates[0].verified = true;
state.mode = 'files'; assert.equal(overviewStepGate(step), null); state.mode = 'live';
state.verifiedEvidence = null; assert.equal(overviewStepGate(step), null);
assert.match(stepTag(step).text, /reported: fix accepted/i);
state.verifiedEvidence = {gates:[{verified:true,combined_match:true,gate:{...gate,verdict:'Unconfirmed'}}]};
assert.equal(stepTag({...step,id:'reject',verdict:'Unconfirmed'}).label, 'Unconfirmed');
'''
    result = subprocess.run([node, '-e', harness], text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_verification_refreshes_overview_on_success_expiry_and_changed_runs():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for dashboard logic tests')
    path = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html'))
    html = path.read_text(encoding='utf-8')
    start = 'function verifiedGate(gate) {'
    code = start + html.split(start, 1)[1].split('function selectTrial(', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode:'live',live:{base:''},evidenceRevision:1,verifiedEvidence:null};
const box = {replaceChildren(){}};
const $ = () => box, h = () => ({}), verdictChip = () => ({}), renderGate=()=>{},renderTail=()=>{};
let proof = 0, ledger = 0;
const renderProof=()=>{proof++}, renderLedger=()=>{ledger++};
let expiry, changed = false;
const setTimeout = fn => { expiry = fn; };
const fetchJson = async () => { if (changed) state.evidenceRevision++; return {gates:[]}; };
''' + code + r'''
(async () => {
 await verifyEvidence();
 assert.ok(state.verifiedEvidence);
 assert.ok(proof >= 2 && ledger >= 2, 'overview must refresh at start and completion');
 const count=proof; expiry(); assert.equal(state.verifiedEvidence,null); assert.ok(proof>count);
 changed=true; const prior=proof; await verifyEvidence();
 assert.equal(state.verifiedEvidence,null); assert.ok(proof>=prior+2, 'changed evidence must refresh pending status');
})().catch(error=>{console.error(error); process.exitCode=1;});
'''
    result = subprocess.run([node, '-e', harness], text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_reported_and_verified_verdicts_are_distinct():
    node = shutil.which('node')
    if not node:
        pytest.skip('node required')
    page = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html')).read_text(encoding='utf-8')
    code = 'function overviewStepGate(s) {' + page.split('function overviewStepGate(s) {', 1)[1].split('\nfunction noLedger(', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {runs:new Map(), verifiedEvidence:null, mode:'files'};
const isMeasured = () => true, verifiedGate = () => null;
const verdictChip = (label, verified) => ({label, verified});
const h = (tag, attrs, text) => ({tag, attrs, text});
''' + code + r'''
for (const [id, verdict] of [['replay','Reproduced'], ['shrink','Minimal cause confirmed'], ['prove','Fix accepted']]) {
  const result = stepTag({id, verdict});
  assert.match(result.text, new RegExp(verdict, 'i'));
  assert.match(result.text, /reported/i);
  assert.notEqual(result.verified, true);
}
const missing = stepTag({id:'reject', verdict:'Unconfirmed'});
assert.match(JSON.stringify(missing), /unconfirmed/i);
assert.doesNotMatch(JSON.stringify(stepTag({id:'prove', verdict:'invented claim'})), /invented claim/i);
'''
    result = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

def test_automatic_verification_only_for_live_gate_evidence():
    node = shutil.which('node')
    if not node:
        pytest.skip('node required')
    page = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html')).read_text(encoding='utf-8')
    start = 'function shouldAutoVerifyEvidence() {'
    assert start in page
    code = start + page.split(start, 1)[1].split('\n// Only a result freshly', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode:'live', evidenceChecking:false, autoEvidenceAttempted:false, ledger:{steps:[{id:'prove',run:'fix'}]}, runs:new Map([['fix',{gate:{}}]])};
''' + code + r'''
assert.ok(shouldAutoVerifyEvidence());
state.autoEvidenceAttempted=true; assert.ok(!shouldAutoVerifyEvidence()); state.autoEvidenceAttempted=false;
state.evidenceChecking=true; assert.ok(!shouldAutoVerifyEvidence()); state.evidenceChecking=false;
state.mode='files'; assert.ok(!shouldAutoVerifyEvidence());
state.mode='report'; assert.ok(!shouldAutoVerifyEvidence());
state.mode='live'; state.runs.set('fix',{}); assert.ok(!shouldAutoVerifyEvidence());
state.ledger=null; assert.ok(!shouldAutoVerifyEvidence());
'''
    result = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

def test_live_updates_invalidate_snapshot_without_repeated_scans():
    node = shutil.which('node')
    if not node:
        pytest.skip('node required')
    page = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html')).read_text(encoding='utf-8')
    first = 'function setRuns(runs, mode, problems = [], ledger = null) {'
    code = first + page.split(first, 1)[1].split('\n/* ---------- Shareable links:', 1)[0]
    auto = 'function shouldAutoVerifyEvidence() {'
    code += auto + page.split(auto, 1)[1].split('\n// Only a result freshly', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {runId:'fix',compareId:null,mode:'live',ledger:null,verifiedEvidence:null,evidenceRevision:0,
 autoEvidenceAttempted:false,evidenceChecking:false,zoom:{}};
const acceptLedger=x=>x,applyNames=()=>{},pickPrimary=a=>a[0],applyUrlParams=()=>{},renderAll=()=>{};
const $=()=>({replaceChildren(){}}),h=()=>({});
let attempts=0; const verifyEvidence=()=>{attempts++};
''' + code + r'''
const runs=[{id:'fix',gate:{}}], ledger={steps:[{id:'prove',run:'fix'}]};
setRuns(runs,'live',[],ledger); assert.equal(attempts,1);
state.verifiedEvidence={gates:[]};
setRuns(runs,'live',[],ledger); assert.equal(attempts,1); assert.equal(state.verifiedEvidence,null);
setRuns(runs,'live',[],ledger); assert.equal(attempts,1);
'''
    result = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

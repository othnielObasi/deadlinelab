"""Compact headline verdicts still identify file-reported results accessibly."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


def test_compact_verdict_keeps_provenance_and_regular_cards_keep_reported_label():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for dashboard logic tests')
    dashboard = Path(os.environ.get('DLAB_DASHBOARD', Path(__file__).resolve().parents[2] / 'dashboard/index.html'))
    html = dashboard.read_text(encoding='utf-8')
    start = 'function overviewStepGate(s) {'
    code = start + html.split(start, 1)[1].split('\nfunction noLedger(', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {runs:new Map(), verifiedEvidence:null, mode:'files'};
let checkedGate = null;
const isMeasured = () => true, verifiedGate = () => checkedGate;
const verdictChip = (label, verified) => ({label,verified,attrs:{},setAttribute(k,v){this.attrs[k]=v;}});
const h = (tag, attrs, text) => ({tag,attrs,text});
''' + code + r'''
const step = {id:'replay',verdict:'Reproduced'};
assert.equal(stepTag(step,true).text,'Reproduced');
assert.match(stepTag(step,true).attrs['aria-label'],/reported by the ledger/i);
assert.equal(stepTag(step).text,'Reported: Reproduced');
assert.equal(stepTag({id:'prove',verdict:'invalid'},true).label,'Unconfirmed');
const gate = {source:'qnx-target',baseline:'before',variant:'fix',verdict:'Fix accepted',
 stages:[{name:'Full',trials:1000,baseline_misses:1000,variant_misses:0}]};
checkedGate = gate; state.runs.set('fix',{gate}); state.runs.set('before',{});
const verified = stepTag({id:'prove',run:'fix',verdict:'Fix accepted',numbers:{trials:1000,before:1000,after:0}},true);
assert.equal(verified.verified,true);
assert.match(verified.attrs['aria-label'],/gate checked against supplied replay evidence/i);
'''
    result = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

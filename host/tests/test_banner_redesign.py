"""Regression checks for concise, accurate dashboard run notices."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


def dashboard_text():
    supplied = os.environ.get('DLAB_DASHBOARD')
    path = Path(supplied) if supplied else Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html'
    return path.read_text(encoding='utf-8')


def run_javascript(source):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for dashboard rendering tests')
    result = subprocess.run([node, '-e', source], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr


def test_notices_show_only_the_selected_run_and_update_on_selection():
    text = dashboard_text()
    source = 'function renderBanner() {' + text.split('function renderBanner() {', 1)[1].split('\nfunction showProblems(', 1)[0]
    run_javascript(r'''
const assert = require('assert');
const element = () => ({hidden:true, children:[], replaceChildren(...children){this.children=children}});
const banner = element(), lab = element(), home = element();
const $ = key => ({'#banner':banner, '#lab-run-notices':lab, '#home-run-notices':home}[key]);
const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat()});
const isMeasured = r => r.source === 'qnx-target';
const currentView = () => 'lab';
const state = {mode:'live', liveError:null, live:{lastOk:0}, problems:[], runs:new Map(), runId:'r0'};
const missingWarning='Unanswered responses were not reported or the count is invalid';
for (let n=0; n<15; n++) state.runs.set(`r${n}`, {label:`run-${n}`, source:'qnx-target', unanswered:null,
  unansweredStatus:'missing', otherWarnings:[], warning:missingWarning});
state.runs.set('bad', {label:'bad-field', source:'qnx-target', unanswered:null, unansweredStatus:'invalid',
  otherWarnings:[], warning:missingWarning});
state.runs.set('lost', {label:'reported-loss', source:'qnx-target', unanswered:2, unansweredStatus:'reported',
  otherWarnings:['2 started but never got a response at all; these are not in the charts'],
  warning:'2 started but never got a response at all; these are not in the charts'});
state.runs.set('clean', {label:'clean-run', source:'qnx-target', unanswered:0, inFlight:0,
  unansweredStatus:'reported', otherWarnings:[], warning:null});
''' + source + r'''
renderBanner();
assert.equal(banner.hidden,true, 'ordinary accounting notes must not create a top banner');
const details = lab.children.find(c=>c && c.tag==='details');
assert.ok(details, 'detailed run notices must remain accessible');
const detailText = JSON.stringify(details);
assert.match(detailText,/not report|not available|missing/i);
assert.match(detailText,/unanswered/i);
assert.match(detailText,/in.flight/i);
assert.match(detailText,/independen/i);
assert.match(detailText,/correlation/i);
assert.match(detailText,/run-0/);
assert.doesNotMatch(detailText,/run-1|bad-field|reported-loss|clean-run/, 'other runs must not leak into the selected notice');
assert.equal(home.children.length,0, 'overview must not show unselected run warnings');
state.runId='clean'; renderBanner();
let selected=JSON.stringify(lab.children);
assert.match(selected,/clean-run/);
assert.doesNotMatch(selected,/run-0|bad-field|reported-loss|invalid|not.reported|never got a response/i);
state.runId='bad'; renderBanner(); selected=JSON.stringify(lab.children);
assert.match(selected,/bad-field/); assert.match(selected,/invalid/i);
assert.doesNotMatch(selected,/run-0|reported-loss|clean-run/);
state.runId='lost'; renderBanner(); selected=JSON.stringify(lab.children);
assert.match(selected,/reported-loss/); assert.match(selected,/2 started/);
assert.doesNotMatch(selected,/run-0|bad-field|clean-run/);
''')


def test_synthetic_source_and_file_errors_remain_visible():
    text = dashboard_text()
    source = 'function renderBanner() {' + text.split('function renderBanner() {', 1)[1].split('\nfunction showProblems(', 1)[0]
    run_javascript(r'''
const assert = require('assert');
const element = () => ({hidden:true, children:[], replaceChildren(...children){this.children=children}});
const banner = element(), lab = element(), home = element();
const $ = key => ({'#banner':banner, '#lab-run-notices':lab, '#home-run-notices':home}[key]);
const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat()});
const isMeasured = r => r.source === 'qnx-target';
let view='lab'; const currentView = () => view;
const state = {mode:'demo', liveError:null, live:{lastOk:0}, problems:['broken.json: invalid data'], runs:new Map()};
''' + source + r'''
renderBanner();
let visible = JSON.stringify(banner.children);
assert.match(visible,/Synthetic demo data/); assert.match(visible,/broken\.json: invalid data/);
state.mode='files'; state.runs.set('test',{label:'not-qnx', source:'linux-test-build',warning:null}); state.runId='test';
renderBanner(); visible=JSON.stringify(banner.children);
assert.match(visible,/Not measured on QNX/); assert.match(visible,/not-qnx/);
state.problems=[]; view='home'; renderBanner(); assert.equal(banner.hidden,true);
view='lab'; state.runs.set('measured',{label:'measured',source:'qnx-target',warning:null});
state.runId='measured'; renderBanner(); assert.equal(banner.hidden,true);
''')


def test_selected_run_accounting_and_interval_context_remain_accessible_without_global_warnings():
    text = dashboard_text()
    source = 'function renderBanner() {' + text.split('function renderBanner() {', 1)[1].split('\nfunction showProblems(', 1)[0]
    run_javascript(r'''
const assert = require('assert');
const element = () => ({hidden:true, children:[], replaceChildren(...children){this.children=children}});
const banner = element(), lab = element(), home = element();
const $ = key => ({'#banner':banner, '#lab-run-notices':lab, '#home-run-notices':home}[key]);
const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat()});
const isMeasured = () => true;
const currentView = () => 'lab';
const selected = {label:'chosen', source:'qnx-target', unanswered:0, inFlight:2,
  unansweredStatus:'reported', otherWarnings:[], warning:null};
const state = {mode:'live', liveError:null, live:{lastOk:0}, problems:[], runs:new Map([['x', selected]]), runId:'x'};
''' + source + r'''
renderBanner();
assert.equal(banner.hidden,true);
let text = JSON.stringify(lab.children);
assert.match(text,/unanswered/i); assert.match(text,/0/);
assert.match(text,/in.flight/i); assert.match(text,/2/);
assert.match(text,/independen/i); assert.match(text,/correlation/i);
selected.unanswered=3; selected.warning='3 started but never got a response';
renderBanner(); text = JSON.stringify(lab.children);
assert.match(text,/3/); assert.match(text,/never got a response/);
''')


def test_missing_and_invalid_metadata_have_distinct_statuses():
    text = dashboard_text()
    source = 'function buildRun(g) {' + text.split('function buildRun(g) {', 1)[1].split('/* A trace file holds', 1)[0]
    run_javascript(r'''
const assert = require('assert');
const normTraces = () => [], summarize = () => ({});
''' + source + r'''
const group = value => ({id:'x', results:{meta:{deadline_us:5, ...value}, rows:[{trial:1,t_signal:1,response_us:1}]}, files:[]});
assert.equal(buildRun(group({})).unansweredStatus, 'missing');
assert.equal(buildRun(group({unanswered:null})).unansweredStatus, 'missing');
assert.equal(buildRun(group({unanswered:-1})).unansweredStatus, 'invalid');
assert.equal(buildRun(group({unanswered:'0'})).unansweredStatus, 'invalid');
assert.equal(buildRun(group({unanswered:0})).unansweredStatus, 'reported');
assert.equal(buildRun(group({unanswered:2})).unansweredStatus, 'reported');
''')

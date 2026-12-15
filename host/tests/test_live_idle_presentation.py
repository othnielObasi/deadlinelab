"""The idle monitor is compact without confusing dashboard and target status."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(os.environ.get('DLAB_SOURCE_ROOT', Path(__file__).resolve().parents[2]))


def test_idle_monitor_has_setup_help_and_errors_are_not_collapsed():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for dashboard logic tests')
    html = (ROOT / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    code = html.split('/* LIVE_MONITOR_START */', 1)[1].split('/* LIVE_MONITOR_END */', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode:'live', monitor:{data:null,error:null,lastOk:0}};
const panel = {hidden:true, dataset:{}}; const status = {textContent:''};
const body = {children:[],replaceChildren(...x){this.children=x}};
const $ = s => s==='#live-monitor' ? panel : s==='#live-monitor-status' ? status : body;
const h = (tag,attrs,...children) => ({tag,attrs,children:children.flat()});
const fmtInt = n => String(n);
''' + code + r'''
const text = () => JSON.stringify([status.textContent,body.children]);
state.monitor.data={state:'idle',deadlines:[]}; renderLiveMonitor();
assert.equal(panel.dataset.idle, 'true');
assert.match(text(), /no active recording/i);
assert.match(text(), /how to connect/i);
assert.match(text(), /--live/);
assert.match(text(), /live-follow/);
assert.doesNotMatch(text(), /complete recording|0 events/i);
state.monitor.error='connection failed'; renderLiveMonitor();
assert.equal(panel.dataset.idle, 'false');
assert.match(text(), /unavailable|could not be reached/i);
state.monitor.error=null;
state.monitor.data={state:'recording',events:10,dropped:0,deadlines:[]}; renderLiveMonitor();
assert.equal(panel.dataset.idle, 'false');
assert.match(text(), /recording in progress/i);
state.monitor.data={state:'stale',events:10,dropped:0,deadlines:[]}; renderLiveMonitor();
assert.equal(panel.dataset.idle, 'false'); assert.match(text(), /stale/i);
state.monitor.data={state:'finished',events:10,dropped:0,deadlines:[]}; renderLiveMonitor();
assert.equal(panel.dataset.idle, 'false'); assert.match(text(), /verification/i);
'''
    result = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_dashboard_connection_label_does_not_claim_target_is_live():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for dashboard logic tests')
    html = (ROOT / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    code = 'function renderSourceStatus' + html.split('function renderSourceStatus', 1)[1].split('\nfunction renderBanner', 1)[0]
    harness = r'''
const assert = require('assert');
const state={mode:'live',runs:new Map(),live:{lastOk:Date.now()},liveError:null};
const el={children:[],attrs:{},setAttribute(k,v){this.attrs[k]=v},removeAttribute(k){delete this.attrs[k]},replaceChildren(...items){this.children=items}};
const $=()=>el; const h=(tag,attrs,...children)=>({tag,attrs,children});
''' + code + r'''
renderSourceStatus();
let view=JSON.stringify(el.children);
assert.match(view,/Connected/i);
assert.match(el.attrs['aria-label'],/dashboard connected/i);
assert.doesNotMatch(view,/Live, updated/i);
state.liveError='disconnected'; renderSourceStatus();
view=JSON.stringify(el.children);
assert.match(view,/connection lost/i);
state.mode='files'; state.runs=new Map([['one',{}]]); renderSourceStatus();
assert.equal(el.attrs['aria-label'],undefined); assert.equal(el.title,'');
assert.match(JSON.stringify(el.children),/1 run from files/i);
'''
    result = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr

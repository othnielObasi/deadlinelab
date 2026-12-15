"""An idle monitor is discoverable without displacing the results view."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(os.environ.get('DLAB_SOURCE_ROOT', Path(__file__).resolve().parents[2]))


def test_monitor_toggle_transitions_and_automatic_attention():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for dashboard logic tests')
    html = (ROOT / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    code = html.split('/* LIVE_MONITOR_START */', 1)[1].split('/* LIVE_MONITOR_END */', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode:'live', monitor:{data:null,error:null,lastOk:0}};
const panel = {hidden:true,dataset:{},focus(){document.activeElement=this}};
const status={textContent:''}, body={children:[],replaceChildren(...x){this.children=x}};
const toggle={hidden:true,textContent:'',attrs:{},callbacks:{},
  setAttribute(k,v){this.attrs[k]=String(v)},addEventListener(k,v){this.callbacks[k]=v},
  click(){this.callbacks.click()}};
const document={activeElement:null,getElementById(id){return id==='monitor-toggle'?toggle:null}};
const $=s=>s==='#live-monitor'?panel:s==='#live-monitor-status'?status:body;
const h=(tag,attrs,...children)=>({tag,attrs,children:children.flat()}); const fmtInt=String;
''' + code + r'''
renderLiveMonitor();
assert.equal(panel.hidden,true); assert.equal(toggle.hidden,false);
assert.match(toggle.textContent,/check/i); assert.equal(toggle.attrs['aria-expanded'],'false');
assert.match(toggle.attrs['aria-label'],/checking recording status/i);
state.monitor.data={state:'idle',deadlines:[]}; renderLiveMonitor();
assert.equal(panel.hidden,true); assert.match(toggle.textContent,/idle/i);
assert.match(toggle.attrs['aria-label'],/no active recording/i);
toggle.click(); assert.equal(panel.hidden,false); assert.equal(toggle.attrs['aria-expanded'],'true');
assert.match(JSON.stringify(body.children),/--live/); assert.match(JSON.stringify(body.children),/live-follow/);
renderLiveMonitor(); assert.equal(panel.hidden,false); assert.equal(toggle.attrs['aria-expanded'],'true');
toggle.click(); assert.equal(panel.hidden,true); assert.equal(toggle.attrs['aria-expanded'],'false');
document.activeElement=toggle;
state.monitor.data={state:'recording',events:2,dropped:0,deadlines:[]}; renderLiveMonitor();
assert.equal(panel.hidden,false); assert.equal(toggle.hidden,true); assert.equal(document.activeElement,panel);
assert.match(status.textContent,/recording in progress/i);
for(const next of ['stale','finished','error']) {
  state.monitor.data={state:next,events:2,dropped:0,deadlines:[]}; renderLiveMonitor();
  assert.equal(panel.hidden,false, next); assert.equal(toggle.hidden,true, next);
}
state.monitor.data={state:'idle',deadlines:[]}; state.monitor.error='network'; renderLiveMonitor();
assert.equal(panel.hidden,false); assert.equal(toggle.hidden,true); assert.match(status.textContent,/unavailable/i);
state.mode='files'; renderLiveMonitor(); assert.equal(panel.hidden,true); assert.equal(toggle.hidden,true);
'''
    result = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


def test_monitor_control_is_a_named_button():
    html = (ROOT / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    assert 'id="monitor-toggle"' in html
    assert 'aria-controls="live-monitor"' in html

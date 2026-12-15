"""Live distributions must use safe, consistent complete sample counts."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_histogram_is_truthful_accessible_and_fails_closed():
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for browser logic tests')
    html = (Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    code = html.split('/* LIVE_MONITOR_START */', 1)[1].split('/* LIVE_MONITOR_END */', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode:'live', monitor:{data:null,error:null,lastOk:1}};
const panel = {hidden:true, clientWidth:720}; const status = {textContent:''};
const body = {children:[],replaceChildren(...items){this.children=items}};
const $ = (s) => s === '#live-monitor' ? panel : s === '#live-monitor-status' ? status : body;
const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat(),
 appendChild(child){this.children.push(child)}, setAttribute(k,v){this.attrs[k]=v}, addEventListener() {}});
const svgEl=(tag, attrs={}, parent=null)=>{const e={tag,attrs,children:[]};if(parent)parent.children.push(e);return e};
const fmtInt=(n)=>Math.round(n).toLocaleString('en-GB');
''' + code + r'''
const bounds=[0.25,0.5,0.75,1,1.25,1.5,2,null];
const counts=[1,0,1,1,0,0,1,0];
const histogram=()=>({basis:'deadline_fraction',total:4,buckets:bounds.map((upper_fraction,i)=>({upper_fraction,count:counts[i]}))});
const row={name:'brake',budget_us:1000,responses:4,misses:1,p50_us:300,p99_us:1800,
 histogram:histogram(), p99_caution:'small sample caution'};
state.monitor.data={state:'recording',events:10,dropped:0,queued:0,loss_state:'observed',deadlines:[row],coverage:'bounded sample'};
const view=()=>JSON.stringify([status.textContent,body.children]);
const flatten=(v)=>v&&typeof v==='object'?[v,...(v.children||[]).flatMap(flatten)]:[];
const nodes=()=>body.children.flatMap(flatten);
renderLiveMonitor(); let s=view();
assert.match(s,/latency distribution/i); assert.match(s,/all 4 matched/i);
assert.match(s,/provisional/i); assert.match(s,/\[0%, 25%\]/);
assert.match(s,/\(75%, 100%\]/); assert.match(s,/\(200%, ∞\)/);
assert.match(s,/exactly.*deadline.*on time/i);
assert.equal(nodes().filter((n)=>n.attrs && n.attrs.class==='hist-bar').length,8);
assert.ok(nodes().some((n)=>n.tag==='svg' && n.attrs['aria-label'] && /distribution/i.test(n.attrs['aria-label'])));
assert.ok(nodes().some((n)=>n.tag==='details' && JSON.stringify(n).includes('Distribution data')));
assert.ok(nodes().some((n)=>n.attrs && n.attrs.class==='hist-deadline'));
assert.doesNotMatch(s,/NaN|undefined/);
state.monitor.data.state='stale'; renderLiveMonitor(); s=view();
assert.match(s,/stale or stopped snapshot/i);
assert.equal(nodes().filter((n)=>n.attrs && n.attrs.class==='hist-bar').length,8);
state.monitor.data.state='recording';
const invalid=()=>{renderLiveMonitor(); const out=view(); assert.match(out,/distribution unavailable/i);
 assert.equal(nodes().filter((n)=>n.attrs && n.attrs.class==='hist-bar').length,0);};
row.histogram=null; invalid();
row.histogram=histogram(); row.histogram.total=3; invalid();
row.histogram=histogram(); row.histogram.buckets[1].count=-1; invalid();
row.histogram=histogram(); row.histogram.buckets[1].count=0.5; invalid();
row.histogram=histogram(); row.histogram.buckets[1].count=Number.MAX_SAFE_INTEGER+1; invalid();
row.histogram=histogram(); row.histogram.buckets[1].upper_fraction=0.6; invalid();
row.histogram=histogram(); row.histogram.buckets.pop(); invalid();
row.histogram=histogram(); row.histogram.buckets[0].count=0; invalid();
row.histogram=histogram(); row.misses=0; invalid();
row.misses=1; row.histogram=histogram(); row.error='unsafe pairing'; renderLiveMonitor(); s=view();
assert.match(s,/unsafe pairing/); assert.doesNotMatch(s,/latency distribution/i);
row.error=null; row.responses=0; row.misses=0; row.histogram={basis:'deadline_fraction',total:0,buckets:bounds.map((upper_fraction)=>({upper_fraction,count:0}))};
renderLiveMonitor(); s=view(); assert.match(s,/No matched completed responses/i);
assert.equal(nodes().filter((n)=>n.attrs && n.attrs.class==='hist-bar').length,0);
'''
    run = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr

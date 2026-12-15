"""Live charts show only observed, bounded and provisional response data."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_live_chart_shows_measured_points_budget_and_accessible_table():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is needed for browser logic tests")
    dashboard = Path(__file__).resolve().parents[2] / "dashboard" / "index.html"
    html = dashboard.read_text(encoding="utf-8")
    code = html.split("/* LIVE_MONITOR_START */", 1)[1].split("/* LIVE_MONITOR_END */", 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode:'live', monitor:{data:null,error:null,lastOk:1}};
const panel = {hidden:true, clientWidth: 720}; const status = {textContent:''};
const body = {children:[],replaceChildren(...items){this.children=items}};
const $ = (s) => s === '#live-monitor' ? panel : s === '#live-monitor-status' ? status : body;
const h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat(),
  appendChild(child){this.children.push(child)}, setAttribute(k,v){this.attrs[k]=v},
  addEventListener() {}});
const svgEl = (tag, attrs={}, parent=null) => { const e={tag, attrs, children:[]}; if(parent) parent.children.push(e); return e; };
const fmtInt = (v) => Math.round(v).toLocaleString('en-GB');
''' + code + r'''
const row = {name:'brake',budget_us:1000,responses:2,misses:1,p50_us:850,p99_us:1193,
  sample_span_us:2000000,sample_events:8,points_total:2,points_mode:'all',
  p99_caution:'p99 is unstable with a small sample',sample_event_limit_truncated:false,
  points:[{t_us:100000,response_us:500,late:false},{t_us:1800000,response_us:1200,late:true}]};
state.monitor.data={state:'recording',events:8,dropped:0,queued:0,loss_state:'observed',
  deadlines:[row],coverage:'bounded sample',source:'qnx-target'};
const view = () => JSON.stringify([status.textContent,body.children]);
renderLiveMonitor();
let s=view();
assert.match(s,/Response time in the recent sample/);
assert.match(s,/deadline.*1 ms/i);
assert.match(s,/earliest.*event/i);
assert.match(s,/"tag":"circle"/);
assert.match(s,/"tag":"polygon"/);
assert.match(s,/"tag":"details"/);
assert.match(s,/"tag":"table"/);
assert.match(s,/p99 is unstable/i);
assert.match(s,/unanswered.*unknown|in.flight.*unknown/i);
assert.doesNotMatch(s,/NaN|undefined/);

// Real target ticks can differ by much less than one microsecond. Rounded
// text must preserve nonzero values and distinguish observations straddling
// the deadline; labels must not claim greater accuracy than they display.
assert.equal(monitorTime(0.0004), '0.4 ns');
assert.notEqual(monitorTime(0.00074, 0.00075), monitorTime(0.00075));
assert.notEqual(monitorTime(0.00076, 0.00075), monitorTime(0.00075));
assert.notEqual(monitorTime(0.9999999999999999, 1), monitorTime(1));
assert.ok(parseFloat(monitorTime(Number.MIN_VALUE)) > 0);
assert.doesNotMatch(monitorTime(Number.MAX_VALUE), /Infinity|NaN/);
assert.notEqual(monitorTime(Number.MAX_VALUE - 2**971, Number.MAX_VALUE), monitorTime(Number.MAX_VALUE));
row.budget_us=0.00075; row.points=[{t_us:100000,response_us:0.00074,late:false},{t_us:1800000,response_us:0.00076,late:true}];
renderLiveMonitor(); s=view();
assert.match(s,/0\.74 ns/); assert.match(s,/0\.76 ns/); assert.match(s,/0\.75 ns/);
assert.match(s,/rounded/i); assert.doesNotMatch(s,/exact values/i);
const flatten = (v) => v && typeof v === 'object' ? [v, ...(v.children || []).flatMap(flatten)] : [];
const nodes = body.children.flatMap(flatten);
const normalPoint = nodes.find((v) => v.tag === 'circle');
const latePoint = nodes.find((v) => v.tag === 'polygon');
assert.ok(normalPoint && latePoint);
const lateY = Number(latePoint.attrs.points.split(' ')[0].split(',')[1]) + 5;
assert.ok(Math.abs(normalPoint.attrs.cy - lateY) > 1, 'nanosecond values must be visually separated');
row.budget_us=1000; row.points=[{t_us:100000,response_us:500,late:false},{t_us:1800000,response_us:1200,late:true}];

row.points_mode='bucket_max'; row.points_total=1000; row.responses=1000;
row.sample_event_limit_truncated=true; row.sample_bytes_truncated=true;
state.monitor.data.tail_truncated=true;
state.monitor.data.state='stale'; renderLiveMonitor(); s=view();
assert.match(s,/stale/i);
assert.match(s,/bucket maxima/i);
assert.match(s,/slowest response in a consecutive group/i);
assert.match(s,/older.*events|events.*discarded/i);
assert.match(s,/older recording bytes were omitted/i);
assert.match(s,/relay retained only recent recording bytes/i);
assert.match(s,/1,000/);

const healthy = [{t_us:100000,response_us:500,late:false},{t_us:1800000,response_us:1200,late:true}];
const rejectCounts = () => { renderLiveMonitor(); const out=view();
  assert.match(out,/chart unavailable.*count/i); assert.doesNotMatch(out,/"tag":"svg"/); };
row.points=healthy; row.points_mode='all'; row.responses=2; row.points_total=NaN; rejectCounts();
row.points_total=3; rejectCounts(); // total disagrees with response count
row.responses=3; rejectCounts(); // all-mode point count disagrees
row.points_mode='bucket_max'; row.responses=1; row.points_total=1; rejectCounts(); // more points than matches
row.responses=2; row.points_total=2; row.points_mode='all';
row.points=[{t_us:NaN,response_us:4,late:true},{t_us:1,response_us:-2,late:false}];
renderLiveMonitor(); s=view();
assert.doesNotMatch(s,/NaN|undefined/);
assert.match(s,/invalid|no valid/i);

row.pairing_caution='A sampled call may lack its matching start';
row.responses=0; row.points_total=0; row.points=[];
renderLiveMonitor(); s=view();
assert.match(s,/A sampled call may lack its matching start/);
assert.match(s,/provisional/i);
assert.match(s,/No matched responses are available/);

row.error='Cannot safely pair a truncated sample';
row.points=[{t_us:100,response_us:50,late:false}];
renderLiveMonitor(); s=view();
assert.match(s,/Cannot safely pair a truncated sample/);
assert.match(s,/A sampled call may lack its matching start/);
assert.doesNotMatch(s,/Response time in the recent sample/);
assert.doesNotMatch(s,/"tag":"circle"/);
'''
    run = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr

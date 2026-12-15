"""Regression checks for the dashboard's historical measurement views."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


def run_js(source):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is needed for dashboard logic tests')
    result = subprocess.run([node, '-e', source], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr


def html():
    path = os.environ.get('DLAB_DASHBOARD')
    if path:
        return Path(path).read_text(encoding='utf-8')
    return (Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html').read_text(encoding='utf-8')


def chunk(text, start, end):
    return start + text.split(start, 1)[1].split(end, 1)[0]


def test_completed_and_unanswered_results_are_explicitly_distinguished():
    text = html()
    code = chunk(text, 'const Z95 =', '/* =====================================================================\n   Parsing')
    code += chunk(text, 'function buildRun(g) {', '/* A trace file holds')
    code += chunk(text, 'function renderHero() {', '/* Show the player')
    run_js(r'''
const assert = require('assert');
const normTraces = () => [];
const elements = Object.fromEntries(['#headline','#hero-lede','#hero-facts','#track','#replay-readout','#replay-trial'].map(k => [k,{textContent:'', children:[], replaceChildren(...c){this.children=c}}]));
const $ = k => elements[k];
const h = (tag, attrs, ...children) => ({tag, children: children.flat()});
const fmtInt = String, fmtPct = n => (100*n).toFixed(2)+'%', fmtMs = n => (n/1000).toFixed(2)+' ms';
const words = () => ({full:'responses', one:'response', many:'responses'});
const isMeasured = () => true, startPlayer = () => {}, currentView = () => 'lab';
const APP_MODE = 'production', state = {live:{lastOk:true}}, players = {lab:{}};
let active; const current = () => active;
''' + code + r'''
const group = meta => ({id:'x', results:{meta, rows:[{trial:1,t_signal:1,t_arrive:2,response_us:4,miss:false}]}, files:[]});
active = buildRun(group({deadline_us:5, unanswered:1, in_flight:1}));
assert.equal(active.unanswered, 1); assert.equal(active.inFlight, 1);
renderHero();
let display = JSON.stringify([elements['#headline'],elements['#hero-lede'],elements['#hero-facts']]);
assert.match(display, /unanswered/i); assert.match(display, /completed/i);
assert.equal(active.inFlight, 1);
active = buildRun(group({deadline_us:5}));
assert.equal(active.unanswered, null);
renderHero(); display = JSON.stringify([elements['#headline'],elements['#hero-lede'],elements['#hero-facts']]);
assert.match(display, /not reported/i); assert.doesNotMatch(display, /All 1 responses arrived on time/);
active = buildRun(group({deadline_us:5, unanswered:-1, in_flight:'1'}));
assert.equal(active.unanswered, null); assert.equal(active.inFlight, null);
''')


def test_tail_uses_strict_exceedance_and_never_overlays_different_budgets():
    text = html()
    code = chunk(text, 'function renderTail() {', '\nfunction verdictChip(')
    run_js(r'''
const assert = require('assert');
let tips, shapes = [];
const boxes = {'#tail-chart':{clientWidth:400,replaceChildren(...c){this.children=c}}, '#tail-legend':{replaceChildren(...c){this.children=c}}, '#compare-panel':{replaceChildren(){}}};
const $ = k => boxes[k], h = (tag, attrs, ...children) => ({tag, attrs, children:children.flat()});
const svgEl = (tag, attrs, parent) => { const x={tag,attrs,events:{},children:[], addEventListener(n,fn){this.events[n]=fn},setAttribute(){}, getBoundingClientRect(){return {left:0,width:400}}}; if(parent) parent.children.push(x); shapes.push(x); return x; };
const ticks=()=>[], fmtMs=n=>String(n),fmtPct=n=>(100*n).toFixed(3)+'%',fmtInt=String,words=()=>({many:'responses',one:'response'});
const selected=()=>null,showTip=(e,r)=>{tips=r},hideTip=()=>{},renderCompare=()=>{};
const run = {label:'A',deadlineUs:5000,summary:{trials:2,misses:1,max:6000,sorted:[5000,6000]}};
let other = {label:'B',deadlineUs:10000,summary:{trials:2,misses:1,max:12000,sorted:[5000,12000]}};
const current=()=>run,compared=()=>other;
''' + code + r'''
renderTail();
assert.doesNotMatch(JSON.stringify(boxes['#tail-legend'].children), /"B"/);
assert.equal(shapes.filter(s=>s.tag==='path').length,1);
const expectedY=(p)=>(14 + (-Math.log10(p))*252).toFixed(1);
assert.ok(shapes.find(s=>s.tag==='path').attrs.d.includes(`H307.8V${expectedY(0.5)}`), 'step after first result must show half slower');
assert.doesNotMatch(shapes.find(s=>s.tag==='path').attrs.d, /V266\.0/, 'zero must not appear as the lowest log tick');
assert.match(JSON.stringify(boxes['#tail-chart'].children), /tail data as a table/i);
// The 5 ms response meets the 5 ms deadline and is not strictly slower.
const hit=shapes.find(s=>s.tag==='rect'&&s.attrs.fill==='transparent');
hit.events.mousemove({clientX:54 + (5000/6500)*330});
assert.match(JSON.stringify(tips), /50\.000% slower \(1\)/);
run.summary={trials:3,misses:1,max:6000,sorted:[5000,5000,6000]}; shapes=[];
renderTail();
assert.ok(shapes.find(s=>s.tag==='path').attrs.d.includes(`H307.8V${expectedY(1/3)}`), 'ties must leave together');
other=null; run.summary={trials:3000,misses:0,max:3000,sorted:Array.from({length:3000},(_,i)=>i+1)}; shapes=[];
renderTail(); assert.match(JSON.stringify(boxes['#tail-legend'].children), /reduced|downsampl/i);
assert.match(JSON.stringify(boxes['#tail-legend'].children), /all recorded completed.response values/i);
''')


def test_unsafe_cycle_stamps_use_recorded_response_and_authoritative_status():
    text = html()
    code = chunk(text, 'const Z95 =', '/* =====================================================================\n   Parsing')
    code += chunk(text, 'function buildRun(g) {', '/* A trace file holds')
    run_js(r'''
const assert=require('assert'); const normTraces=()=>[];
''' + code + r'''
const row={trial:1,t_signal:9007199254740992,t_arrive:9007199254740994,response_us:1.5,miss:true};
const group=row=>({id:'x',results:{meta:{deadline_us:5,cycles_per_sec:1000000,unanswered:0},rows:[row]},files:[]});
const run=buildRun(group(row));
assert.equal(run.trials[0].r,1.5); assert.strictEqual(run.trials[0].miss,true);
assert.match(run.warning,/unsafe|precision/i); assert.match(run.warning,/round|approx/i);
const noResponse={...row}; delete noResponse.response_us;
assert.throws(()=>buildRun(group(noResponse)),/response_us/i);
const noFlag={...row}; delete noFlag.miss;
assert.throws(()=>buildRun(group(noFlag)),/miss/i);
for (const value of [0, -1, Infinity, NaN]) {
  const bad=group(row); bad.results.meta.deadline_us=value;
  assert.throws(()=>buildRun(bad),/deadline/i);
}
for (const value of [0, -1, Infinity, NaN, '1000000']) {
  const bad=group(row); bad.results.meta.cycles_per_sec=value;
  assert.throws(()=>buildRun(bad),/cycles_per_sec/i);
}
const legacy=group({...row,t_signal:1,t_arrive:2,response_us:1.5});
delete legacy.results.meta.cycles_per_sec;
assert.equal(buildRun(legacy).trials[0].r,1.5);
''')


def test_invalid_cycle_timestamps_are_rejected_without_assuming_a_clock():
    text = html()
    code = chunk(text, 'const Z95 =', '/* =====================================================================\n   Parsing')
    code += chunk(text, 'function buildRun(g) {', '/* A trace file holds')
    run_js(r'''
const assert=require('assert'); const normTraces=()=>[];
''' + code + r'''
const group=(row,clock)=>({id:'x',results:{meta:{deadline_us:5,...(clock?{cycles_per_sec:1000000}:{})},rows:[row]},files:[]});
const valid={trial:1,t_signal:10,t_arrive:12,response_us:2,miss:false};
for (const clock of [true,false]) {
  for (const row of [
    {...valid,t_signal:-1}, {...valid,t_arrive:-1},
    {...valid,t_signal:Infinity}, {...valid,t_arrive:NaN},
    {...valid,t_signal:1.5}, {...valid,t_arrive:12.5},
    {...valid,t_signal:'10'}, {...valid,t_arrive:null},
    {...valid,t_signal:12,t_arrive:10},
  ]) assert.throws(()=>buildRun(group(row,clock)),/timestamp|cycle|arrival/i);
  assert.equal(buildRun(group(valid,clock)).trials[0].r,2);
}
const large={...valid,t_signal:9007199254740992,t_arrive:9007199254740994,response_us:1.5,miss:true};
assert.equal(buildRun(group(large,true)).trials[0].r,1.5);
const legacy={...valid}; delete legacy.t_arrive;
assert.equal(buildRun(group(legacy,false)).trials[0].r,2);
assert.throws(()=>buildRun(group(legacy,true)),/timestamp|cycle|arrival/i);
''')


def test_margin_never_invents_metadata_and_has_accessible_values():
    text = html()
    code = chunk(text, 'function renderMargin() {', '/* =====================================================================\n   Evidence gate')
    run_js(r'''
const assert=require('assert');
const state={runs:new Map([['x',{margin:true}]])};
const body={replaceChildren(...c){this.children=c}}; const $=()=>body;
const make=(tag,attrs,...children)=>({tag,attrs,children:children.flat(),clientWidth:500,
 append(...c){this.children.push(...c)},replaceChildren(...c){this.children=c},addEventListener(){},setAttribute(){}});
const h=make, svgEl=(t,a,p)=>{const x=make(t,a);if(p)p.append(x);return x},ticks=()=>[],showSection=()=>{},showTip=()=>{},hideTip=()=>{};
const fmtMs=x=>(x/1000).toFixed(2)+' ms',fmtPct=x=>(x*100).toFixed(0)+'%';
const run={margin:{deadline_us:5000,messages:[{message:'sensor',from:'a',to:'b',margin_us:1000}]}}; const current=()=>run;
''' + code + r'''
renderMargin(); const view=JSON.stringify(body.children);
assert.match(view,/unknown/i); assert.doesNotMatch(view,/Steps of 50|10 replays/);
assert.match(view,/"tag":"table"/); assert.match(view,/sensor/);
''')


def test_dense_misses_are_bounded_but_preserve_actual_slowest_markers():
    text = html()
    code = chunk(text, 'function liveTimeUnit(', 'function monitorTime(')
    code += chunk(text, 'function renderEvery() {', '/* =====================================================================\n   Tail:')
    run_js(r'''
const assert=require('assert'); let shapes=[];
const boxes={'#every-chart':{clientWidth:400,replaceChildren(){},focus(){}},'#every-legend':{replaceChildren(...c){this.children=c},append(...c){this.children.push(...c)}},'#every-table':{replaceChildren(...c){this.children=c}}};
const $=k=>boxes[k], h=(tag,attrs,...children)=>({tag,attrs,children:children.flat(),addEventListener(){}});
const svgEl=(tag,attrs,parent)=>{const x={tag,attrs,children:[],addEventListener(){},setAttribute(){}};if(parent)parent.children.push(x);shapes.push(x);return x};
const state={zoom:{every:null},refocus:false},selected=()=>null,words=()=>({one:'response',many:'responses'}),fmtInt=String,fmtMs=String,fmtGap=String,fmtSec=String,ticks=()=>[],attachBrush=()=>{},showTip=()=>{},hideTip=()=>{},selectTrial=()=>{},resetButton=()=>({}),showTipAt=()=>{};
const trials=Array.from({length:3000},(_,i)=>({n:i+1,t:i,r:10+i%5,miss:true}));
const run={trials,late:trials,faults:[],deadlineUs:5,summary:{trials:3000,misses:3000}};
const current=()=>run,lateStops=r=>r.late;
''' + code + r'''
renderEvery();
const dots=shapes.filter(s=>s.tag==='circle'&&s.attrs.class==='miss-dot');
assert.ok(dots.length < 300,`expected bounded dots, got ${dots.length}`);
assert.match(JSON.stringify(boxes['#every-legend'].children),/group|bin/i);
assert.match(shapes.find(s=>s.tag==='svg').attrs['aria-label'], /group/i);
run.deadlineUs=5000; run.trials=[{n:1,t:0,r:5000.1,miss:true}]; run.late=run.trials;
run.summary={trials:1,misses:1}; shapes=[]; renderEvery();
const table=JSON.stringify(boxes['#every-table'].children);
assert.match(table,/Deadline/); assert.match(table,/5\.0001 ms/); assert.match(table,/5 ms/);
''')


def test_margin_invalid_data_is_unavailable_and_large_margin_is_not_clipped():
    text = html()
    code = chunk(text, 'function renderMargin() {', '/* =====================================================================\n   Evidence gate')
    run_js(r'''
const assert=require('assert');
const state={runs:new Map([['x',{margin:true}]])};
const body={replaceChildren(...c){this.children=c}}; const $=()=>body;
const make=(tag,attrs,...children)=>({tag,attrs,children:children.flat(),clientWidth:500,
 append(...c){this.children.push(...c)},replaceChildren(...c){this.children=c},addEventListener(){},setAttribute(){}});
const h=make, svgEl=(t,a,p)=>{const x=make(t,a);if(p)p.append(x);return x},ticks=()=>[],showSection=()=>{},showTip=()=>{},hideTip=()=>{};
const fmtMs=x=>(x/1000).toFixed(2)+' ms',fmtPct=x=>(x*100).toFixed(0)+'%',fmtInt=String;
const emptyState=(title,description)=>h('div',{},title,description);
const valid={message:'sensor',from:'a',to:'b',margin_us:1000};
const run={margin:null}; const current=()=>run;
''' + code + r'''
const invalid=[
  {deadline_us:5000,messages:[]}, {deadline_us:5000,messages:null},
  {deadline_us:0,messages:[valid]}, {deadline_us:Infinity,messages:[valid]},
  {deadline_us:5000,messages:[{...valid,margin_us:-1}]},
  {deadline_us:5000,messages:[{...valid,margin_us:NaN}]},
  {deadline_us:5000,messages:[{...valid,message:''}]},
  {deadline_us:5000,messages:[{...valid,from:null}]},
  {deadline_us:5000,messages:[{...valid,to:3}]},
];
for(const margin of invalid){
  run.margin=margin; assert.doesNotThrow(renderMargin);
  const view=JSON.stringify(body.children); assert.match(view,/unavailable|no measured margins/i);
  assert.doesNotMatch(view,/NaN|undefined/);
}
run.margin={deadline_us:5000,messages:[{...valid,margin_us:9000}]};
renderMargin();
const svg=body.children[0].children[0].children[0];
const bar=svg.children.find(c=>c.tag==='rect');
assert.ok(bar.attrs.width <= 200,`margin bar exceeds plot: ${bar.attrs.width}`);
assert.match(JSON.stringify(body.children),/9\.00 ms/);
''')


def test_margin_chart_bounds_large_valid_inputs_to_actual_tightest_500():
    text = html()
    code = chunk(text, 'function renderMargin() {', '/* =====================================================================\n   Evidence gate')
    run_js(r'''
const assert=require('assert');
const state={runs:new Map([['x',{margin:true}]])};
const body={replaceChildren(...c){this.children=c}}; const $=()=>body;
const make=(tag,attrs,...children)=>({tag,attrs,children:children.flat(),clientWidth:500,
 append(...c){this.children.push(...c)},replaceChildren(...c){this.children=c},addEventListener(){},setAttribute(){}});
const h=make, svgEl=(t,a,p)=>{const x=make(t,a);if(p)p.append(x);return x},ticks=()=>[],showSection=()=>{},showTip=()=>{},hideTip=()=>{};
const fmtMs=x=>(x/1000).toFixed(2)+' ms',fmtPct=x=>(x*100).toFixed(0)+'%',fmtInt=String;
const emptyState=(title,description)=>h('div',{},title,description);
const messages=Array.from({length:620},(_,i)=>({message:'m'+i,from:'a',to:'b',margin_us:620-i}));
const run={margin:{deadline_us:10,messages}},current=()=>run;
''' + code + r'''
renderMargin();
const panel=body.children[0], svg=panel.children[0].children[0];
const bars=svg.children.filter(c=>c.tag==='rect');
assert.equal(bars.length,500);
assert.match(JSON.stringify(panel.children),/showing 500 of 620.*tightest first/i);
assert.equal(Math.max(...bars.map(b=>b.attrs.width)),200);
assert.match(JSON.stringify(svg),/m619/); assert.match(JSON.stringify(svg),/m120/);
assert.doesNotMatch(JSON.stringify(svg),/"m119"/);
''')

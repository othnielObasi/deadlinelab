from test_historical_dashboard import html, chunk, run_js


def test_headline_prioritizes_completed_results_but_accounting_remains_visible():
    code = chunk(html(), 'function renderHero() {', '/* Show the player')
    run_js(r'''
const assert = require('assert');
const elements = Object.fromEntries(['#headline','#hero-lede','#hero-facts','#track','#replay-readout','#replay-trial'].map(k => [k,{textContent:'',children:[],replaceChildren(...c){this.children=c}}]));
const $ = k => elements[k];
const h = (tag, attrs, ...children) => ({tag,attrs,children:children.flat()});
const fmtInt=String, fmtPct=n=>(100*n).toFixed(2)+'%', fmtMs=n=>(n/1000).toFixed(2)+' ms';
const words=()=>({full:'responses',one:'response',many:'responses'});
const isMeasured=()=>true, startPlayer=()=>{}, currentView=()=> 'lab';
const APP_MODE='production', state={live:{lastOk:true}}, players={lab:{}};
let active={label:'test',deadlineUs:5,unanswered:null,inFlight:null,source:'qnx-target',summary:{trials:100,misses:10,missRate:.1,lo:0,hi:1,p50:2,p99:6,max:7,enough:true}};
const current=()=>active;
''' + code + r'''
renderHero();
let title=JSON.stringify(elements['#headline']);
let facts=JSON.stringify(elements['#hero-facts']);
assert.match(title,/visually-hidden/); assert.match(title,/completed responses only/); assert.doesNotMatch(title,/unanswered/i);
assert.match(JSON.stringify(elements['#hero-lede']),/completed responses only.*unanswered.*not reported/i);
assert.match(facts,/miss rate \(completed\)/i);
active.unanswered=2; renderHero();
title=JSON.stringify(elements['#headline']); facts=JSON.stringify(elements['#hero-facts']);
assert.doesNotMatch(title,/unanswered/i); assert.match(facts,/miss rate \(completed\)/i);
assert.match(JSON.stringify(elements['#hero-lede']),/2 unanswered/i);
active.unanswered=null; active.unansweredStatus='invalid'; renderHero();
assert.match(JSON.stringify(elements['#hero-lede']),/unanswered count is invalid/i);
active.unanswered=0; active.unansweredStatus='reported'; renderHero();
assert.doesNotMatch(JSON.stringify(elements['#hero-lede']),/unanswered/i);
''')

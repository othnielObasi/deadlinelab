"""The dashboard never presents live status as final or silently hides loss."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_live_monitor_displays_partial_unknown_stale_and_stopped_states():
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is needed for browser logic tests')
    html = (Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    assert 'id="live-monitor"' in html
    assert '/* LIVE_MONITOR_START */' in html and '/* LIVE_MONITOR_END */' in html
    code = html.split('/* LIVE_MONITOR_START */', 1)[1].split('/* LIVE_MONITOR_END */', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode: 'live', monitor: {data: null, error: null, lastOk: 0}};
const panel = {hidden: true};
const status = {textContent: ''};
const body = {children: [], replaceChildren(...items) {this.children = items}};
const $ = (selector) => selector === '#live-monitor' ? panel : selector === '#live-monitor-status' ? status : body;
const h = (tag, attrs, ...children) => ({tag, attrs, children: children.flat()});
const fmtInt = (n) => Math.round(n).toLocaleString('en-GB');
''' + code + r'''
const view = () => JSON.stringify([status.textContent, body.children]);
renderLiveMonitor();
assert.equal(panel.hidden, false);
assert.match(view(), /waiting|not yet available/i);
state.monitor.data = {state: 'idle', events: null, deadlines: []};
renderLiveMonitor();
assert.match(view(), /no active recording/i);
assert.match(view(), /no recording status/i);
assert.doesNotMatch(view(), /0 events|complete recording/i);
state.monitor.data = {state: 'recording', provisional: true, elapsed_seconds: 4.1,
  events: 1234, responses: null, misses: null, dropped: null, queued: 2,
  updated_at: null, coverage: 'recent sample only', deadlines: []};
renderLiveMonitor();
assert.match(view(), /provisional/i);
assert.match(view(), /1,234/);
assert.match(view(), /unknown/i);
assert.match(view(), /recent sample only/i);
assert.doesNotMatch(view(), /Fix accepted|Reproduced/);
state.monitor.error = 'connection failed';
state.monitor.lastOk = Date.now();
renderLiveMonitor();
assert.match(view(), /stale|connection lost/i);
state.monitor.error = null;
state.monitor.data = {state: 'stale', events: 100, dropped: 3, queued: 0, loss_state: 'loss-detected',
  deadlines: [{name: 'brake', budget_us: 1000, responses: 20, misses: 3, p50_us: 42, p99_us: 999}],
  coverage: 'recent bounded sample', analytics_error: 'a measurement was unavailable',
  label: 'test run', session: 'abc', source: 'qnx-target', capture_coverage: 'discovery',
  discovery_incomplete: true, output_error: true, components: [{name: 'planner', opened: false}]};
renderLiveMonitor();
assert.match(view(), /stale/i);
assert.match(view(), /event loss has been observed/i);
assert.match(view(), /brake/i);
assert.match(view(), /a measurement was unavailable/i);
assert.match(view(), /recent bounded sample/i);
assert.match(view(), /recording: test run/i);
assert.match(view(), /source reported: qnx-target/i);
assert.match(view(), /discovery is incomplete/i);
assert.match(view(), /output failed/i);
assert.match(view(), /planner/i);
assert.match(view(), /cannot establish that every intended component joined/i);
state.monitor.data = {state: 'recording', events: NaN, dropped: -1, deadlines: []};
renderLiveMonitor();
assert.doesNotMatch(view(), /NaN|undefined|null/);
assert.match(view(), /Unknown/i);
state.monitor.data = {state: 'finished', events: 10, dropped: 0, deadlines: []};
renderLiveMonitor();
assert.match(view(), /stopped/i);
assert.match(view(), /verify|verification|inspect/i);
assert.match(view(), /provisional/i);
state.mode = 'files';
renderLiveMonitor();
assert.equal(panel.hidden, true);
'''
    run = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr


def test_inflight_monitor_response_cannot_cross_mode_or_restart():
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is needed for browser logic tests')
    html = (Path(__file__).resolve().parents[2] / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    assert '/* LIVE_MONITOR_START */' in html and '/* LIVE_MONITOR_END */' in html
    code = html.split('/* LIVE_MONITOR_START */', 1)[1].split('/* LIVE_MONITOR_END */', 1)[0]
    harness = r'''
const assert = require('assert');
const state = {mode: 'live', live: {base: ''}, monitor: {data: null, error: null, lastOk: 0, generation: 1, inFlight: false}};
const panel = {hidden: true}; const status = {textContent: ''};
const body = {replaceChildren() {}};
const $ = (selector) => selector === '#live-monitor' ? panel : selector === '#live-monitor-status' ? status : body;
const h = () => ({}); const fmtInt = String;
const resolvers = [];
const fetchJson = (url, timeout) => {assert.equal(url, 'api/live'); assert.equal(timeout, 5000);
  return new Promise((resolve) => resolvers.push(resolve));};
''' + code + r'''
(async () => {
  const oldRequest = pollLiveMonitor();
  await pollLiveMonitor();
  assert.equal(resolvers.length, 1); // no overlapping request
  state.mode = 'files';
  state.monitor.generation++;
  state.monitor.inFlight = false; // stopLive() clears the previous generation
  state.mode = 'live';
  const newRequest = pollLiveMonitor();
  assert.equal(resolvers.length, 2);
  resolvers[0]({state: 'recording', events: 900});
  await oldRequest;
  assert.equal(state.monitor.data, null);
  assert.equal(state.monitor.inFlight, true); // old completion cannot clear the new request
  resolvers[1]({state: 'recording', events: 12, deadlines: []});
  await newRequest;
  assert.equal(state.monitor.data.events, 12);
  assert.equal(state.monitor.inFlight, false);
})().catch((error) => {console.error(error); process.exitCode = 1;});
'''
    run = subprocess.run([node, '-e', harness], capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr

"""Opt-in live recorder snapshots use bounded, coherent sidecar output."""
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import time

import pytest
from test_replay import host_tools  # noqa: F401

from dlab.recording import inspect, load_recording


def wait_for(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.03)
    pytest.fail('timed out waiting for recorder status')


def read_status(path):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None  # the exclusive reservation is empty until the first update


def test_live_sidecar_is_atomic_and_matches_recording_session(tmp_path, host_tools):
    output = tmp_path / 'run.dlr'
    status_file = tmp_path / 'run.dlr.live.json'
    ready = tmp_path / 'ready'
    session = secrets.token_hex(8)
    component = 'live-producer'
    env = dict(os.environ, DLAB_SESSION=session, DLAB_RECORD='1', DLAB_RING_SLOTS='2048')
    rec = subprocess.Popen([str(host_tools / 'dlab-recorder'), '--components', component,
                            '--out', str(output), '--ready', str(ready), '--poll-us', '1000',
                            '--label', 'quoted "label"', '--live'], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    producer = None
    try:
        wait_for(lambda: ready.exists() or (rec.poll() is not None and pytest.fail(rec.communicate())))
        producer = subprocess.Popen([str(host_tools / 'ring_producer'), component, '2000', '1', '2000'], env=env)
        first = wait_for(lambda: (s := read_status(status_file)) and s['events'] > 0 and s['state'] == 'recording' and s)
        assert producer.poll() is None
        assert first['kind'] == 'recording-live-status' and first['version'] == 1
        assert first['label'] == 'quoted "label"' and first['session'] == session
        assert first['source'] == 'linux-test-build' and first['provisional'] is True
        assert first['coverage'] == 'expected' and first['dropped'] == 0 and first['queued'] >= 0
        assert first['components'][0]['name'] == component and first['components'][0]['opened']
        assert first['started_at'] <= first['updated_at'] and first['sequence'] >= 1
        assert json.loads(output.read_text().splitlines()[0])['meta']['session'] == session
        # A separate relay sees events even before a low-volume recording ends.
        assert len(output.read_text().splitlines()) > 1
        previous = first['sequence']
        for _ in range(150):
            current = read_status(status_file)
            assert current is not None
            assert current['sequence'] >= previous
            previous = current['sequence']
            time.sleep(.01)
        assert previous > first['sequence'], 'sample across an actual atomic update'
        assert producer.wait(timeout=10) == 0
        rec.send_signal(signal.SIGTERM)
        _, err = rec.communicate(timeout=10)
        assert rec.returncode == 0, err
        final = read_status(status_file)
        assert final and final['session'] == session and final['state'] in ('recording', 'stopped')
        assert inspect(load_recording(output)).complete
    finally:
        if producer and producer.poll() is None:
            producer.kill(); producer.wait()
        if rec.poll() is None:
            rec.kill(); rec.wait()


def test_live_status_never_overwrites_an_existing_sidecar_or_recording(tmp_path, host_tools):
    output = tmp_path / 'old.dlr'
    output.write_text('recording that must survive')
    status_file = tmp_path / 'old.dlr.live.json'
    status_file.write_text('status that must survive')
    env = dict(os.environ, DLAB_SESSION=secrets.token_hex(8))
    run = subprocess.run([str(host_tools / 'dlab-recorder'), '--components', 'safe-producer',
                          '--out', str(output), '--live'], env=env, capture_output=True, text=True, timeout=5)
    assert run.returncode != 0
    assert output.read_text() == 'recording that must survive'
    assert status_file.read_text() == 'status that must survive'


def test_live_status_requires_a_session(tmp_path, host_tools):
    env = dict(os.environ)
    env.pop('DLAB_SESSION', None)
    output = tmp_path / 'no-session.dlr'
    run = subprocess.run([str(host_tools / 'dlab-recorder'), '--components', 'safe-producer',
                          '--out', str(output), '--live'], env=env, capture_output=True, text=True, timeout=5)
    assert run.returncode != 0
    assert not output.exists()


def test_live_status_rejects_labels_it_cannot_copy_without_truncation(tmp_path, host_tools):
    env = dict(os.environ, DLAB_SESSION=secrets.token_hex(8))
    output = tmp_path / 'long-label.dlr'
    run = subprocess.run([str(host_tools / 'dlab-recorder'), '--components', 'safe-producer',
                          '--out', str(output), '--label', 'x' * 128, '--live'], env=env,
                         capture_output=True, text=True, timeout=5)
    assert run.returncode != 0
    assert not output.exists()


def test_live_status_reports_observed_drops_without_hiding_final_loss(tmp_path, host_tools):
    output = tmp_path / 'loss.dlr'
    sidecar = tmp_path / 'loss.dlr.live.json'
    ready = tmp_path / 'ready'
    component = 'loss-producer'
    env = dict(os.environ, DLAB_SESSION=secrets.token_hex(8), DLAB_RECORD='1', DLAB_RING_SLOTS='16')
    rec = subprocess.Popen([str(host_tools / 'dlab-recorder'), '--components', component,
                            '--out', str(output), '--ready', str(ready), '--poll-us', '100000', '--live'],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for(lambda: ready.exists() or (rec.poll() is not None and pytest.fail(rec.communicate())))
        subprocess.run([str(host_tools / 'ring_producer'), component, '20000', '1'], env=env, check=True, timeout=10)
        observed = wait_for(lambda: (s := read_status(sidecar)) and s['dropped'] and s)
        assert observed['dropped'] > 0
        rec.send_signal(signal.SIGTERM)
        _, err = rec.communicate(timeout=10)
        assert rec.returncode == 3, err
        report = inspect(load_recording(output))
        assert not report.complete
        assert report.components[component].dropped >= observed['dropped']
    finally:
        if rec.poll() is None:
            rec.kill(); rec.wait()

import io
import json
from types import SimpleNamespace

import pytest

from dlab.live_follow import FollowError, follow_remote, follow_sftp, read_snapshot


def row(data):
    return json.dumps(data, separators=(',', ':')).encode() + b'\n'


def status(state='recording', sequence=1):
    return {'kind': 'recording-live-status', 'version': 1, 'session': 'abc123',
            'state': state, 'source': 'linux-test-build', 'label': 'test',
            'started_at': 100, 'updated_at': 200, 'sequence': sequence, 'provisional': True}


class Source:
    def __init__(self, states, fail_after=None):
        self.states, self.reads, self.fail_after = states, 0, fail_after
        self.recording = row({'meta': {'kind': 'recording', 'source': 'linux-test-build',
                                     'label': 'test', 'session': 'abc123'}}) + row({'summary': {}})

    def open(self, path, mode):
        if path.endswith('.live.json'):
            self.reads += 1
            if self.fail_after and self.reads > self.fail_after:
                raise RuntimeError('transport failure')
            return io.BytesIO(row(self.states[min(self.reads - 1, len(self.states) - 1)]))
        return io.BytesIO(self.recording)

    def stat(self, path):
        return SimpleNamespace(st_size=len(self.recording))


def test_waits_briefly_for_stopped_status_after_recording_summary(tmp_path, monkeypatch):
    monkeypatch.setattr('dlab.live_follow.time.sleep', lambda _: None)
    source = Source([status(), status(), status('stopped', 2)])
    follow_sftp(source, '/tmp/run.dlr', tmp_path)
    assert json.loads((tmp_path / 'live-status.json').read_text())['state'] == 'stopped'


def test_unexpected_transport_error_marks_relay_disconnected(tmp_path, monkeypatch):
    monkeypatch.setattr('dlab.live_follow.time.sleep', lambda _: None)
    source = Source([status()], fail_after=2)
    source.recording = source.recording.split(b'{"summary"')[0]
    with pytest.raises(RuntimeError, match='transport failure'):
        follow_sftp(source, '/tmp/run.dlr', tmp_path)
    assert json.loads((tmp_path / 'live-relay.json').read_text())['state'] == 'error'


def test_duplicate_recording_summaries_are_rejected():
    source = Source([status()])
    source.recording += row({'summary': {}})
    with pytest.raises(FollowError, match='multiple recording summaries'):
        read_snapshot(source, '/tmp/run.dlr')


def test_poll_interval_cannot_outlast_freshness_window(tmp_path):
    with pytest.raises(FollowError, match='interval must be between 0.5 and 5 seconds'):
        follow_remote(host='unused.invalid', user='nobody', remote_path='/tmp/run.dlr',
                      directory=tmp_path, interval=6)

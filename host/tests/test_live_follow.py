import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from dlab.live_follow import FollowError, MAX_SAMPLE_BYTES, SampleCursor, follow_remote, follow_sftp, read_snapshot
from dlab.recording import inspect, load_recording


def line(value):
    return json.dumps(value, separators=(',', ':')).encode() + b'\n'


def status(session='abc123', sequence=1):
    return {'kind': 'recording-live-status', 'version': 1, 'session': session,
            'state': 'recording', 'source': 'linux-test-build', 'label': 'test',
            'started_at': 100, 'updated_at': 200, 'sequence': sequence, 'provisional': True}


def header(session='abc123'):
    return line({'meta': {'kind': 'recording', 'version': 2, 'source': 'linux-test-build',
                          'label': 'test', 'session': session, 'cycles_per_sec': 1000000, 'components': []}})


def event(seq=0):
    return line({'c': 'sensor', 'seq': seq, 't': seq + 1, 'pid': 1, 'tid': 1,
                 'k': 'send', 'id': 1, 'st': 0, 'len': 2, 'full': 2, 'p': '0100'})


class FakeSFTP:
    def __init__(self, recording, statuses):
        self.recording = recording
        self.statuses = statuses
        self.status_index = 0

    def open(self, path, mode):
        if path.endswith('.live.json'):
            data = self.statuses[min(self.status_index, len(self.statuses) - 1)]
            self.status_index += 1
            return io.BytesIO(line(data))
        return io.BytesIO(self.recording)

    def stat(self, path):
        return SimpleNamespace(st_size=len(self.recording))


def test_snapshot_discards_final_summary_and_never_becomes_verified_recording(tmp_path):
    raw = header() + event() + line({'summary': {'sensor': {'events': 1, 'dropped': 0, 'unread': 0, 'opened': True}}})
    current, sample, truncated, finished = read_snapshot(FakeSFTP(raw, [status()]), '/tmp/run.dlr')
    assert finished and not truncated and current['session'] == 'abc123'
    assert b'"summary"' not in sample
    output = tmp_path / 'sample.dlr'
    output.write_bytes(sample)
    assert not inspect(load_recording(output)).complete


def test_snapshot_is_bounded_and_omits_partial_edges():
    raw = header() + event() * (MAX_SAMPLE_BYTES // len(event()) + 100) + b'{"partial":'
    _, sample, truncated, finished = read_snapshot(FakeSFTP(raw, [status()]), '/tmp/run.dlr')
    assert truncated and not finished
    assert len(sample) <= MAX_SAMPLE_BYTES + len(header())
    assert sample.startswith(header()) and sample.endswith(b'\n')
    assert b'"partial"' not in sample
    for row in sample.splitlines():
        json.loads(row)


def test_mismatched_replaced_or_rolled_back_session_is_rejected():
    with pytest.raises(FollowError, match='same session'):
        read_snapshot(FakeSFTP(header('other') + event(), [status()]), '/tmp/run.dlr')
    with pytest.raises(FollowError, match='restarted'):
        read_snapshot(FakeSFTP(header() + event(), [status(sequence=1)]), '/tmp/run.dlr', status(sequence=2))
    with pytest.raises(FollowError, match='changed session'):
        read_snapshot(FakeSFTP(header() + event(), [status(), status(session='new')]), '/tmp/run.dlr')


def test_incremental_follow_reads_only_new_bytes_and_keeps_sample_bounded():
    class CountingFile(io.BytesIO):
        def __init__(self, data, owner):
            super().__init__(data)
            self.owner = owner
        def read(self, *args):
            result = super().read(*args)
            self.owner.bytes_read += len(result)
            return result
        def readline(self, *args):
            result = super().readline(*args)
            self.owner.bytes_read += len(result)
            return result

    class CountingSFTP(FakeSFTP):
        bytes_read = 0
        def open(self, path, mode):
            data = line(status()) if path.endswith('.live.json') else self.recording
            return CountingFile(data, self)

    source = CountingSFTP(header() + event() * 15000, [status()])
    cursor = SampleCursor()
    previous, first, truncated, _ = read_snapshot(source, '/tmp/run.dlr', cursor=cursor)
    assert truncated and len(first) <= len(header()) + MAX_SAMPLE_BYTES
    source.recording += event(20)
    source.bytes_read = 0
    _, second, truncated, _ = read_snapshot(source, '/tmp/run.dlr', previous, cursor)
    assert source.bytes_read < 4096
    assert truncated and second.endswith(event(20))
    source.recording = header() + event()
    with pytest.raises(FollowError, match='replaced or truncated'):
        read_snapshot(source, '/tmp/run.dlr', previous, cursor)


def test_relay_preserves_existing_files_unless_explicitly_replaced(tmp_path):
    existing = tmp_path / 'live-recording.dlr'
    existing.write_bytes(b'important')
    raw = header() + event() + line({'summary': {}})
    with pytest.raises(FollowError, match='already exists'):
        follow_sftp(FakeSFTP(raw, [status()]), '/tmp/run.dlr', tmp_path)
    assert existing.read_bytes() == b'important'
    assert not (tmp_path / '.dlab-live-follow.lock').exists()
    follow_sftp(FakeSFTP(raw, [status()]), '/tmp/run.dlr', tmp_path, replace_cache=True)
    relay = json.loads((tmp_path / 'live-relay.json').read_text())
    assert relay['state'] == 'finished' and relay['session'] == 'abc123'
    assert not inspect(load_recording(existing)).complete


def test_relay_waits_for_initially_reserved_empty_status(tmp_path, monkeypatch):
    monkeypatch.setattr('dlab.live_follow.time.sleep', lambda _: None)
    class StartingSFTP(FakeSFTP):
        def open(self, path, mode):
            if path.endswith('.live.json') and self.status_index == 0:
                self.status_index += 1
                return io.BytesIO(b'')
            return super().open(path, mode)
    raw = header() + event() + line({'summary': {}})
    follow_sftp(StartingSFTP(raw, [status()]), '/tmp/run.dlr', tmp_path)
    assert json.loads((tmp_path / 'live-relay.json').read_text())['state'] == 'finished'


def test_relay_reports_restart_as_error_without_promoting_data(tmp_path, monkeypatch):
    monkeypatch.setattr('dlab.live_follow.time.sleep', lambda _: None)
    source = FakeSFTP(header() + event(), [status(sequence=2), status(sequence=2), status(sequence=1)])
    with pytest.raises(FollowError, match='restarted'):
        follow_sftp(source, '/tmp/run.dlr', tmp_path)
    relay = json.loads((tmp_path / 'live-relay.json').read_text())
    assert relay['state'] == 'error'
    assert not inspect(load_recording(tmp_path / 'live-recording.dlr')).complete


def test_symlink_cache_is_never_overwritten(tmp_path):
    target = tmp_path / 'important'
    target.write_bytes(b'keep')
    link = tmp_path / 'live-recording.dlr'
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip('symlinks are unavailable')
    with pytest.raises(FollowError, match='already exists'):
        follow_sftp(FakeSFTP(header() + event(), [status()]), '/tmp/run.dlr', tmp_path, replace_cache=True)
    assert target.read_bytes() == b'keep'


def test_invalid_options_are_rejected_before_any_network_connection(tmp_path):
    with pytest.raises(FollowError, match='absolute POSIX path'):
        follow_remote(host='unused.invalid', user='nobody', remote_path='relative.dlr', directory=tmp_path)
    with pytest.raises(FollowError, match='interval'):
        follow_remote(host='unused.invalid', user='nobody', remote_path='/tmp/run.dlr', directory=tmp_path, interval=0)


def test_cli_connects_explicit_follow_arguments(monkeypatch, tmp_path):
    from dlab.cli import main
    import dlab.live_follow
    calls = []
    monkeypatch.setattr(dlab.live_follow, 'follow_remote', lambda **kwargs: calls.append(kwargs))
    code = main(['live-follow', '--host', 'qnx-target', '--user', 'engineer',
                 '--recording', '/tmp/run.dlr', '--dir', str(tmp_path), '--interval', '3'])
    assert code == 0 and len(calls) == 1
    assert calls[0]['host'] == 'qnx-target' and calls[0]['remote_path'] == '/tmp/run.dlr'
    assert calls[0]['interval'] == 3 and not calls[0]['replace_cache']


def test_ssh_rejects_unknown_hosts_without_creating_cache(monkeypatch, tmp_path):
    import sys
    class SSHError(Exception):
        pass
    class RejectPolicy:
        pass
    class Client:
        policy = None
        closed = False
        def load_system_host_keys(self):
            pass
        def set_missing_host_key_policy(self, policy):
            self.policy = policy
        def connect(self, **kwargs):
            assert isinstance(self.policy, RejectPolicy)
            raise SSHError('unknown host key')
        def close(self):
            self.closed = True
    client = Client()
    monkeypatch.setitem(sys.modules, 'paramiko', SimpleNamespace(SSHClient=lambda: client,
                       RejectPolicy=RejectPolicy, SSHException=SSHError))
    with pytest.raises(FollowError, match='unknown host key'):
        follow_remote(host='untrusted', user='engineer', remote_path='/tmp/run.dlr', directory=tmp_path)
    assert client.closed and not list(tmp_path.iterdir())

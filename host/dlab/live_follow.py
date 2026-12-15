"""Explicit, read-only SFTP relay for provisional live-recording snapshots.

The cache is bounded and deliberately omits the recording's final summary.
It must never be used as a completed recording or as evidence for a verdict.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
import tempfile
import time
from typing import Any

MAX_STATUS_BYTES = 256 * 1024
MAX_META_BYTES = 64 * 1024
MAX_SAMPLE_BYTES = 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
SESSION = re.compile(r'[A-Za-z0-9_]{1,16}\Z')


class FollowError(ValueError):
    """The live source or local cache could not be safely followed."""


def _object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError('duplicate JSON key')
        out[key] = value
    return out


def _invalid_constant(value):
    raise ValueError(f'invalid JSON number {value}')


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=_object, parse_constant=_invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise FollowError(f'invalid JSON in live source: {exc}') from exc


def _status(sftp, path: str) -> dict:
    with sftp.open(path + '.live.json', 'rb') as stream:
        raw = stream.read(MAX_STATUS_BYTES + 1)
    if not raw:
        # The recorder reserves the sidecar before its first atomic update.
        raise FileNotFoundError('live status is not published yet')
    if len(raw) > MAX_STATUS_BYTES:
        raise FollowError('live status exceeds the size limit')
    data = _json(raw)
    if not isinstance(data, dict) or data.get('kind') != 'recording-live-status' or type(data.get('version')) is not int or data['version'] != 1:
        raise FollowError('unsupported live status')
    if not isinstance(data.get('session'), str) or not SESSION.fullmatch(data['session']):
        raise FollowError('invalid live session')
    if type(data.get('sequence')) is not int or data['sequence'] < 0:
        raise FollowError('invalid live status sequence')
    if type(data.get('started_at')) is not int or data['started_at'] < 0:
        raise FollowError('invalid live start time')
    if data.get('provisional') is not True:
        raise FollowError('live status must be provisional')
    return data


def _identity(status: dict) -> tuple:
    return tuple(status.get(key) for key in ('session', 'started_at', 'source', 'label'))


@dataclass
class SampleCursor:
    size: int = 0
    header: bytes = b''
    tail: bytes = b''
    truncated: bool = False


def read_snapshot(sftp, path: str, previous: dict | None = None,
                  cursor: SampleCursor | None = None) -> tuple[dict, bytes, bool, bool]:
    """Read target status and a bounded recent snapshot; never retain summary."""
    before = _status(sftp, path)
    if previous is not None and (_identity(before) != _identity(previous) or before['sequence'] < previous['sequence']):
        raise FollowError('live recording was replaced or its session restarted')
    size = sftp.stat(path).st_size
    if type(size) is not int or size < 0:
        raise FollowError('invalid target recording size')
    with sftp.open(path, 'rb') as stream:
        header = stream.readline(MAX_META_BYTES + 1)
        if not header.endswith(b'\n') or len(header) > MAX_META_BYTES:
            raise FollowError('recording metadata is incomplete or too large')
        document = _json(header)
        if not isinstance(document, dict) or set(document) != {'meta'} or not isinstance(document['meta'], dict):
            raise FollowError('recording has no valid metadata')
        meta = document['meta']
        if meta.get('kind') != 'recording' or any(meta.get(key) != before.get(key) for key in ('session', 'source', 'label')):
            raise FollowError('recording and live status do not identify the same session')
        header_end = stream.tell()
        if size < header_end:
            raise FollowError('recording changed while being read')
        if cursor is not None and cursor.header and (cursor.header != header or size < cursor.size):
            raise FollowError('live recording was replaced or truncated')
        truncated = bool(cursor and cursor.truncated)
        if cursor is not None and cursor.header and size - cursor.size <= MAX_SAMPLE_BYTES:
            offset = cursor.size
            buffered = cursor.tail
        else:
            offset = max(header_end, size - MAX_SAMPLE_BYTES)
            buffered = b''
            truncated = truncated or offset > header_end
        stream.seek(offset)
        if not buffered and offset > header_end:
            prefix = stream.readline(MAX_LINE_BYTES + 1)
            if len(prefix) > MAX_LINE_BYTES or (prefix and not prefix.endswith(b'\n')):
                raise FollowError('sample begins with an oversized or incomplete event line')
        remaining = max(0, size - stream.tell())
        addition = stream.read(remaining)
        if len(addition) != remaining:
            raise FollowError('recording changed while being read')
    raw = buffered + addition
    if len(raw) > MAX_SAMPLE_BYTES:
        cutoff = raw.find(b'\n', len(raw) - MAX_SAMPLE_BYTES)
        if cutoff < 0:
            raise FollowError('sample contains an oversized or incomplete event line')
        raw = raw[cutoff + 1:]
        truncated = True
    after = _status(sftp, path)
    if _identity(after) != _identity(before) or after['sequence'] < before['sequence']:
        raise FollowError('live recording changed session during transfer')
    if cursor is not None:
        cursor.size, cursor.header, cursor.tail, cursor.truncated = size, header, raw, truncated
    # A line being written is ignored until it is complete. The recorder's
    # summary is deliberately omitted, so this cache cannot be verified as a
    # complete recording even when the sampled run happens to be short.
    complete = raw[:raw.rfind(b'\n') + 1] if b'\n' in raw else b''
    rows = []
    finished = False
    for line in complete.splitlines(keepends=True):
        if line.lstrip().startswith(b'{"summary"'):
            if finished:
                raise FollowError('multiple recording summaries')
            summary = _json(line)
            if not isinstance(summary, dict) or set(summary) != {'summary'}:
                raise FollowError('invalid recording summary')
            finished = True
            continue
        if finished:
            raise FollowError('events appear after the recording summary')
        rows.append(line)
    return after, header + b''.join(rows), truncated, finished


def _atomic(path: Path, data: bytes) -> None:
    fd, temporary = tempfile.mkstemp(prefix='.dlab-live-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _relay_status(directory: Path, state: str, session: str | None, detail: str, truncated: bool = False) -> None:
    payload = {'kind': 'recording-live-relay', 'version': 1, 'state': state,
               'session': session, 'updated_at': time.time_ns() // 1_000_000,
               'tail_truncated': truncated, 'detail': detail}
    _atomic(directory / 'live-relay.json', json.dumps(payload, separators=(',', ':')).encode('utf-8') + b'\n')


def _validate(remote_path: str, interval: float, wait_seconds: float) -> None:
    if (not isinstance(remote_path, str) or not PurePosixPath(remote_path).is_absolute()
            or any(c in remote_path for c in '\x00\r\n') or len(remote_path) > 4096):
        raise FollowError('target recording must be an absolute POSIX path')
    # The dashboard treats a status as stale after ten seconds. Keep the
    # relay cadence short enough for normal dashboard polling to observe it.
    if not math.isfinite(interval) or not 0.5 <= interval <= 5:
        raise FollowError('interval must be between 0.5 and 5 seconds')
    if not math.isfinite(wait_seconds) or not 0 <= wait_seconds <= 600:
        raise FollowError('wait time must be between 0 and 600 seconds')


def follow_sftp(sftp, remote_path: str, directory: Path, *, interval: float = 2.0,
                replace_cache: bool = False, wait_seconds: float = 30.0) -> None:
    """Follow one explicitly selected target recording into a private bounded cache."""
    _validate(remote_path, interval, wait_seconds)
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not directory.is_dir():
        raise FollowError('live cache directory is not a directory')
    lock_path = directory / '.dlab-live-follow.lock'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    try:
        lock_fd = os.open(lock_path, flags, 0o600)
    except FileExistsError as exc:
        raise FollowError('a live relay lock already exists; stop the other relay before clearing it') from exc
    previous = None
    cursor = SampleCursor()
    try:
        os.write(lock_fd, f'{os.getpid()}\n'.encode())
        for name in ('live-status.json', 'live-recording.dlr', 'live-relay.json'):
            path = directory / name
            if path.is_symlink() or (path.exists() and (not replace_cache or not path.is_file())):
                raise FollowError(f'{path} already exists; use a new directory or explicitly replace the cache')
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                status, sample, truncated, finished = read_snapshot(sftp, remote_path, previous, cursor)
            except (FileNotFoundError, OSError) as exc:
                if previous is None and time.monotonic() < deadline:
                    time.sleep(interval)
                    continue
                raise FollowError(f'cannot read live target: {exc}') from exc
            if finished and status.get('state') != 'stopped':
                # The final sidecar is published asynchronously after the
                # recording summary. Give it a short opportunity to arrive.
                for _ in range(4):
                    time.sleep(0.25)
                    try:
                        final_status = _status(sftp, remote_path)
                    except (FileNotFoundError, OSError):
                        break
                    if (_identity(final_status) != _identity(status)
                            or final_status['sequence'] < status['sequence']):
                        raise FollowError('live recording changed session during transfer')
                    status = final_status
                    if status.get('state') == 'stopped':
                        break
            _atomic(directory / 'live-recording.dlr', sample)
            _atomic(directory / 'live-status.json', json.dumps(status, separators=(',', ':'), allow_nan=False).encode() + b'\n')
            _relay_status(directory, 'finished' if finished else 'connected', status['session'],
                          'Recording ended; transfer and inspect the original recording.' if finished else 'Receiving a bounded recent sample.', truncated)
            previous = status
            if finished:
                return
            time.sleep(interval)
    except Exception as exc:
        if previous is not None:
            _relay_status(directory, 'error', previous['session'], f'Live relay stopped: {exc}')
        raise
    except KeyboardInterrupt:
        if previous is not None:
            _relay_status(directory, 'error', previous['session'], 'Live relay stopped by the operator.')
        raise
    finally:
        os.close(lock_fd)
        try:
            os.unlink(lock_path)
        except FileNotFoundError:
            pass


def follow_remote(*, host: str, user: str, remote_path: str, directory: Path, port: int = 22,
                  identity: str | None = None, known_hosts: str | None = None,
                  interval: float = 2.0, replace_cache: bool = False, wait_seconds: float = 30.0) -> None:
    """Connect only on explicit invocation and reject unknown SSH host keys."""
    if not host or not user or not 1 <= port <= 65535:
        raise FollowError('provide a host, user and valid SSH port')
    _validate(remote_path, interval, wait_seconds)
    try:
        import paramiko
    except ImportError as exc:
        raise FollowError('install the optional SSH dependency with pip install "dlab[remote]"') from exc
    client = paramiko.SSHClient()
    client.load_system_host_keys()
    if known_hosts:
        client.load_host_keys(os.path.expanduser(known_hosts))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        client.connect(hostname=host, port=port, username=user,
                       key_filename=os.path.expanduser(identity) if identity else None,
                       look_for_keys=identity is None, allow_agent=identity is None,
                       timeout=10, banner_timeout=10, auth_timeout=10)
        with client.open_sftp() as sftp:
            channel = sftp.get_channel()
            channel.settimeout(15)
            follow_sftp(sftp, remote_path, directory, interval=interval,
                        replace_cache=replace_cache, wait_seconds=wait_seconds)
    except (paramiko.SSHException, OSError, EOFError) as exc:
        raise FollowError(f'SSH/SFTP connection failed: {exc}') from exc
    finally:
        client.close()

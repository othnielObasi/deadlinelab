#!/usr/bin/env python3
"""Check retained QNX recorder session and bounded-reply evidence."""
import hashlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'host'))
from dlab.recording import inspect, load_recording


def main():
    folder = ROOT / 'evidence' / 'recording-overhead-qemu'
    for name in ('native-a.dlr', 'native-b.dlr'):
        rec = load_recording(folder / name)
        if rec.meta.get('source') != 'qnx-target' or not inspect(rec).complete:
            raise ValueError(f'{name}: incomplete or non-QNX recording')
        replies = [e for e in rec.events if e.kind == 'reply' and e.full_length == 100]
        done = [e for e in rec.events if e.kind == 'send_done' and e.full_length == 100]
        if len(replies) != 2 or sorted(e.payload for e in replies) != [b'A' * 100, b'B' * 100]:
            raise ValueError(f'{name}: server replies do not match the native probe')
        if len(done) != 2 or any(e.length != 48 for e in done):
            raise ValueError(f'{name}: unexpected sender-side reply capture')
    for name in ('empty-discovery.dlr', 'missing-component.dlr'):
        rec = load_recording(folder / name)
        if rec.meta.get('source') != 'qnx-target' or inspect(rec).complete:
            raise ValueError(f'{name}: expected an incomplete QNX recording')
    if 'session already in use' not in (folder / 'duplicate.log').read_text(encoding='utf-8'):
        raise ValueError('missing duplicate session rejection')
    if 'already in use' not in (folder / 'output-collision.log').read_text(encoding='utf-8'):
        raise ValueError('missing duplicate output rejection')
    if 'Concurrent session and output collision checks passed' not in (folder / 'native-session-check.log').read_text(encoding='utf-8'):
        raise ValueError('missing successful native check log')
    wrapper = load_recording(folder / 'wrapper-pass.dlr')
    wrapper_report = inspect(wrapper)
    if (wrapper.meta.get('source') != 'qnx-target' or not wrapper_report.complete
            or 'qnx_wrapper_probe' not in wrapper_report.components):
        raise ValueError('QNX expected-component wrapper success recording is invalid')
    missing = load_recording(folder / 'wrapper-missing.dlr')
    if missing.meta.get('source') != 'qnx-target' or inspect(missing).complete:
        raise ValueError('QNX wrapper missing-component recording was accepted')
    if 'dlab-recorder exit 3' not in (folder / 'wrapper-missing.log').read_text(encoding='utf-8'):
        raise ValueError('missing native wrapper exit-3 evidence')
    expected_hash = (folder / 'wrapper-script.sha256').read_text(encoding='utf-8').split()[0]
    if hashlib.sha256((folder / 'wrapper-source.sh').read_bytes()).hexdigest() != expected_hash:
        raise ValueError('native wrapper source digest does not match')
    for name, complete in (('random-wrapper-pass.dlr', True), ('random-wrapper-missing.dlr', False),
                           ('random-estop.dlr', True)):
        rec = load_recording(folder / name)
        if rec.meta.get('source') != 'qnx-target' or inspect(rec).complete != complete:
            raise ValueError(f'{name}: unexpected QNX recording integrity')
    from dlab.results import load_results
    result = load_results(folder / 'random-estop.jsonl')
    if result.source != 'qnx-target' or len(result.trials) != 100:
        raise ValueError('random-session e-stop run has invalid result provenance or trial count')
    for name in ('random-wrapper-entropy-failure.log', 'random-estop-entropy-failure.log'):
        if 'cannot generate a recording session' not in (folder / name).read_text(encoding='utf-8'):
            raise ValueError(f'{name}: missing entropy-failure evidence')
    lines = (folder / 'random-sources.sha256').read_text(encoding='utf-8').splitlines()
    entries = [line.split('  ', 1) for line in lines]
    if len(entries) != 2 or any(len(entry) != 2 for entry in entries) or {entry[1] for entry in entries} != {'random-wrapper-source.sh', 'random-estop-source.sh'}:
        raise ValueError('random-session source manifest is incomplete')
    for digest, name in entries:
        if name not in ('random-wrapper-source.sh', 'random-estop-source.sh') or hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError('random-session source snapshot does not match its digest')
    print('Verified QNX session, wrapper, entropy-failure, collision and reply evidence')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        raise SystemExit(1)

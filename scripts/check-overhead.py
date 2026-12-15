#!/usr/bin/env python3
"""Recompute the committed paired-overhead report and verify its source snapshot."""
import hashlib
import json
import math
from pathlib import Path
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'host'))
from dlab.overhead import evaluate


def same(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    if isinstance(left, float) and isinstance(right, float):
        return math.isclose(left, right, rel_tol=1e-12, abs_tol=1e-9)
    return left == right


def main():
    folder = ROOT / 'evidence' / 'recording-overhead-qemu'
    manifest = folder / 'manifest.json'
    actual = evaluate(manifest)
    stored = json.loads((folder / 'overhead.json').read_text(encoding='utf-8'))
    if actual['source'] != 'qnx-target' or not same(actual, stored):
        raise ValueError('overhead report does not match the supplied QNX evidence')
    sources = (folder / 'sources.sha256').read_bytes()
    digest = hashlib.sha256(sources).hexdigest()
    if not actual['revision'].endswith(digest):
        raise ValueError('source manifest digest does not match report')
    expected = {}
    for line in sources.decode('utf-8').splitlines():
        checksum, name = line.split('  ', 1)
        if len(checksum) != 64 or name in expected or not (name.startswith('target/') or name == 'scripts/run-estop.sh'):
            raise ValueError('invalid source manifest entry')
        expected[name] = checksum
    with tarfile.open(folder / 'source.tar.gz', 'r:gz') as archive:
        members = archive.getmembers()
        if len(members) != len(expected) or {m.name for m in members} != set(expected):
            raise ValueError('source archive does not match its manifest')
        for item in members:
            if not item.isfile() or item.size > 10 * 1024 * 1024:
                raise ValueError('invalid source archive member')
            stream = archive.extractfile(item)
            if stream is None or hashlib.sha256(stream.read()).hexdigest() != expected[item.name]:
                raise ValueError(f'source archive mismatch: {item.name}')
    print(f"Verified {len(actual['pairs'])} QNX QEMU recording-overhead pairs and source snapshot")


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, tarfile.TarError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        raise SystemExit(1)

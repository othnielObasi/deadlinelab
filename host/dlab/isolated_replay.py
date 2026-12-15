"""Run an offline plan against a private echo channel owned by the executor."""
import re
import subprocess
from pathlib import Path

from .fidelity import InvalidPayloadError, compare_observations

MAX_OPERATIONS = 64
MAX_PAYLOAD = 1024
MAX_OFFSET_NS = 5_000_000_000
TIMEOUT_SECONDS = 15


def _run_executor(executor, mode, lines):
    try:
        result = subprocess.run([str(Path(executor).resolve(strict=True)), mode],
                                input=('\n'.join(lines) + '\n').encode('ascii'),
                                stdout=subprocess.PIPE, timeout=TIMEOUT_SECONDS, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('isolated replay executor timed out') from exc
    if result.returncode:
        raise ValueError(f'isolated replay executor failed (exit {result.returncode})')
    return result.stdout


def run_isolated_replay(plan, *, destination, executor, tolerance_ns):
    """Validate an explicitly mapped plan, run the echo transport, and compare it."""
    operations = plan.get('operations') if isinstance(plan, dict) else None
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPERATIONS:
        raise ValueError(f'isolated replay requires 1 to {MAX_OPERATIONS} operations')
    try:
        compare_observations(plan, [], tolerance_ns=tolerance_ns)
    except InvalidPayloadError as exc:
        # Preserve the echo command's documented diagnostic while rejecting
        # malformed payloads before any native executor is launched.
        raise ValueError('invalid echo payload') from exc
    first = operations[0]
    sender_fields = ('component', 'pid', 'tid', 'policy', 'priority', 'generation')
    sender = tuple(first.get(field) for field in sender_fields)
    if any(type(value) is not int or not 0 <= value <= 2**31 - 1 for value in sender[3:]):
        raise ValueError('invalid configured scheduling or connection generation')
    policy, priority, _ = sender[3:]
    lines = [f'DLAB-ECHO-1 {len(operations)} {policy} {priority}']
    previous_end = 0
    for op in operations:
        if not destination or op['destination'] != destination:
            raise ValueError('operation destination does not match the authorized echo mapping')
        if (tuple(op.get(field) for field in sender_fields) != sender
                or any(type(op.get(field)) is not int for field in sender_fields[3:])):
            raise ValueError('isolated replay requires one sender and connection generation')
        if op['expected_status'] != 0:
            raise ValueError('echo stand-in only supports successful recorded sends')
        offset, duration = op['offset_ns'], op['duration_ns']
        if offset < previous_end or offset + duration > MAX_OFFSET_NS:
            raise ValueError('isolated replay requires ordered non-overlapping operations within five seconds')
        previous_end = offset + duration
        payload = op['payload_hex']
        if len(payload) > 2 * MAX_PAYLOAD or not re.fullmatch(r'(?:[0-9a-f]{2})*', payload):
            raise ValueError('invalid echo payload')
        lines.append(f'{offset} {payload or "-"}')

    rows = _run_executor(executor, '--private-echo', lines).splitlines()
    if not rows or rows[0] != b'DLAB-ECHO-1' or len(rows) != len(operations) + 1:
        raise ValueError('incomplete echo executor output')
    observations = []
    for index, (op, row) in enumerate(zip(operations, rows[1:])):
        match = re.fullmatch(rb'(\d{1,2}) (\d{1,20}) (\d{1,20}) (-?\d{1,10}) (-|(?:[0-9a-f]{2}){1,1024})', row)
        if not match or int(match[1]) != index:
            raise ValueError(f'invalid echo executor observation {index + 1}')
        observation = {field: op[field] for field in (*sender_fields[:3], 'sequence', 'destination')}
        observation.update(offset_ns=int(match[2]), duration_ns=int(match[3]), status=int(match[4]),
                           payload_hex='' if match[5] == b'-' else match[5].decode('ascii'))
        observations.append(observation)
    return compare_observations(plan, observations, tolerance_ns=tolerance_ns), observations

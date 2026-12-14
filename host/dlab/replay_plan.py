"""Offline named-service workload plan. Never authorizes or executes IPC."""
from dataclasses import dataclass, asdict
from fractions import Fraction
from .eligibility import assess
from .recording import Recording

@dataclass(frozen=True)
class Operation:
    component: str
    pid: int
    tid: int
    sequence: int
    destination: str
    generation: int
    offset_ns: int
    payload_hex: str
    priority: int
    policy: int
    expected_status: int
    duration_ns: int


def build_plan(rec: Recording, allowed_names: set[str], allowed_policies: set[int]) -> dict:
    """Plan observed synchronous sends only; reject unknown policies and timing.

    Offsets are relative to the first selected send. Thread identity is retained;
    no claim of scheduler fidelity or safe target isolation is made.
    """
    result = assess(rec, allowed_names)
    if not result.eligible:
        raise ValueError('; '.join(result.problems))
    if 'cycles_per_sec' not in rec.meta:
        raise ValueError('explicit clock frequency required')
    frequency = Fraction(str(rec.meta['cycles_per_sec']))
    if frequency <= 0:
        raise ValueError('invalid clock frequency')
    sends = [e for e in rec.events if e.kind == 'send']
    start = min(e.t for e in sends)
    def ns(cycles):
        return int(Fraction(cycles * 1_000_000_000, 1) / frequency)
    pending = {}
    operations = []
    for e in sorted(rec.events, key=lambda e: (e.component, e.pid, e.seq)):
        key = (e.component, e.pid, e.tid, e.id)
        if e.kind == 'send':
            if e.sender_policy is None or e.sender_policy not in allowed_policies:
                raise ValueError('unknown or non-allowlisted scheduling policy')
            pending[key] = e
        elif e.kind == 'send_done':
            send = pending.pop(key)
            if e.t < send.t:
                raise ValueError('completion precedes send')
            operations.append(Operation(send.component, send.pid, send.tid, send.seq,
                send.destination[1], send.connection_generation, ns(send.t-start),
                send.payload.hex(), send.sender_priority, send.sender_policy, e.status, ns(e.t-send.t)))
    operations.sort(key=lambda op: (op.offset_ns, op.component, op.pid, op.tid, op.sequence))
    return {'version': 1, 'kind': 'offline-named-service-plan', 'executable': False,
            'operations': [asdict(op) for op in operations]}

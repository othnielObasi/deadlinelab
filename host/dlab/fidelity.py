"""Offline replay observation comparison; not a native evidence gate."""
from dataclasses import dataclass
from collections.abc import Mapping, Sequence
import re

class InvalidPayloadError(ValueError):
    """A plan contains an invalid encoded payload."""


@dataclass(frozen=True)
class Fidelity:
    expected: int
    matched: int
    problems: tuple[str, ...]

    @property
    def ratio(self) -> float:
        return self.matched / self.expected if self.expected else 0.0


def compare_observations(plan: Mapping, observations: Sequence[Mapping], *, tolerance_ns: int) -> Fidelity:
    if type(tolerance_ns) is not int or tolerance_ns < 0:
        raise ValueError('nonnegative integer tolerance required')
    if (not isinstance(plan, Mapping) or plan.get('kind') != 'offline-named-service-plan'
            or type(plan.get('version')) is not int or plan['version'] != 1 or plan.get('executable') is not False):
        raise ValueError('unsupported offline plan')
    operations = plan.get('operations')
    if not isinstance(operations, list) or not operations:
        raise ValueError('offline plan must contain a nonempty operations array')

    def key(row):
        if not isinstance(row, Mapping):
            return None
        component = row.get('component')
        identity = tuple(row.get(field) for field in ('pid', 'tid', 'sequence'))
        if not isinstance(component, str) or not component or any(type(value) is not int for value in identity):
            return None
        return (component, *identity)

    def valid_hex(value):
        # Match the native executor's canonical byte encoding and payload limit.
        return (isinstance(value, str) and len(value) <= 2048
                and re.fullmatch(r'(?:[0-9a-f]{2})*', value) is not None)

    expected = {}
    for op in operations:
        k = key(op)
        if k is None:
            raise ValueError('invalid planned operation identity')
        if k in expected:
            raise ValueError('duplicate planned operation')
        if (any(type(op.get(field)) is not int or op[field] < 0 for field in ('offset_ns', 'duration_ns'))
                or type(op.get('expected_status')) is not int
                or not isinstance(op.get('destination'), str) or not op['destination']):
            raise ValueError(f'{k}: invalid planned operation')
        if not valid_hex(op.get('payload_hex')):
            raise InvalidPayloadError(f'{k}: invalid planned payload')
        if 'expected_response_hex' in op and not valid_hex(op['expected_response_hex']):
            raise ValueError(f'{k}: invalid response expectation')
        if 'expected_state' in op and (type(op['expected_state']) is not int or op['expected_state'] < 0):
            raise ValueError(f'{k}: invalid state expectation')
        expected[k] = op
    seen = set()
    matched = set()
    problems = []
    for index, row in enumerate(observations, start=1):
        k = key(row)
        if k is None:
            problems.append(f'observation {index}: invalid observation identity')
            continue
        if k in seen:
            matched.discard(k)
            problems.append(f'{k}: duplicate observation')
            continue
        seen.add(k)
        if k not in expected:
            problems.append(f'{k}: unexpected observation')
            continue
        op = expected[k]
        if any(type(row.get(f)) is not int or row[f] < 0 for f in ('offset_ns', 'duration_ns')) or type(row.get('status')) is not int:
            problems.append(f'{k}: invalid observation')
        elif (row['status'] != op['expected_status'] or row.get('payload_hex') != op['payload_hex'] or row.get('destination') != op['destination'] or abs(row['offset_ns']-op['offset_ns']) > tolerance_ns or abs(row['duration_ns']-op['duration_ns']) > tolerance_ns):
            problems.append(f'{k}: mismatch')
        else:
            previous_count = len(problems)
            if 'expected_response_hex' in op and row.get('response_hex') != op['expected_response_hex']:
                problems.append(f'{k}: response mismatch')
            if 'expected_state' in op and (type(row.get('state')) is not int or row['state'] != op['expected_state']):
                problems.append(f'{k}: state mismatch')
            if len(problems) == previous_count:
                matched.add(k)
    for k in expected.keys() - seen:
        problems.append(f'{k}: missing observation')
    return Fidelity(len(expected), len(matched), tuple(sorted(problems)))

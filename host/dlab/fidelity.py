"""Offline replay observation comparison; not a native evidence gate."""
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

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

    expected = {}
    for op in operations:
        k = key(op)
        if k is None:
            raise ValueError('invalid planned operation identity')
        if k in expected:
            raise ValueError('duplicate planned operation')
        if (any(type(op.get(field)) is not int or op[field] < 0 for field in ('offset_ns', 'duration_ns'))
                or type(op.get('expected_status')) is not int
                or any(not isinstance(op.get(field), str) for field in ('payload_hex', 'destination'))):
            raise ValueError(f'{k}: invalid planned operation')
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
            matched.add(k)
    for k in expected.keys() - seen:
        problems.append(f'{k}: missing observation')
    return Fidelity(len(expected), len(matched), tuple(sorted(problems)))

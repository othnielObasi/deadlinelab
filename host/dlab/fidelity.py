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
    if plan.get('kind') != 'offline-named-service-plan' or plan.get('version') != 1 or plan.get('executable') is not False:
        raise ValueError('unsupported offline plan')
    def key(row):
        return tuple(row[k] for k in ('component', 'pid', 'tid', 'sequence'))
    expected = {}
    for op in plan['operations']:
        k = key(op)
        if k in expected:
            raise ValueError('duplicate planned operation')
        expected[k] = op
    seen = set()
    matched = set()
    problems = []
    for row in observations:
        k = key(row)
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

"""Offline dependency-preserving experiment reduction. No IPC execution."""
from dataclasses import dataclass
from collections.abc import Callable, Mapping, Iterable

@dataclass(frozen=True)
class Reduction:
    retained: tuple[str, ...]
    experiments: int
    one_minimal: bool
    inconclusive_reason: str | None = None


def reduce_events(
    dependencies: Mapping[str, Iterable[str]],
    reproduces: Callable[[tuple[str, ...]], bool],
    *,
    budget: int = 1000,
    repeats: int = 1,
) -> Reduction:
    """Reduce a DAG using an explicit experiment oracle; never infer reproduction.

    Each oracle invocation counts toward the budget. When repeats is greater
    than one, every trial in a group must agree before its result is used.
    One-minimality is relative to the supplied oracle and dependency graph.
    """
    if type(budget) is not int or budget < 1:
        raise ValueError('positive experiment budget required')
    if type(repeats) is not int or not 1 <= repeats <= budget:
        raise ValueError('repeats must be a positive integer within the experiment budget')
    graph = {k: frozenset(v) for k, v in dependencies.items()}
    if any(not isinstance(k, str) or not k for k in graph):
        raise ValueError('invalid event identifier')
    if any(not v <= graph.keys() for v in graph.values()):
        raise ValueError('unknown dependency')
    remaining = dict(graph)
    order = []
    while remaining:
        ready = sorted(k for k, v in remaining.items() if v <= set(order))
        if not ready:
            raise ValueError('dependency cycle')
        order.extend(ready)
        for k in ready:
            del remaining[k]
    count = 0
    def trial(items):
        nonlocal count
        selection = tuple(k for k in order if k in items)
        outcomes = set()
        for _ in range(repeats):
            count += 1
            result = reproduces(selection)
            if type(result) is not bool:
                raise TypeError('oracle must return bool')
            outcomes.add(result)
            if len(outcomes) > 1:
                return None
        return outcomes.pop()

    def inconclusive(reason):
        return Reduction(tuple(x for x in order if x in active), count, False, reason)

    active = set(graph)
    baseline = trial(active)
    if baseline is None:
        raise ValueError('baseline reproduction was inconsistent')
    if not baseline:
        raise ValueError('baseline does not reproduce')
    while True:
        changed = False
        for k in order:
            if k not in active:
                continue
            if count + repeats > budget:
                return inconclusive('experiment budget exhausted')
            candidate = active - {k}
            for x in order:
                if x in candidate and not graph[x] <= candidate:
                    candidate.remove(x)
            reproduced = trial(candidate)
            if reproduced is None:
                return inconclusive('inconsistent reproduction outcomes')
            if reproduced:
                active = candidate
                changed = True
                break
        if not changed:
            return Reduction(tuple(x for x in order if x in active), count, True)

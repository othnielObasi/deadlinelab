"""Offline dependency-preserving experiment reduction. No IPC execution."""
from dataclasses import dataclass
from collections.abc import Callable, Mapping, Iterable

@dataclass(frozen=True)
class Reduction:
    retained: tuple[str, ...]
    experiments: int
    one_minimal: bool


def reduce_events(dependencies: Mapping[str, Iterable[str]], reproduces: Callable[[tuple[str, ...]], bool], *, budget: int = 1000) -> Reduction:
    """Reduce a DAG using an explicit experiment oracle; never infer reproduction.

    The oracle must return a boolean from a repeatable experiment. A positive
    result establishes only the oracle's predicate, not native QNX evidence.
    """
    if type(budget) is not int or budget < 1:
        raise ValueError('positive experiment budget required')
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
        count += 1
        result = reproduces(tuple(k for k in order if k in items))
        if type(result) is not bool:
            raise TypeError('oracle must return bool')
        return result
    active = set(graph)
    if not trial(active):
        raise ValueError('baseline does not reproduce')
    while True:
        changed = False
        for k in order:
            if k not in active:
                continue
            if count >= budget:
                return Reduction(tuple(x for x in order if x in active), count, False)
            candidate = active - {k}
            for x in order:
                if x in candidate and not graph[x] <= candidate:
                    candidate.remove(x)
            if trial(candidate):
                active = candidate
                changed = True
                break
        if not changed:
            return Reduction(tuple(x for x in order if x in active), count, True)

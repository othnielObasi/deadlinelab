"""Link deadline misses to recorded interference.

For each missed trial, find fault actions whose active window overlaps
the trial's window [t_signal, t_arrive]. Both timestamps come from
ClockCycles() on the same target, so they share a clock domain.

This is co-occurrence evidence, not proof of cause. Proof comes later,
from replay and minimization.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .results import FaultLog, RunResult


@dataclass
class MissAttribution:
    trial: int
    response_us: float
    overlapping_actions: int


@dataclass
class CorrelationReport:
    misses: int
    misses_with_overlap: int
    on_time_trials: int
    on_time_with_overlap: int
    fault_actions: int
    attributions: list[MissAttribution]

    @property
    def miss_overlap_share(self) -> float:
        return self.misses_with_overlap / self.misses if self.misses else 0.0

    @property
    def on_time_overlap_share(self) -> float:
        return self.on_time_with_overlap / self.on_time_trials if self.on_time_trials else 0.0

    def to_dict(self) -> dict:
        out = asdict(self)
        out["miss_overlap_share"] = self.miss_overlap_share
        out["on_time_overlap_share"] = self.on_time_overlap_share
        return out


def _overlaps(start: int, end: int, a_start: int, a_end: int) -> bool:
    return a_start < end and a_end > start


def correlate(run: RunResult, faults: FaultLog) -> CorrelationReport:
    actions = sorted(faults.actions, key=lambda a: a.t_start)
    attributions: list[MissAttribution] = []
    misses = misses_overlap = on_time = on_time_overlap = 0

    for trial in run.trials:
        count = sum(
            1 for a in actions if _overlaps(trial.t_signal, trial.t_arrive, a.t_start, a.t_end)
        )
        if trial.miss:
            misses += 1
            misses_overlap += count > 0
            attributions.append(MissAttribution(trial.trial, trial.response_us, count))
        else:
            on_time += 1
            on_time_overlap += count > 0

    return CorrelationReport(
        misses=misses,
        misses_with_overlap=misses_overlap,
        on_time_trials=on_time,
        on_time_with_overlap=on_time_overlap,
        fault_actions=len(actions),
        attributions=attributions,
    )

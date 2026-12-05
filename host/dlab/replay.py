"""Replay plans and replay fidelity.

A replay plan re-creates one recorded late stop on the target: the stop
signal at offset 0 and every interference burst that overlapped the
stop, as microsecond offsets from the signal. dlab-replay repeats that
pattern many times. Fidelity is the share of repetitions that miss the
deadline again: if a recorded failure does not come back on replay, it
cannot be used to test a fix.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .results import FaultLog, RunResult, Trial
from .stats import wilson_interval
from .verdicts import LabelledResult, Verdict

PLAN_VERSION = 1
FIDELITY_TARGET = 0.95
MIN_REPS_FOR_REPRODUCED = 100   # 19 of 20 is 95%, but its 95% interval reaches down to 76%
MIN_GAP_US = 1000          # must match MIN_GAP_US in target/libdlab_ipc/dlab_plan.c
MAX_BURSTS = 64            # must match DLAB_PLAN_MAX_BURSTS
MAX_OFFSET_US = 10_000_000     # must match MAX_OFFSET_US
MAX_SPACING_US = 60_000_000    # must match MAX_SPACING_US
DEFAULT_PRIORITY = 30


class PlanError(ValueError):
    """The plan cannot be built or is invalid."""


@dataclass
class Burst:
    start_us: int
    end_us: int
    priority: int


@dataclass
class Plan:
    source: str
    trial: int
    deadline_us: int
    repeat: int
    spacing_us: int
    lead_us: int = 2000
    bursts: list[Burst] = field(default_factory=list)
    original_response_us: float | None = None

    def to_text(self) -> str:
        lines = [
            "# DeadlineLab replay plan. Made by `dlab replay-plan`; run with scripts/replay-estop.sh.",
        ]
        if self.original_response_us is not None:
            lines.append(f"# Recorded response: {self.original_response_us:.1f} us against a {self.deadline_us} us deadline.")
        lines += [
            f"dlab-replay-plan {PLAN_VERSION}",
            f"source {self.source}",
            f"trial {self.trial}",
            f"deadline_us {self.deadline_us}",
            f"repeat {self.repeat}",
            f"spacing_us {self.spacing_us}",
            f"lead_us {self.lead_us}",
        ]
        if self.original_response_us is not None:
            lines.append(f"recorded_response_us {self.original_response_us:.1f}")
        lines += [f"burst {b.start_us} {b.end_us} {b.priority}" for b in self.bursts]
        return "\n".join(lines) + "\n"


def minimum_spacing_us(deadline_us: int, bursts: list[Burst]) -> int:
    earliest = min([0] + [b.start_us for b in bursts])
    latest = max([2 * deadline_us] + [b.end_us for b in bursts])
    return latest - earliest + MIN_GAP_US


def pick_trial(run: RunResult, trial: str | int) -> Trial:
    if not run.trials:
        raise PlanError(f"{run.path} has no trials")
    if trial == "worst":
        return max(run.trials, key=lambda t: t.response_us)
    try:
        number = int(trial)
    except (TypeError, ValueError) as exc:
        raise PlanError(f"trial must be a number or 'worst', not {trial!r}") from exc
    for t in run.trials:
        if t.trial == number:
            return t
    raise PlanError(f"trial {number} is not in {run.path}")


def build_plan(run: RunResult, faults: FaultLog | None, trial: str | int = "worst",
               repeat: int = 100, spacing_us: int | None = None, lead_us: int = 2000,
               context_us: int = 0) -> Plan:
    """Plan to replay one stop with the interference that overlapped it.

    A burst is included if it was running at any point between `context_us`
    before the stop signal and the moment the stop command arrived.
    """
    if repeat < 1 or repeat > 100000:
        raise PlanError("repeat must be between 1 and 100000")
    chosen = pick_trial(run, trial)
    cps = float(run.meta.get("cycles_per_sec") or 0)
    if cps <= 0:
        raise PlanError(f"{run.path} meta has no cycles_per_sec")
    if faults is not None:
        fault_cps = float(faults.meta.get("cycles_per_sec") or cps)
        if fault_cps != cps:
            raise PlanError(f"{faults.path} was written with a different clock rate ({fault_cps:g}) than "
                            f"{run.path} ({cps:g}); are they from the same run on the same target?")

    bursts: list[Burst] = []
    if faults is not None:
        priority = int(faults.meta.get("priority", DEFAULT_PRIORITY))
        window_start = chosen.t_signal - context_us * cps / 1e6
        for action in sorted(faults.actions, key=lambda a: a.t_start):
            if action.t_end > window_start and action.t_start < chosen.t_arrive:
                start = round((action.t_start - chosen.t_signal) / cps * 1e6)
                end = round((action.t_end - chosen.t_signal) / cps * 1e6)
                if end > start:
                    bursts.append(Burst(start, end, priority))
    if len(bursts) > MAX_BURSTS:
        raise PlanError(f"{len(bursts)} bursts overlap this stop; a plan holds at most {MAX_BURSTS}")

    deadline = int(run.deadline_us)
    needed = minimum_spacing_us(deadline, bursts)
    if spacing_us is None:
        spacing_us = max(50_000, math.ceil(needed / 1000) * 1000)
    elif spacing_us < needed:
        raise PlanError(f"spacing_us {spacing_us} is too short; repetitions would overlap (need at least {needed})")

    # The target reads source as one word of at most 63 characters.
    source = "-".join(run.label.split())[:63] or "unlabelled"
    plan = Plan(source=source, trial=chosen.trial, deadline_us=deadline, repeat=repeat,
                spacing_us=spacing_us, lead_us=lead_us, bursts=bursts,
                original_response_us=chosen.response_us)
    # Check the plan with the target's own rules, so a plan written here is
    # never refused there (a burst 12 s before the signal, say).
    parse_plan(plan.to_text())
    return plan


_WHOLE = re.compile(r"[+-]?[0-9]+")   # what the target's sscanf accepts; Python's int() also takes "1_000"


def _int(text: str, number: int, what: str) -> int:
    if not _WHOLE.fullmatch(text):
        raise PlanError(f"line {number}: {what} must be a whole number, not {text!r}")
    return int(text)


def parse_plan(text: str) -> Plan:
    """Parse and validate a plan file, with the same rules as dlab_plan_parse()
    on the target, so a plan the host accepts is never refused there."""
    fields: dict[str, int] = {}
    source = ""
    recorded: float | None = None
    bursts: list[Burst] = []
    version = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, *more = line.split(None, 1)          # spaces or tabs, as on the target
        rest = more[0].strip() if more else ""
        if key == "dlab-replay-plan":
            version = _int(rest, number, "the plan version")
        elif key == "source":
            if not rest or len(rest.split()) != 1 or len(rest) > 63:
                raise PlanError(f"line {number}: expected: source <run label> (one word, at most 63 characters)")
            source = rest
        elif key == "burst":
            parts = rest.split()
            if len(parts) != 3:
                raise PlanError(f"line {number}: expected: burst <start_us> <end_us> <priority>")
            start, end, prio = (_int(x, number, "a burst field") for x in parts)
            if end <= start:
                raise PlanError(f"line {number}: burst must end after it starts")
            if start < -MAX_OFFSET_US or end > MAX_OFFSET_US:
                raise PlanError(f"line {number}: burst must lie within 10 s of the signal")
            if not 1 <= prio <= 254:
                raise PlanError(f"line {number}: burst priority must be between 1 and 254")
            if len(bursts) >= MAX_BURSTS:
                raise PlanError(f"line {number}: too many bursts")
            bursts.append(Burst(start, end, prio))
        elif key == "recorded_response_us":
            try:
                recorded = float(rest)
            except ValueError:
                raise PlanError(f"line {number}: expected: recorded_response_us <microseconds>") from None
            if not recorded >= 0:
                raise PlanError(f"line {number}: expected: recorded_response_us <microseconds>")
        elif key in {"trial", "deadline_us", "repeat", "spacing_us", "lead_us"}:
            fields[key] = _int(rest, number, key)
        else:
            raise PlanError(f"line {number}: unknown keyword '{key}'")
    if version != PLAN_VERSION:
        raise PlanError("not a version 1 replay plan (first line must be: dlab-replay-plan 1)")
    for key in ("deadline_us", "repeat", "spacing_us"):
        if key not in fields:
            raise PlanError(f"plan is missing {key}")
    plan = Plan(source=source, trial=fields.get("trial", 0), deadline_us=fields["deadline_us"],
                repeat=fields["repeat"], spacing_us=fields["spacing_us"], lead_us=fields.get("lead_us", 2000),
                bursts=bursts, original_response_us=recorded)
    if not 0 < plan.deadline_us <= MAX_OFFSET_US:
        raise PlanError("deadline_us must be between 1 and 10000000")
    if not 1 <= plan.repeat <= 100000:
        raise PlanError("repeat must be between 1 and 100000")
    if not 0 < plan.spacing_us <= MAX_SPACING_US:
        raise PlanError("spacing_us must be between 1 and 60000000")
    if not 0 <= plan.lead_us <= MAX_OFFSET_US:
        raise PlanError("lead_us must be between 0 and 10000000")
    if plan.trial < 0:
        raise PlanError("trial must not be negative")
    needed = minimum_spacing_us(plan.deadline_us, bursts)
    if plan.spacing_us < needed:
        raise PlanError(f"spacing_us {plan.spacing_us} is too short: repetitions would overlap (need at least {needed})")
    return plan


def load_plan(path: str | Path) -> Plan:
    return parse_plan(Path(path).read_text())


def schedule(plan: Plan) -> list[tuple]:
    """Expanded schedule, exactly as `dlab-replay --dry-run` prints it."""
    merged: list[Burst] = []
    for b in sorted(plan.bursts, key=lambda b: b.start_us):
        if merged and b.start_us <= merged[-1].end_us:
            last = merged[-1]
            merged[-1] = Burst(last.start_us, max(last.end_us, b.end_us), max(last.priority, b.priority))
        else:
            merged.append(b)
    first = max([plan.lead_us] + [-b.start_us for b in merged])
    out: list[tuple] = []
    for r in range(plan.repeat):
        at = first + r * plan.spacing_us
        out.append(("signal", r, at))
        for i, b in enumerate(merged):
            out.append(("burst", r, i, at + b.start_us, at + b.end_us, b.priority))
    return out


@dataclass
class Fidelity:
    repetitions: int
    reproduced: int
    rate: float
    low95: float
    high95: float
    verdict: LabelledResult

    def to_dict(self) -> dict:
        return {"repetitions": self.repetitions, "reproduced": self.reproduced, "rate": self.rate,
                "low95": self.low95, "high95": self.high95, **self.verdict.to_dict()}


def fidelity(replay: RunResult, plan: Plan | None = None) -> Fidelity:
    """How often the replayed stop missed its deadline again."""
    n = len(replay.trials)
    if n == 0:
        raise PlanError(f"{replay.path} has no repetitions")
    if plan is not None and replay.deadline_us != plan.deadline_us:
        raise PlanError(f"{replay.path} was judged against a {replay.deadline_us:g} us deadline, "
                        f"but the plan's deadline is {plan.deadline_us} us; these do not belong together")
    misses = sum(1 for t in replay.trials if t.miss)
    rate = misses / n
    low, high = wilson_interval(misses, n)

    if plan is not None and n != plan.repeat:
        verdict = LabelledResult(Verdict.PARTIAL,
                                 f"The plan asked for {plan.repeat} replays but the results hold {n}; "
                                 "some repetitions are missing, so the rate may be biased.")
    elif plan is not None and plan.original_response_us is not None and plan.original_response_us <= plan.deadline_us:
        verdict = LabelledResult(Verdict.UNCONFIRMED, "The planned stop was on time when recorded, so there was no failure to reproduce.")
    elif replay.source != "qnx-target":
        verdict = LabelledResult(Verdict.UNCONFIRMED, f"Not measured on a QNX target (source: {replay.source}).")
    elif n < 20:
        verdict = LabelledResult(Verdict.UNCONFIRMED, f"Only {n} repetitions; use at least 20, ideally 100.")
    elif rate >= FIDELITY_TARGET and n < MIN_REPS_FOR_REPRODUCED:
        verdict = LabelledResult(Verdict.PARTIAL,
                                 f"The late stop came back in {misses} of {n} replays ({rate:.0%}), but with only {n} "
                                 f"the true rate could be as low as {low:.0%}. Replay at least {MIN_REPS_FOR_REPRODUCED} times.")
    elif rate >= FIDELITY_TARGET:
        verdict = LabelledResult(Verdict.REPRODUCED,
                                 f"The late stop came back in {misses} of {n} replays ({rate:.0%}), meeting the {FIDELITY_TARGET:.0%} target.")
    else:
        verdict = LabelledResult(Verdict.UNCONFIRMED,
                                 f"The late stop came back in only {misses} of {n} replays ({rate:.0%}); the target is {FIDELITY_TARGET:.0%}. "
                                 "Something the plan does not capture also matters.")
    return Fidelity(n, misses, rate, low, high, verdict)

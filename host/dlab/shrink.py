"""`dlab shrink`: cut a recorded late stop down to what causes it, and measure its margins.

Experiments, each REPLAYS replays of a changed plan on the target (through a
runner command, so the algorithm is the same on any setup):

  1. As recorded: the failure must still reproduce (late in >= LATE_MIN).
  2. Each burst removed: a burst is a cause if the stop is then on time
     (late in <= ON_TIME_MAX). If no single burst is, all are removed at once.
  3. The causes alone: the stop must still be late with only them.
  4. Margins of the first cause, by bisection in STEP_US steps: the shortest
     burst that still makes the stop late, and the earliest and latest start
     at which it still does.
  5. Configuration: the recording replayed with each given catalogue fix
     (for example inherit, log-after-stop). A fix that makes the stop on time
     shows which part of the configuration is a cause.

Writes minimal-<mode>.json and margin-<mode>.json (the dashboard's formats),
with every experiment and its results file. A run whose result is neither
clearly late nor clearly on time ("mixed") is recorded as such and ends that
search at the interval it narrowed to.

Verdict: Minimal cause confirmed only when the failure reproduced, the causes
were each shown necessary and together sufficient, and every run was measured
on a QNX target with faithful replay timing. Otherwise Partial or Unconfirmed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from .catalogue import CatalogueError, fix_for_variant
from .gate import _replay_timing
from .replay import Burst, Plan, minimum_spacing_us, parse_plan
from .results import RunResult, load_results
from .verdicts import Verdict

REPLAYS = 10
LATE_MIN = 9          # of 10: still late
ON_TIME_MAX = 1       # of 10: on time
STEP_US = 50


class ShrinkError(ValueError):
    """The failure does not reproduce, or a run's files are missing or unusable."""


@dataclass
class Experiment:
    number: int
    name: str
    variant: str
    bursts: list[Burst]
    late: int
    replays: int
    file: str

    @property
    def outcome(self) -> str:
        if self.late >= LATE_MIN * self.replays / REPLAYS:
            return "late"
        if self.late <= ON_TIME_MAX * self.replays / REPLAYS:
            return "on time"
        return "mixed"

    def to_dict(self) -> dict:
        return {"n": self.number, "name": self.name, "variant": self.variant,
                "bursts": [[b.start_us, b.end_us, b.priority] for b in self.bursts],
                "late": self.late, "replays": self.replays, "outcome": self.outcome, "file": self.file}


# A runner replays `plan` with configuration `variant` on the target and returns the results
# file, plus the wake-up log if it has one: (results, wakeups or None).
Runner = Callable[[Plan, str, str], tuple[Path, Path | None]]


def _with_bursts(plan: Plan, bursts: list[Burst], repeat: int) -> Plan:
    spacing = max(plan.spacing_us, -(-minimum_spacing_us(plan.deadline_us, bursts) // 1000) * 1000)
    candidate = replace(plan, bursts=list(bursts), repeat=repeat, spacing_us=spacing)
    parse_plan(candidate.to_text())        # the target's own rules
    return candidate


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48]


class _Lab:
    def __init__(self, plan: Plan, runner: Runner, out: Path, replays: int):
        self.plan, self.runner, self.out, self.replays = plan, runner, out, replays
        self.experiments: list[Experiment] = []
        self.runs: list[RunResult] = []
        self.folder = out

    def test(self, name: str, bursts: list[Burst], variant: str = "fixed") -> Experiment:
        candidate = _with_bursts(self.plan, bursts, self.replays)
        number = len(self.experiments) + 1
        stem = f"{number:02d}-{_slug(name)}"
        results, wakeups = self.runner(candidate, variant, stem)
        target = self.out / f"{stem}.jsonl"
        if Path(results) != target:
            target.write_bytes(Path(results).read_bytes())
        keep = self.out / f"wakeups-{stem}.jsonl"
        if wakeups is not None and Path(wakeups) != keep:
            keep.write_bytes(Path(wakeups).read_bytes())
        run = load_results(target)
        if len(run.trials) != self.replays:
            raise ShrinkError(f"{name}: {len(run.trials)} replays, {self.replays} expected; a partial run must not be used")
        if run.deadline_us != self.plan.deadline_us:
            raise ShrinkError(f"{name}: judged against {run.deadline_us:g} us, the plan's deadline is {self.plan.deadline_us} us")
        late = sum(1 for t in run.trials if t.miss)
        exp = Experiment(number, name, variant, list(bursts), late, len(run.trials), target.name)
        self.experiments.append(exp)
        self.runs.append(run)
        return exp


def _bisect(lab: _Lab, lo: int, hi: int, make: Callable[[int], tuple[str, list[Burst]]],
            like_hi: Callable[[Experiment], bool]):
    """Narrow [lo, hi] to STEP_US, `like_hi` saying whether a run falls on hi's side.
    Returns (lo, hi, tested), tested being every (value, experiment) the search ran."""
    tested = []
    while hi - lo > STEP_US:
        mid = lo + max(1, (hi - lo) // (2 * STEP_US)) * STEP_US
        if mid >= hi:
            break
        name, bursts = make(mid)
        exp = lab.test(name, bursts)
        tested.append((mid, exp))
        if like_hi(exp):
            hi = mid
        else:
            lo = mid
    return lo, hi, tested


def _late(e: Experiment) -> bool:          # reliably late; a mixed run is not
    return e.outcome == "late"


def _not_on_time(e: Experiment) -> bool:   # anything but reliably on time
    return e.outcome != "on time"


def _mixed(kind: str, tested: list) -> list[dict]:
    return [{"kind": kind, "at_us": v, "late": e.late, "replays": e.replays} for v, e in tested if e.outcome == "mixed"]


def shrink(plan: Plan, runner: Runner, out_dir: str | Path, replays: int = REPLAYS,
           fixes: tuple[str, ...] = ("inherit", "log-after-stop")) -> _Lab:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    lab = _Lab(plan, runner, out, replays)
    bursts = list(plan.bursts)

    base = lab.test("As recorded", bursts)
    if base.outcome != "late":
        raise ShrinkError(f"the recorded failure does not reproduce: late in {base.late} of {base.replays} replays")

    lab.necessary = [b for i, b in enumerate(bursts)
                     if lab.test(f"Without burst {i + 1}", bursts[:i] + bursts[i + 1:]).outcome == "on time"]
    lab.jointly = False
    if bursts and not lab.necessary:
        if lab.test("Without any burst", []).outcome == "on time":
            lab.necessary, lab.jointly = list(bursts), True
    lab.sufficient = None
    if lab.necessary and len(lab.necessary) < len(bursts):
        lab.sufficient = lab.test("Only the causing bursts", lab.necessary).outcome == "late"
    elif lab.necessary:
        lab.sufficient = True            # all bursts are the causes, and "As recorded" was late

    lab.margins = {}
    if lab.necessary and not lab.jointly:
        b = lab.necessary[0]
        others = [x for x in bursts if x is not b]
        length = b.end_us - b.start_us
        mixed: list[dict] = []

        def sized(L):
            return f"Burst {L} us long", others + [Burst(b.start_us, b.start_us + L, b.priority)]

        def starting(label):
            return lambda s: (label.format(s=s), others + [Burst(s, s + length, b.priority)])

        # Shortest burst that is reliably late; then the longest that is reliably on time,
        # searched separately because timing jitter can leave mixed results in between.
        _, short, tested = _bisect(lab, 0, length, sized, _late)
        lab.margins["shortest_late_us"] = short
        ok = max([v for v, e in tested if e.outcome == "on time"], default=0)   # 0: without it, on time
        above = min([v for v, e in tested if e.outcome != "on time" and v > ok] + [short])
        ok, _, more = _bisect(lab, ok, above, sized, _not_on_time)
        lab.margins["longest_on_time_us"] = ok
        mixed += _mixed("length", tested + more)
        far = plan.deadline_us
        if lab.test(f"Burst starting {b.start_us + far} us after the signal",
                    others + [Burst(b.start_us + far, b.end_us + far, b.priority)]).outcome != "late":
            latest, _, tested = _bisect(lab, b.start_us, b.start_us + far,
                                        starting("Burst starting {s} us after the signal"), lambda e: not _late(e))
            lab.margins["latest_start_us"] = latest
            mixed += _mixed("start", tested)
        early = b.start_us - far
        if lab.test(f"Burst starting {-early} us before the signal",
                    others + [Burst(early, early + length, b.priority)]).outcome != "late":
            _, earliest, tested = _bisect(lab, early, b.start_us, starting("Burst starting {s} us from the signal"), _late)
            lab.margins["earliest_start_us"] = earliest
            mixed += _mixed("start", tested)
        lab.margins["mixed"] = mixed

    lab.config = {}
    for variant in fixes:
        try:
            fix = fix_for_variant(variant)
        except CatalogueError as exc:
            raise ShrinkError(str(exc)) from None
        lab.config[variant] = (fix, lab.test(f"As recorded, with {fix.id}", bursts, variant))
    return lab


def _verdict(lab: _Lab) -> tuple[Verdict, str, dict]:
    timing, timing_problem = _replay_timing(lab.folder, lab.runs)
    sources = sorted({r.source for r in lab.runs})
    if sources != ["qnx-target"]:
        return Verdict.UNCONFIRMED, f"Not every run was measured on a QNX target (source: {', '.join(sources)}).", timing
    if timing_problem:
        return Verdict.UNCONFIRMED, f"The replays are not a valid experiment: {timing_problem}", timing
    if not lab.necessary:
        return Verdict.PARTIAL, "No recorded burst is necessary for the late stop: something the plan does not capture also matters.", timing
    if not lab.sufficient:
        return Verdict.PARTIAL, "The bursts shown necessary are not enough on their own to make the stop late.", timing
    return Verdict.MINIMAL_CAUSE_CONFIRMED, "Each cause shown necessary, and together sufficient, in replays on QNX.", timing


def report(lab: _Lab, system: dict, recorded_events: int, call_us: float = 0.0) -> tuple[dict, dict]:
    """The dashboard's minimal-<mode>.json and margin-<mode>.json. `call_us` is when the
    recorded late stop's blocking call began, from the recording (0 if not known)."""
    verdict, reason, timing = _verdict(lab)
    plan, n = lab.plan, lab.replays
    by = {e.name: e for e in lab.experiments}
    causing = []
    for i, b in enumerate(lab.plan.bursts):
        if b in lab.necessary:
            gone = by.get(f"Without burst {i + 1}") or by.get("Without any burst")
            causing.append({
                "t_us": b.start_us,
                "what": f"A CPU burst of {(b.end_us - b.start_us) / 1000:.1f} ms at priority {b.priority} starts",
                "evidence": f"Without it the stop is on time in {gone.replays - gone.late} of {gone.replays} replays",
            })
    comps = {c["name"]: c for c in system.get("component", [])}
    server = next((c for c in comps.values() if c.get("fixed_priority")), None)
    client = next((c for c in comps.values() if server and server["name"] in c.get("calls", [])), None)
    helped = {v: (fix, e) for v, (fix, e) in lab.config.items() if e.outcome == "on time"}
    if server and client and helped:
        evidence = "; ".join(f"with {fix.id} ({fix.title[0].lower() + fix.title[1:]}) the stop is on time in "
                             f"{e.replays - e.late} of {e.replays}" for fix, e in helped.values())
        causing.append({
            "t_us": round(call_us, 1),
            "what": f"{client['name']} (priority {client['priority']}) makes a blocking call to {server['name']}, "
                    f"which keeps fixed priority {server['priority']}",
            "evidence": evidence[0].upper() + evidence[1:],
        })
    m = lab.margins
    by_len = {e.name: e for e in lab.experiments}

    def counts(name: str) -> str:
        e = by_len.get(name)
        return f" (late in {e.late} of {e.replays})" if e else ""

    def edge(kind: str) -> str:
        points = [x for x in m.get("mixed", []) if x["kind"] == kind]
        if not points:
            return ""
        return " (near the edge results were mixed: " + ", ".join(
            f"{x['late']} of {x['replays']} late at {x['at_us']} us" for x in points) + ")"

    parts = []
    if "shortest_late_us" in m:
        short, long_ok = m["shortest_late_us"], m["longest_on_time_us"]
        short_counts = counts(f"Burst {short} us long")
        long_counts = counts(f"Burst {long_ok} us long")
        parts.append(f"a burst of {short} us makes the stop reliably late{short_counts} and one of {long_ok} us "
                     f"leaves it on time{long_counts}" + edge("length"))
    if "earliest_start_us" in m and "latest_start_us" in m:
        parts.append(f"a full-length burst makes it reliably late when it starts between {m['earliest_start_us']} us "
                     f"and {m['latest_start_us']} us from the stop signal" + edge("start"))
    conclusion = None
    if server and client and causing:
        conclusion = (f"The stop is late when interference at a priority between {server['name']}'s "
                      f"({server['priority']}) and {client['name']}'s ({client['priority']}) runs while "
                      f"{client['name']} waits for {server['name']}: a priority inversion. "
                      + ("Measured on the replays: " + "; ".join(parts) + "." if parts else ""))
    sources = {r.source for r in lab.runs}
    minimal = {
        "kind": "minimal_cause",
        "source": "qnx-target" if sources == {"qnx-target"} else sorted(sources - {"qnx-target"})[0],
        "trial": plan.trial, "recorded_events": recorded_events, "replays_per_test": n,
        "causing_events": causing, "conclusion": conclusion,
        "verdict": verdict.value, "reason": reason, "margins": m, "replay_timing": timing,
        "experiments": [e.to_dict() for e in lab.experiments],
    }
    messages = []
    if server and client and "longest_on_time_us" in m:
        messages.append({"message": f"Call to {server['name']}", "from": client["name"], "to": server["name"],
                         "margin_us": m["longest_on_time_us"]})
    margin = {"kind": "margin", "source": minimal["source"], "deadline_us": plan.deadline_us, "step_us": STEP_US,
              "replays_per_step": n, "messages": messages,
              "note": "How long priority-30 interference during the call can last before the stop is late"}
    return minimal, margin


def check(folder: str | Path, minimal: dict) -> list[str]:
    """Differences between a stored minimal cause and the experiment files it rests on."""
    folder = Path(folder)
    problems, runs = [], []
    for e in minimal.get("experiments", []):
        path = folder / e["file"]
        if not path.exists():
            problems.append(f"{e['file']} is missing")
            continue
        run = load_results(path)
        runs.append(run)
        late = sum(1 for t in run.trials if t.miss)
        if (late, len(run.trials)) != (e["late"], e["replays"]):
            problems.append(f"{e['file']}: {late} of {len(run.trials)} late, the file says {e['late']} of {e['replays']}")
    if minimal.get("verdict") == Verdict.MINIMAL_CAUSE_CONFIRMED.value:
        if {r.source for r in runs} != {"qnx-target"}:
            problems.append("claims Minimal cause confirmed, but not every run was measured on a QNX target")
        _, timing_problem = _replay_timing(folder, runs)
        if timing_problem:
            problems.append(f"claims Minimal cause confirmed, but {timing_problem}")
        outcomes = {e["name"]: e["outcome"] for e in minimal.get("experiments", [])}
        if outcomes.get("As recorded") != "late":
            problems.append("claims Minimal cause confirmed, but the recorded failure did not reproduce")
        if not any(name.startswith("Without") and outcome == "on time" for name, outcome in outcomes.items()):
            problems.append("claims Minimal cause confirmed, but no removal made the stop on time")
    return problems


def write_reports(minimal: dict, margin: dict, out_dir: str | Path, mode: str = "fixed") -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / f"minimal-{mode}.json", out / f"margin-{mode}.json"]
    paths[0].write_text(json.dumps(minimal, indent=2) + "\n")
    paths[1].write_text(json.dumps(margin, indent=2) + "\n")
    return paths

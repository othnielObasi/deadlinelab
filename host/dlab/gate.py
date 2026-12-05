"""`dlab gate`: the evidence gate. A fix is accepted only when replays of the
same recorded failure prove it, before and after, interleaved.

Input: the folder scripts/gate-estop.sh writes on the target, copied to the
host: smoke-<arm>.jsonl, full-<NN>-<arm>.jsonl, solo-<variant>.jsonl,
plan.txt and order.txt. Optionally the proposal.json from `dlab propose`.

Stages (the dashboard's gate-<mode>.json format, docs/DASHBOARD.md):
  Validity  the fix is in the catalogue (host/dlab/catalogue.py), the
            proposal, if given, names the variant that was replayed, and
            every replay ran on high-resolution timers with no signal
            wake-up more than half a tick (500 us) late, from each run's
            wake-up log (wakeups-<run>.jsonl). On the 1 ms tick a burst
            could wake a whole tick late and the replay re-created something
            else. The signal thread runs at the top priority, so its
            lateness measures the timer. The burst thread's start delay is
            reported but not judged: it includes waiting for the CPU behind
            higher-priority threads, which a fix may rightly cause.
  Smoke     a few replays per arm: the fix is late less often than the baseline
  Full      >= 1,000 interleaved replays per arm. Passes when the baseline is
            Reproduced (late in >= 95%), the fix's miss rate has a 95% upper
            bound of at most 0.5% (the scenario's assert in
            scenarios/estop-inversion.yaml), and the fall in miss rate has a
            95% interval wholly below zero (Newcombe)
  Solo      replays of the fix alone: no late stop at all

Verdict (fixed labels, host/dlab/verdicts.py):
  Fix accepted  every stage passed
  Partial       Full shows a real improvement (interval below zero) but a
                threshold or Solo was not met
  Unconfirmed   anything else, or any file not measured on a QNX target
These thresholds are fixed. Do not loosen one to make a fix pass.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .catalogue import BASELINE_VARIANT, CatalogueError, Fix, fix_for_variant, get_fix
from .replay import FIDELITY_TARGET, load_plan
from .results import RunResult, load_results
from .stats import MIN_TRIALS_FOR_CLAIMS, newcombe_diff_interval, wilson_interval
from .verdicts import Verdict

FIX_MISS_RATE_UPPER95_MAX = 0.005     # scenarios/estop-inversion.yaml: miss_rate_upper95_max
SOLO_MAX_MISSES = 0
MAX_WAKE_LATE_US = 500                # signal wake-ups; half the 1 ms tick (tick-quantised: 900 us+)
REQUIRED_TIMER = "high-resolution"    # what dlab-replay writes on QNX


class GateError(ValueError):
    """The gate's files are missing, incomplete or inconsistent."""


@dataclass
class Arm:
    files: list[RunResult]

    @property
    def trials(self) -> int:
        return sum(len(r.trials) for r in self.files)

    @property
    def misses(self) -> int:
        return sum(1 for r in self.files for t in r.trials if t.miss)

    @property
    def worst_us(self) -> float:
        return max(t.response_us for r in self.files for t in r.trials)


def _read_order(folder: Path) -> dict:
    path = folder / "order.txt"
    if not path.exists():
        raise GateError(f"{folder}: no order.txt; is this a folder written by gate-estop.sh?")
    order: dict = {"blocks_run": []}
    for line in path.read_text().splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "block" and len(parts) == 4:
            order["blocks_run"].append((parts[1], parts[2], parts[3]))
        elif parts[0] == "complete":
            order["complete"] = True
        elif len(parts) == 2:
            order[parts[0]] = parts[1]
    if not order.get("complete"):
        raise GateError(f"{folder}: the gate did not finish (order.txt has no 'complete' line); "
                        "its results must not be used. Run gate-estop.sh again.")
    for key in ("baseline", "variant", "smoke", "blocks", "per_block", "solo"):
        if key not in order:
            raise GateError(f"{folder}/order.txt: missing '{key}'")
    for key in ("smoke", "blocks", "per_block", "solo"):
        if not re.fullmatch(r"[0-9]+", order[key]) or int(order[key]) < 1:
            raise GateError(f"{folder}/order.txt: '{key}' must be a positive whole number")
        order[key] = int(order[key])
    if len(order["blocks_run"]) != order["blocks"]:
        raise GateError(f"{folder}/order.txt: {len(order['blocks_run'])} blocks listed, {order['blocks']} expected")
    return order


def _load(folder: Path, name: str, expected: int, deadline_us: int) -> RunResult:
    path = folder / name
    if not path.exists():
        raise GateError(f"{folder}: {name} is missing; the gate is incomplete")
    run = load_results(path)
    if len(run.trials) != expected:
        raise GateError(f"{name}: {len(run.trials)} replays, {expected} expected; a partial file must not be used")
    if run.deadline_us != deadline_us:
        raise GateError(f"{name}: judged against {run.deadline_us:g} us, the plan's deadline is {deadline_us} us")
    return run


def _replay_timing(folder: Path, runs: list[RunResult]) -> tuple[dict, str | None]:
    """How the replays were woken, from each run's wake-up log. Returns (summary, problem or None)."""
    timers, worst, worst_burst, problem = set(), 0, 0, None
    for run in runs:
        log = folder / f"wakeups-{run.path.name}"
        if not log.exists():
            problem = problem or f"no wake-up log for {run.path.name}: cannot show the replays ran on time"
            continue
        meta, rows = None, []
        for line in log.read_text().splitlines():
            if not line.strip():
                continue
            obj = json.loads(line)
            if "meta" in obj:
                meta = obj["meta"]
            else:
                rows.append(obj)
        timer = (meta or {}).get("timer", "unknown")
        timers.add(timer)
        late = max((int(r.get("signal_late_us", 0)) for r in rows), default=0)
        worst = max(worst, late)
        worst_burst = max(worst_burst, max((int(r.get("burst_late_us", 0)) for r in rows), default=0))
        if timer != REQUIRED_TIMER:
            problem = problem or (f"{run.path.name} was replayed with {timer} timers, not {REQUIRED_TIMER}: "
                                  "on the clock tick a burst can wake a whole tick late")
        elif late > MAX_WAKE_LATE_US:
            problem = problem or (f"a signal wake-up in {run.path.name} was {late} us late (limit {MAX_WAKE_LATE_US} us), "
                                  "so the replay did not re-create the recorded timing")
    summary = {"timer": ", ".join(sorted(timers)) or "unknown", "worst_signal_late_us": worst,
               "worst_burst_start_us": worst_burst, "limit_us": MAX_WAKE_LATE_US, "runs": len(runs)}
    return summary, problem


def _stage(name: str, detail: str, trials: int | None = None, base: Arm | None = None,
           var: Arm | None = None, passed: bool | None = None, **extra) -> dict:
    out: dict = {"name": name, "detail": detail}
    if trials is not None:
        out["trials"] = trials
    if base is not None:
        out["baseline_misses"] = base.misses
    if var is not None:
        out["variant_misses"] = var.misses
    out["pass"] = passed
    out.update(extra)
    return out


def evaluate(folder: str | Path, proposal: dict | None = None) -> dict:
    """Compute every stage and the verdict from a gate folder. Raises GateError on bad input."""
    folder = Path(folder)
    order = _read_order(folder)
    plan = load_plan(folder / "plan.txt")
    baseline, variant = order["baseline"], order["variant"]
    if baseline != BASELINE_VARIANT:
        raise GateError(f"order.txt: baseline is '{baseline}', expected '{BASELINE_VARIANT}'")

    # Validity: the replayed variant is a catalogue fix, and the one proposed.
    try:
        fix: Fix | None = fix_for_variant(variant)
        valid, why = True, f"In the fix catalogue and within bounds: {fix.bounds}"
    except CatalogueError as exc:
        fix, valid, why = None, False, str(exc)
    if valid and proposal is not None and "variant" in proposal and proposal["variant"] != variant:
        valid, why = False, (f"The proposal names '{proposal.get('chosen')}' (variant {proposal.get('variant')}), "
                             f"but this gate replayed '{variant}'")
    if valid and proposal is not None and proposal.get("trial") not in (None, plan.trial):
        valid, why = False, f"The proposal diagnosed trial {proposal.get('trial')}; this gate replays trial {plan.trial}"

    d = plan.deadline_us
    smoke_b = Arm([_load(folder, f"smoke-{baseline}.jsonl", order["smoke"], d)])
    smoke_v = Arm([_load(folder, f"smoke-{variant}.jsonl", order["smoke"], d)])
    full_b, full_v = Arm([]), Arm([])
    for nn, first, second in order["blocks_run"]:
        if {first, second} != {baseline, variant}:
            raise GateError(f"order.txt: block {nn} runs {first} and {second}, not {baseline} and {variant}")
        for arm_name in (first, second):
            run = _load(folder, f"full-{nn}-{arm_name}.jsonl", order["per_block"], d)
            (full_b if arm_name == baseline else full_v).files.append(run)
    solo_v = Arm([_load(folder, f"solo-{variant}.jsonl", order["solo"], d)])

    every = smoke_b.files + smoke_v.files + full_b.files + full_v.files + solo_v.files
    timing, timing_problem = _replay_timing(folder, every)
    if valid and timing_problem:
        valid, why = False, f"The replays are not a valid experiment: {timing_problem}"
    elif valid:
        why += (f". Every replay ran on {timing['timer']} timers; latest signal wake-up "
                f"{timing['worst_signal_late_us']} us (limit {MAX_WAKE_LATE_US} us)")
    not_qnx = sorted({r.source for r in every if r.source != "qnx-target"})
    cps = {r.meta.get("cycles_per_sec") for r in every}
    if len(cps) != 1:
        raise GateError("the gate's files come from targets with different clock rates; they do not belong together")

    # Smoke
    smoke_pass = smoke_v.misses < smoke_b.misses
    smoke = _stage("Smoke", f"{order['smoke']} replays per arm", order["smoke"], smoke_b, smoke_v, smoke_pass)

    # Full
    n_b, n_v = full_b.trials, full_v.trials
    b_rate = full_b.misses / n_b
    v_low, v_high = wilson_interval(full_v.misses, n_v)
    diff, diff_low, diff_high = newcombe_diff_interval(full_b.misses, n_b, full_v.misses, n_v)
    reproduced = b_rate >= FIDELITY_TARGET and n_b >= MIN_TRIALS_FOR_CLAIMS
    enough = n_v >= MIN_TRIALS_FOR_CLAIMS
    improved = diff_high < 0
    under_threshold = v_high <= FIX_MISS_RATE_UPPER95_MAX
    full_pass = reproduced and enough and improved and under_threshold
    full = _stage("Full", f"{n_v:,} interleaved replays per arm ({order['blocks']} blocks of {order['per_block']:,}, "
                  "alternating which runs first)", n_v, full_b, full_v, full_pass,
                  baseline_rate=round(b_rate, 4), variant_rate_high95=round(v_high, 5),
                  miss_rate_change=round(diff, 4), miss_rate_change_95=[round(diff_low, 4), round(diff_high, 4)],
                  baseline_worst_us=round(full_b.worst_us, 1), variant_worst_us=round(full_v.worst_us, 1))

    # Solo
    solo_pass = solo_v.misses <= SOLO_MAX_MISSES
    solo = _stage("Solo", f"{order['solo']} replays of the fix alone", order["solo"], None, solo_v, solo_pass,
                  variant_worst_us=round(solo_v.worst_us, 1))

    validity = _stage("Validity", why, passed=valid)
    stages = [validity, smoke, full, solo]

    if not valid:
        verdict, reason = Verdict.UNCONFIRMED, why
    elif not_qnx:
        verdict, reason = Verdict.UNCONFIRMED, f"Not every file was measured on a QNX target (source: {', '.join(not_qnx)})."
    elif not reproduced:
        verdict, reason = Verdict.UNCONFIRMED, (
            f"The failure came back in only {full_b.misses} of {n_b} baseline replays ({b_rate:.1%}); "
            f"a fix can only be judged against a failure that reproduces in at least {FIDELITY_TARGET:.0%}.")
    elif all(s["pass"] for s in stages):
        verdict, reason = Verdict.FIX_ACCEPTED, (
            f"Late in {full_b.misses} of {n_b} replays before the fix and {full_v.misses} of {n_v} after, interleaved; "
            f"{solo_v.misses} of {order['solo']} late with the fix alone.")
    elif improved:
        missed = [s["name"] for s in (smoke, full, solo) if not s["pass"]]
        verdict, reason = Verdict.PARTIAL, (
            f"The fix lowers the miss rate (change {diff:+.1%}, 95% interval {diff_low:+.1%} to {diff_high:+.1%}), "
            f"but did not pass: {', '.join(missed)}.")
    else:
        verdict, reason = Verdict.UNCONFIRMED, (
            f"The fix did not remove the failure: late in {full_v.misses} of {n_v} replays with it, "
            f"{full_b.misses} of {n_b} without.")

    source = "qnx-target" if not not_qnx else not_qnx[0]
    textbook = (proposal or {}).get("textbook") or {}
    if fix is not None and textbook.get("fix"):
        same = "same change" if textbook["fix"] == fix.id else "a different change"
        textbook_text = f"{get_fix(textbook['fix']).textbook} ({same})"
    else:
        textbook_text = fix.textbook if fix else None
    gate = {
        "kind": "gate", "source": source,
        "baseline": f"fix-{variant}-before", "variant": f"fix-{variant}",
        "trial": plan.trial,
        "fix": fix.id if fix else None,
        "change": fix.title if fix else f"Unknown variant '{variant}'",
        "proposed_by": (proposal or {}).get("proposed_by") or "a developer",
        "textbook_fix": textbook_text,
        "diagnosis": (proposal or {}).get("diagnosis"),
        "stages": stages,
        "verdict": verdict.value,
        "reason": reason,
        "replay_timing": timing,
        "thresholds": {
            "baseline_reproduced_min": FIDELITY_TARGET,
            "fix_miss_rate_upper95_max": FIX_MISS_RATE_UPPER95_MAX,
            "solo_max_misses": SOLO_MAX_MISSES,
            "min_trials_per_arm": MIN_TRIALS_FOR_CLAIMS,
            "max_wake_late_us": MAX_WAKE_LATE_US,
        },
    }
    return {"gate": gate, "full_baseline": full_b, "full_variant": full_v, "variant": variant, "plan": plan}


def _combined(arm: Arm, label: str, extra_meta: dict) -> str:
    """One results file holding every replay of an arm, renumbered 1..N in the order they ran."""
    first = arm.files[0].meta
    sources = sorted({r.source for r in arm.files})
    meta = {"label": label, "deadline_us": first.get("deadline_us"), "cycles_per_sec": first.get("cycles_per_sec"),
            "discarded": sum(int(r.meta.get("discarded", 0) or 0) for r in arm.files),
            "source": "qnx-target" if sources == ["qnx-target"] else next(s for s in sources if s != "qnx-target"),
            **extra_meta}
    lines = [json.dumps({"meta": meta})]
    n = 0
    for run in arm.files:
        for t in run.trials:
            n += 1
            lines.append(json.dumps({"trial": n, "t_signal": t.t_signal, "t_arrive": t.t_arrive,
                                     "response_us": round(t.response_us, 1), "miss": t.miss}))
    return "\n".join(lines) + "\n"


def write_outputs(result: dict, out_dir: str | Path) -> list[Path]:
    """gate-fix-<variant>.json plus the two Full arms as results files, for the dashboard and reports."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    v, plan = result["variant"], result["plan"]
    gate = result["gate"]
    paths = [out / f"gate-fix-{v}.json", out / f"results-fix-{v}-before.jsonl", out / f"results-fix-{v}.jsonl"]
    paths[0].write_text(json.dumps(gate, indent=2) + "\n")
    common = {"gate": f"fix-{v}", "trial_replayed": plan.trial}
    paths[1].write_text(_combined(result["full_baseline"],
                                  f"Before the fix: {result['full_baseline'].trials:,} replays of trial {plan.trial}", common))
    paths[2].write_text(_combined(result["full_variant"],
                                  f"With the fix ({v}): {result['full_variant'].trials:,} replays of trial {plan.trial}", common))
    return paths


def check(result: dict, gate_file: str | Path) -> list[str]:
    """Differences between a recomputed gate and a stored gate file (empty if they agree)."""
    stored = json.loads(Path(gate_file).read_text())
    mine = result["gate"]
    problems = []
    if stored.get("verdict") != mine["verdict"]:
        problems.append(f"verdict: file says {stored.get('verdict')!r}, the evidence gives {mine['verdict']!r}")
    for s_stored, s_mine in zip(stored.get("stages", []), mine["stages"]):
        for key in ("pass", "trials", "baseline_misses", "variant_misses"):
            if s_stored.get(key) != s_mine.get(key):
                problems.append(f"{s_mine['name']} {key}: file says {s_stored.get(key)!r}, "
                                f"the evidence gives {s_mine.get(key)!r}")
    if len(stored.get("stages", [])) != len(mine["stages"]):
        problems.append("the number of stages differs")
    return problems

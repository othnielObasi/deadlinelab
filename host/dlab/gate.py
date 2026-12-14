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
        try:
            from .recording import _reject_constant, _unique_object

            entries = [json.loads(line, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
                       for line in log.read_text().splitlines() if line.strip()]
            if not entries or not isinstance(entries[0], dict) or not isinstance(entries[0].get("meta"), dict):
                raise ValueError("missing replay metadata")
            meta, rows = entries[0]["meta"], entries[1:]
            count = len(run.trials)
            if type(meta.get("repeat")) is not int or meta["repeat"] != count or len(rows) != count:
                raise ValueError("missing or incomplete wake-up rows")
            reps = set()
            for row in rows:
                if (not isinstance(row, dict) or any(type(row.get(field)) is not int or row[field] < 0
                        for field in ("rep", "signal_late_us", "burst_late_us"))):
                    raise ValueError("invalid wake-up row")
                reps.add(row["rep"])
            if reps != set(range(1, count + 1)):
                raise ValueError("duplicate or missing wake-up repetitions")
        except (ValueError, OSError) as exc:
            problem = problem or f"invalid wake-up log for {run.path.name}: {exc}"
            continue
        timer = meta.get("timer", "unknown")
        if not isinstance(timer, str):
            problem = problem or f"invalid timer in wake-up log for {run.path.name}"
            continue
        timers.add(timer)
        late = max(row["signal_late_us"] for row in rows)
        worst = max(worst, late)
        worst_burst = max(worst_burst, max(row["burst_late_us"] for row in rows))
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


def evaluate_scenario(folder: str | Path, scenario: dict) -> dict:
    """Judge interleaved scenario results using independently checked fidelity.

    Each arm's results and its per-trial observations must name the same plan,
    scenario and unique run. The plan carries response and state expectations.
    """
    import hashlib
    import math

    from .fidelity import compare_observations
    from .recording import _reject_constant, _unique_object

    def read_json(data):
        return json.loads(data, object_pairs_hook=_unique_object, parse_constant=_reject_constant)

    folder = Path(folder)
    if not isinstance(scenario, dict) or type(scenario.get('version')) is not int or scenario['version'] != 1:
        raise GateError('unsupported scenario configuration')
    for field in ('scenario_id', 'baseline', 'variant'):
        value = scenario.get(field)
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', value):
            raise GateError(f'invalid scenario {field}')
    scenario_id, baseline, variant = (scenario[field] for field in ('scenario_id', 'baseline', 'variant'))
    if baseline == variant:
        raise GateError('scenario arms must differ')
    arm_configs = scenario.get('arm_config_sha256')
    if (not isinstance(arm_configs, dict) or set(arm_configs) != {baseline, variant}
            or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value)
                   for value in arm_configs.values())
            or arm_configs[baseline] == arm_configs[variant]):
        raise GateError('scenario needs distinct stand-in configuration digests for both arms')
    deadline = scenario.get('deadline_us')
    tolerance = scenario.get('tolerance_ns')
    if type(deadline) is not int or deadline < 1 or type(tolerance) is not int or not 0 <= tolerance <= 500_000:
        raise GateError('scenario deadline or fidelity tolerance is invalid')
    digest = scenario.get('plan_sha256')
    if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise GateError('invalid plan digest')
    plan_path = folder / 'plan.json'
    try:
        plan_bytes = plan_path.read_bytes()
        if len(plan_bytes) > 512 * 1024 or hashlib.sha256(plan_bytes).hexdigest() != digest:
            raise GateError('plan digest does not match scenario')
        plan = read_json(plan_bytes)
        operations = plan.get('operations') if isinstance(plan, dict) else None
        if not isinstance(operations, list) or not operations or any(
            not isinstance(op, dict) or 'expected_response_hex' not in op or 'expected_state' not in op
            for op in operations
        ):
            raise GateError('plan needs response and state expectations for every operation')
        compare_observations(plan, [], tolerance_ns=tolerance)
        target = scenario.get('deadline_operation')
        fields = ('component', 'pid', 'tid', 'sequence')
        if (not isinstance(target, dict) or set(target) != set(fields)
                or not isinstance(target['component'], str)
                or any(type(target[field]) is not int for field in fields[1:])):
            raise GateError('invalid deadline operation identity')
        target_key = tuple(target[field] for field in fields)
        matching = [op for op in operations if tuple(op[field] for field in fields) == target_key]
        if len(matching) != 1:
            raise GateError('deadline operation must occur exactly once in the plan')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise GateError(f'invalid scenario plan: {exc}') from exc

    order = _read_order(folder)
    entries = [line.split() for line in (folder / 'order.txt').read_text().splitlines() if line.strip()]
    required = {'baseline', 'variant', 'smoke', 'blocks', 'per_block', 'solo', 'complete'}
    if any(entry[0] not in required | {'block'} for entry in entries):
        raise GateError('order.txt has unknown entries')
    if any(sum(entry[0] == field for entry in entries) != 1 for field in required):
        raise GateError('order.txt has missing or duplicate entries')
    if entries[-1] != ['complete']:
        raise GateError('order.txt must end with complete')
    if (order['baseline'], order['variant']) != (baseline, variant):
        raise GateError('recorded arms differ from scenario')
    if (order['blocks'] > 100 or max(order['smoke'], order['per_block'], order['solo']) > 1000
            or order['smoke'] * 2 + order['blocks'] * order['per_block'] * 2 + order['solo'] > 5000):
        raise GateError('scenario trial or block limit exceeded')
    blocks = order['blocks_run']
    for i, (name, first, second) in enumerate(blocks, start=1):
        if name != f'{i:02d}' or (first, second) != ((baseline, variant) if i % 2 else (variant, baseline)):
            raise GateError('interleaved block order is incomplete or inconsistent')

    smoke_b = Arm([_load(folder, f'smoke-{baseline}.jsonl', order['smoke'], deadline)])
    smoke_v = Arm([_load(folder, f'smoke-{variant}.jsonl', order['smoke'], deadline)])
    full_b, full_v = Arm([]), Arm([])
    for name, first, second in blocks:
        for arm in (first, second):
            run = _load(folder, f'full-{name}-{arm}.jsonl', order['per_block'], deadline)
            (full_b if arm == baseline else full_v).files.append(run)
    solo_v = Arm([_load(folder, f'solo-{variant}.jsonl', order['solo'], deadline)])
    runs = smoke_b.files + smoke_v.files + full_b.files + full_v.files + solo_v.files
    arms = {run.path: baseline for run in smoke_b.files + full_b.files}
    arms.update({run.path: variant for run in smoke_v.files + full_v.files + solo_v.files})
    run_ids = set()
    for run in runs:
        run_id = run.meta.get('run_id')
        expected_arm = arms[run.path]
        if (not isinstance(run_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', run_id)
                or run_id in run_ids or run.meta.get('scenario_id') != scenario_id
                or run.meta.get('arm') != expected_arm or run.meta.get('plan_sha256') != digest
                or run.meta.get('config_sha256') != arm_configs[expected_arm]
                or run.meta.get('execution_kind') != 'private-stand-in'):
            raise GateError(f'{run.path.name}: invalid or inconsistent run identity')
        run_ids.add(run_id)
        try:
            wakeup = folder / f'wakeups-{run.path.name}'
            with wakeup.open('r', encoding='utf-8') as handle:
                wakeup_meta = read_json(handle.readline())['meta']
            if (not isinstance(wakeup_meta, dict) or wakeup_meta.get('run_id') != run_id
                    or wakeup_meta.get('scenario_id') != scenario_id or wakeup_meta.get('arm') != expected_arm
                    or wakeup_meta.get('plan_sha256') != digest
                    or wakeup_meta.get('config_sha256') != arm_configs[expected_arm]
                    or wakeup_meta.get('execution_kind') != 'private-stand-in'):
                raise ValueError('wake-up run identity differs')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise GateError(f'{run.path.name}: invalid wake-up identity: {exc}') from exc
        try:
            if run.path.stat().st_size > 128 * 1024 * 1024:
                raise ValueError('results exceed size limit')
            raw_rows = [read_json(line) for line in run.path.read_bytes().splitlines() if line.strip()]
            if (len(raw_rows) != len(run.trials) + 1 or not isinstance(raw_rows[0], dict)
                    or set(raw_rows[0]) != {'meta'} or raw_rows[0]['meta'] != run.meta):
                raise ValueError('invalid results metadata')
            for row in raw_rows[1:]:
                if (not isinstance(row, dict) or type(row.get('trial')) is not int
                        or type(row.get('t_signal')) is not int or row['t_signal'] < 0
                        or type(row.get('t_arrive')) is not int or row['t_arrive'] < row['t_signal']
                        or type(row.get('miss')) is not bool):
                    raise ValueError('invalid results row')
        except (OSError, ValueError, TypeError) as exc:
            raise GateError(f'{run.path.name}: invalid result data: {exc}') from exc
        frequency = run.meta.get('cycles_per_sec')
        if (type(frequency) not in (int, float) or not math.isfinite(frequency) or frequency <= 0
                or [trial.trial for trial in run.trials] != list(range(1, len(run.trials) + 1))
                or any(not math.isfinite(t.response_us) or t.response_us < 0 or t.miss != (t.response_us > deadline)
                       for t in run.trials)):
            raise GateError(f'{run.path.name}: invalid trial data or miss counts')
        evidence_path = folder / f'fidelity-{run.path.name}.json'
        try:
            raw = evidence_path.read_bytes()
            if len(raw) > 128 * 1024 * 1024:
                raise ValueError('fidelity evidence exceeds size limit')
            evidence = read_json(raw)
            if (not isinstance(evidence, dict) or type(evidence.get('version')) is not int or evidence['version'] != 1
                    or evidence.get('scenario_id') != scenario_id or evidence.get('plan_sha256') != digest
                    or evidence.get('run_id') != run_id or evidence.get('arm') != expected_arm
                    or evidence.get('config_sha256') != arm_configs[expected_arm]
                    or evidence.get('execution_kind') != 'private-stand-in'
                    or not isinstance(evidence.get('trials'), list)
                    or len(evidence['trials']) != len(run.trials)):
                raise ValueError('identity or trial count differs')
            for expected, observed in zip(run.trials, evidence['trials']):
                if (not isinstance(observed, dict) or type(observed.get('trial')) is not int
                        or observed['trial'] != expected.trial or not isinstance(observed.get('observations'), list)):
                    raise ValueError('invalid fidelity trial')
                rows = observed['observations']
                target_rows = [row for row in rows if isinstance(row, dict)
                               and tuple(row.get(field) for field in fields) == target_key]
                if len(target_rows) != 1 or type(target_rows[0].get('duration_ns')) is not int:
                    raise ValueError(f'missing deadline observation on trial {expected.trial}')
                observed_ns = target_rows[0]['duration_ns']
                measured_ns = expected.response_us * 1000
                if abs(observed_ns - measured_ns) > 50 + math.ceil(1_000_000_000 / frequency):
                    raise ValueError(f'deadline observation differs on trial {expected.trial}')
                trial_operations = [dict(op, duration_ns=observed_ns) if op is matching[0] else op
                                    for op in operations]
                comparison = compare_observations(dict(plan, operations=trial_operations), rows, tolerance_ns=tolerance)
                if comparison.problems or comparison.matched != comparison.expected:
                    raise ValueError(f'fidelity failed on trial {expected.trial}')
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise GateError(f'{run.path.name}: invalid fidelity evidence: {exc}') from exc

    frequencies = {run.meta['cycles_per_sec'] for run in runs}
    if len(frequencies) != 1:
        raise GateError('scenario runs use different clock frequencies')
    timing, timing_problem = _replay_timing(folder, runs)
    smoke_pass = smoke_v.misses < smoke_b.misses
    n_b, n_v = full_b.trials, full_v.trials
    base_rate = full_b.misses / n_b
    _, upper = wilson_interval(full_v.misses, n_v)
    change, low, high = newcombe_diff_interval(full_b.misses, n_b, full_v.misses, n_v)
    reproduced = n_b >= 1000 and base_rate >= FIDELITY_TARGET
    full_pass = reproduced and n_v >= 1000 and upper <= FIX_MISS_RATE_UPPER95_MAX and high < 0
    solo_pass = solo_v.misses <= SOLO_MAX_MISSES
    sources = sorted({run.source for run in runs if run.source != 'qnx-target'})
    validity_reason = timing_problem or ('Non-QNX source: ' + ', '.join(sources) if sources
                                          else 'Private stand-in equivalence to the application is unverified')
    stages = [
        _stage('Validity', validity_reason, passed=False),
        _stage('Smoke', 'Replays per arm', order['smoke'], smoke_b, smoke_v, smoke_pass),
        _stage('Full', 'Interleaved replays per arm', n_v, full_b, full_v, full_pass,
               baseline_rate=base_rate, variant_rate_high95=upper, miss_rate_change=change,
               miss_rate_change_95=[low, high]),
        _stage('Solo', 'Variant replays alone', order['solo'], None, solo_v, solo_pass),
    ]
    verdict, reason = Verdict.UNCONFIRMED, validity_reason
    gate = {'kind': 'scenario-gate', 'version': 1, 'scenario_id': scenario_id, 'plan_sha256': digest,
            'deadline_operation': target, 'arm_config_sha256': dict(arm_configs),
            'execution_kind': 'private-stand-in', 'baseline': baseline, 'variant': variant, 'deadline_us': deadline,
            'source': sources[0] if sources else 'qnx-target', 'stages': stages,
            'verdict': verdict.value, 'reason': reason, 'replay_timing': timing,
            'thresholds': {'baseline_reproduced_min': FIDELITY_TARGET,
                           'fix_miss_rate_upper95_max': FIX_MISS_RATE_UPPER95_MAX,
                           'min_trials_per_arm': 1000, 'solo_max_misses': SOLO_MAX_MISSES,
                           'max_wake_late_us': MAX_WAKE_LATE_US, 'fidelity_tolerance_ns': tolerance}}
    return {'gate': gate, 'full_baseline': full_b, 'full_variant': full_v, 'variant': variant,
            'run_ids': sorted(run_ids)}



def check_scenario(result: dict, gate_file: str | Path) -> list[str]:
    """Compare a stored scenario gate against a fresh evidence recomputation."""
    from .recording import _reject_constant, _unique_object

    try:
        path = Path(gate_file)
        if path.stat().st_size > 1024 * 1024:
            raise ValueError('stored scenario gate exceeds size limit')
        stored = json.loads(path.read_bytes(), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (OSError, ValueError) as exc:
        raise GateError(f'invalid stored scenario gate: {exc}') from exc
    actual = result['gate']
    if not isinstance(stored, dict):
        return ['stored scenario gate must be an object']
    return [f'{key} differs from recomputed evidence' for key in sorted(set(stored) | set(actual))
            if key not in stored or key not in actual or stored[key] != actual[key]]

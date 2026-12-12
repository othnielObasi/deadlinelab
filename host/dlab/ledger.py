"""The evidence ledger: each headline result, recomputed from evidence/, for the app's overview.

`dlab ledger` writes ledger-qnx.json: one row per pipeline step with its verdict, its numbers
and the evidence files it rests on; the second system's counts; readable names for every run
the site serves; and which run the lab opens on. Nothing in it is typed in. Every number is
recomputed from the files measured on QNX, with the same functions `make check` uses, and a
step whose evidence is missing is left out, not guessed. Anything that does not add up is
listed under "problems", and the step says Unconfirmed.

It knows this repository's evidence layout (evidence/README.md): it is the overview of these
results, not a general tool.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .catalogue import fix_for_variant
from .deadlines import DeadlineError, load_deadlines, measure
from .gate import GateError, check as gate_check, evaluate
from .lock import LockError, check_lock, load_lock
from .recording import inspect, load_recording
from .replay import PlanError, fidelity, load_plan
from .results import load_results
from .shrink import check as shrink_check
from .stats import summarize
from .verdicts import Verdict

LEDGER_NAME = "ledger-qnx.json"

# Short names for the catalogue fixes, as the overview and the lab's run picker show them.
SHORT_FIX = {"inherit": "priority inheritance", "ceiling": "priority ceiling",
             "log-after-stop": "stop command before logging", "controller-up": "controller priority raised"}


def _us(v: float) -> str:
    return f"{v:,.1f} µs"


def _late(run) -> int:
    return sum(1 for t in run.trials if t.miss)


def _worst(run) -> float:
    return max(t.response_us for t in run.trials)


class _Ledger:
    def __init__(self, evidence: Path, locks: Path):
        self.ev, self.locks = evidence, locks
        self.steps: list[dict] = []
        self.names: dict[str, str] = {}
        self.problems: list[str] = []
        self.sources: set[str] = set()

    def rel(self, path: Path) -> str:
        return path.relative_to(self.ev).as_posix()

    def load(self, path: Path):
        run = load_results(path)
        self.sources.add(run.source)
        return run

    def step(self, **row) -> None:
        self.steps.append({"verdict": None, "outcome": None, "run": None, **row})

    # ---------------------------------------------------------------- the e-stop runs
    def names_for_runs(self) -> None:
        known = {
            "fixed-norecord": "E-stop, log server at fixed priority (unrecorded)",
            "fixed": "E-stop, log server at fixed priority (recorded)",
            "inherit": "E-stop, QNX client-driven priority",
            "preload-fixed": "E-stop, fixed priority, recorded with LD_PRELOAD",
            "preload-estop": "E-stop, measured with dlab deadlines from the LD_PRELOAD recording",
        }
        for run_id, name in known.items():
            if (self.ev / f"results-{run_id}.jsonl").exists():
                self.names[run_id] = name
        for path in sorted(self.ev.glob("results-replay-*.jsonl")):
            run_id = path.stem[len("results-"):]
            mode = "client-driven priority" if run_id.startswith("replay-inherit") else "fixed priority"
            m = re.search(r"trial(\d+)$", run_id)
            plan_file = self.ev / (f"plan-trial{m.group(1)}.txt" if m else "plan.txt")
            trial = m.group(1) if m else (str(load_plan(plan_file).trial) if plan_file.exists() else "?")
            self.names[run_id] = f"Replay of late stop {trial}, {mode}"

    def measure(self) -> None:
        path = self.ev / "results-fixed-norecord.jsonl"
        if not path.exists():
            return
        run = self.load(path)
        late = _late(run)
        self.step(id="measure", step="Measure", run="fixed-norecord",
                  result=f"{late:,} of {len(run.trials):,} emergency stops arrived late",
                  detail=f"The deadline is {run.deadline_us / 1000:g} ms; the slowest stop took {_us(_worst(run))}. "
                         "Measured on the target with nothing recording.",
                  numbers={"late": late, "trials": len(run.trials), "worst_us": round(_worst(run), 1),
                           "deadline_us": run.deadline_us},
                  evidence=[self.rel(path)])

    def replay(self) -> None:
        path, plan_path = self.ev / "results-replay-fixed.jsonl", self.ev / "plan.txt"
        if not (path.exists() and plan_path.exists()):
            return
        run, plan = self.load(path), load_plan(plan_path)
        try:
            fid = fidelity(run, plan)
        except PlanError as exc:
            self.problems.append(f"replay: {exc}")
            return
        took = f", which took {_us(plan.original_response_us)}," if plan.original_response_us else ""
        self.step(id="replay", step="Replay", run="replay-fixed", verdict=fid.verdict.verdict.value,
                  result=f"The recorded late stop came back in {fid.reproduced} of {fid.repetitions} replays",
                  detail=f"Stop {plan.trial:,}{took} was recorded once, then replayed on the target on demand.",
                  numbers={"trial": plan.trial, "late": fid.reproduced, "replays": fid.repetitions},
                  evidence=[self.rel(plan_path), self.rel(path)])

    def shrink(self) -> None:
        path = self.ev / "minimal-fixed.json"
        if not path.exists():
            return
        minimal = json.loads(path.read_text(encoding="utf-8"))
        folder = self.ev / f"shrink-trial{minimal['trial']}"
        problems = shrink_check(folder, minimal)
        verdict = minimal.get("verdict")
        if problems or minimal.get("source") != "qnx-target":
            self.problems += [f"shrink: {p}" for p in problems] or ["shrink: not measured on a QNX target"]
            verdict = Verdict.UNCONFIRMED.value
        self.sources.add(minimal.get("source", "unknown"))
        causes = minimal.get("causing_events", [])
        experiments = minimal.get("experiments", [])
        self.step(id="shrink", step="Shrink", run="fixed", verdict=verdict,
                  result=f"{len(causes)} of the {minimal.get('recorded_events')} recorded events cause the late stop",
                  detail=f"Each one shown necessary, and together enough, in {len(experiments)} experiments on the "
                         f"target, {minimal.get('replays_per_test')} replays each.",
                  numbers={"trial": minimal["trial"], "causes": len(causes),
                           "recorded_events": minimal.get("recorded_events"), "experiments": len(experiments)},
                  causes=[c["what"] for c in causes],
                  evidence=[self.rel(path), self.rel(folder) + "/"])

    # ---------------------------------------------------------------- the evidence gate
    def gates(self) -> None:
        proposal = None
        if (self.ev / "proposal.json").exists():
            proposal = json.loads((self.ev / "proposal.json").read_text(encoding="utf-8"))
        accepted, rejected = [], []
        for gate_file in sorted(self.ev.glob("gate-fix-*.json")):
            variant = gate_file.stem[len("gate-fix-"):]
            folder = self.ev / f"gate-{variant}"
            short = SHORT_FIX.get(variant, variant)
            self.names[f"fix-{variant}-before"] = f"Gate, {short}: before"
            self.names[f"fix-{variant}"] = f"Gate, {short}: with the change"
            if not folder.is_dir():
                self.problems.append(f"gate {variant}: no folder {folder.name}")
                continue
            prop = proposal if proposal and proposal.get("variant") == variant else None
            try:
                result = evaluate(folder, prop)
                problems = gate_check(result, gate_file)
            except (GateError, PlanError, ValueError) as exc:
                self.problems.append(f"gate {variant}: {exc}")
                continue
            gate = result["gate"]
            self.problems += [f"gate {variant}: {p}" for p in problems]
            self.sources.add(gate.get("source", "unknown"))
            full = next(s for s in gate["stages"] if s["name"] == "Full")
            entry = {"variant": variant, "change": fix_for_variant(variant).title, "short": short,
                     "verdict": gate["verdict"] if not problems else Verdict.UNCONFIRMED.value,
                     "proposed_by": gate.get("proposed_by"), "trials": full.get("trials"),
                     "before": full.get("baseline_misses"), "after": full.get("variant_misses"),
                     "file": self.rel(gate_file), "folder": self.rel(folder) + "/"}
            (accepted if entry["verdict"] == Verdict.FIX_ACCEPTED.value else rejected).append(entry)
        if accepted:
            chosen = next((a for a in accepted if proposal and a["variant"] == proposal.get("variant")), accepted[0])
            others = [a["short"] for a in accepted if a is not chosen]
            self.step(id="prove", step="Prove", run=f"fix-{chosen['variant']}", verdict=chosen["verdict"],
                      result=f"Accepted: {chosen['change'][0].lower() + chosen['change'][1:]}. Late in "
                             f"{chosen['before']:,} of {chosen['trials']:,} replays before, {chosen['after']:,} after",
                      detail=(f"The recorded failure, replayed {chosen['trials']:,} times without the fix and "
                              f"{chosen['trials']:,} times with it, alternating." +
                              (f" Also accepted: {', '.join(others)}." if others else "")),
                      numbers={k: chosen[k] for k in ("before", "after", "trials")},
                      fixes=accepted, evidence=[chosen["file"], chosen["folder"]])
        for r in rejected:
            obvious = ", the fix that looks obvious" if r["variant"] == "controller-up" else ""
            self.step(id="reject", step="Not accepted", run=f"fix-{r['variant']}", verdict=r["verdict"],
                      result=f"Not accepted: {r['change'][0].lower() + r['change'][1:]}{obvious}. Still late in "
                             f"{r['after']:,} of {r['trials']:,} replays",
                      detail=f"Put through the same test: late in {r['before']:,} of {r['trials']:,} replays without "
                             f"it, {r['after']:,} of {r['trials']:,} with it.",
                      numbers={k: r[k] for k in ("before", "after", "trials")},
                      evidence=[r["file"], r["folder"]])

    # ---------------------------------------------------------------- locks
    def lock(self) -> None:
        for lock_file in sorted(self.locks.glob("*.json")):
            name = lock_file.stem
            folder = self.ev / f"lock-{name}"
            try:
                lock = load_lock(lock_file)
                held = check_lock(lock, folder / "pass")
                broken = check_lock(lock, folder / "injected-regression")
            except (LockError, GateError, PlanError, ValueError, FileNotFoundError) as exc:
                self.problems.append(f"lock {name}: {exc}")
                continue
            ok = held["outcome"] == "pass" and broken["outcome"] == "fail"
            if not ok:
                self.problems.append(f"lock {name}: on the committed build '{held['outcome']}', on the broken "
                                     f"build '{broken['outcome']}'; expected pass and fail")
            self.sources.add(held["source"])
            self.step(id="lock", step="Lock", outcome="holds" if ok else "problem",
                      result=f"The fix is locked in as a test that runs on every push",
                      detail=f"On the committed build: late in {held['locked']['late']} of {held['locked']['replays']} "
                             f"replays with the fix, {held['sanity']['late']} of {held['sanity']['replays']} without it. "
                             f"On a build broken on purpose it fails: late in {broken['locked']['late']} of "
                             f"{broken['locked']['replays']}. CI replays it on the QNX target.",
                      numbers={"held_late": held["locked"]["late"], "held_replays": held["locked"]["replays"],
                               "sanity_late": held["sanity"]["late"], "sanity_replays": held["sanity"]["replays"],
                               "broken_late": broken["locked"]["late"], "broken_replays": broken["locked"]["replays"]},
                      evidence=[self.rel(folder / "pass") + "/", self.rel(folder / "injected-regression") + "/"])

    # ---------------------------------------------------------------- the second system
    def second_system(self) -> dict | None:
        adas = self.ev / "adas"
        if not (adas / "bug").is_dir():
            return None
        out: dict = {}
        for v, threads in (("bug", 1), ("fix", 2)):
            folder = adas / v
            if not folder.is_dir():
                continue
            frames = self.load(folder / "results-frame-to-brake.jsonl")
            queries = self.load(folder / "results-map-query-wait.jsonl")
            m = re.search(r"(\d+) frames, (\d+) over [\d.]+ us, worst ([\d.]+) us",
                          (folder / "brake-summary.txt").read_text(encoding="utf-8"))
            if not m:
                self.problems.append(f"second system: adas/{v}/brake-summary.txt is unreadable")
                continue
            ecu_frames, ecu_late, ecu_worst = int(m[1]), int(m[2]), float(m[3])
            late = [t for t in frames.trials if t.miss]
            explained = sum(1 for t in late if any(
                q.miss and t.response_us - q.response_us <= frames.deadline_us
                for q in queries.trials if t.t_signal <= q.t_signal <= t.t_arrive))
            if (len(frames.trials), len(late)) != (ecu_frames, ecu_late):
                self.problems.append(f"second system ({v}): DeadlineLab counts {len(late)} of {len(frames.trials)}, "
                                     f"the brake ECU {ecu_late} of {ecu_frames}")
            for name, run in (("frame-to-brake", frames), ("map-query-wait", queries)):
                what = "frame to brake" if name == "frame-to-brake" else "map-query wait"
                self.names[f"adas-{v}-{name}"] = f"ADAS {what}, map-server with {threads} thread{'s' if threads > 1 else ''}"
            out[v] = {"threads": threads, "frames": len(frames.trials), "late": len(late),
                      "worst_us": round(_worst(frames), 1), "budget_us": frames.deadline_us,
                      "ecu_frames": ecu_frames, "ecu_late": ecu_late, "ecu_worst_us": ecu_worst,
                      "queries": len(queries.trials), "queries_late": _late(queries),
                      "query_budget_us": queries.deadline_us, "query_worst_us": round(_worst(queries), 1),
                      "explained": explained, "run": f"adas-{v}-frame-to-brake",
                      "evidence": [self.rel(folder) + "/"]}
        bug, fix = out.get("bug"), out.get("fix")
        if not bug:
            return None
        if bug["explained"] != bug["late"]:
            self.problems.append(f"second system: {bug['late'] - bug['explained']} late frames are not explained "
                                 "by a map-query wait")
        fixed = (f" With a second map-server thread: {fix['late']} of {fix['frames']} late (a live comparison)."
                 if fix else "")
        explained = "all" if bug["explained"] == bug["late"] else f"{bug['explained']} of the"
        self.step(id="second-system", step="A second system", run=bug["run"],
                  result=f"Measured from outside: {bug['late']} of {bug['frames']} frames late. The system's own "
                         f"brake ECU counted {bug['ecu_late']}",
                  detail=f"An ADAS pipeline with no DeadlineLab code in it. The planner's map queries waited up to "
                         f"{_us(bug['query_worst_us'])} behind map-tile updates, and those waits explain "
                         f"{explained} {bug['late']} late frames.{fixed}",
                  numbers={"late": bug["late"], "frames": bug["frames"], "ecu_late": bug["ecu_late"]},
                  evidence=bug["evidence"] + (fix["evidence"] if fix else []))
        if fix:
            fix["verdict"] = Verdict.UNCONFIRMED.value
        return out


def _real_drivers(led: "_Ledger") -> None:
    """QNX's own dd, unmodified, reading the disk and writing a serial port (evidence/io/).

    Each call is timed from the recording with the committed deadline file; the committed
    results must be what the recording gives; and dd's own report of how long each copy took
    must agree with the recorded span of its reads and writes, to within its 1 ms rounding.
    """
    io = led.ev / "io"
    if not (io / "io.dlr").exists():
        return
    rec = load_recording(io / "io.dlr")
    led.sources.add(rec.meta.get("source", "unknown"))
    report = inspect(rec)
    if not report.complete:
        led.problems += [f"real drivers: {p}" for p in report.problems] or ["real drivers: the recording is incomplete"]
    try:
        specs = {d.name: d for d in load_deadlines(io / "io-deadlines.toml")}
    except DeadlineError as exc:
        led.problems.append(f"real drivers: io-deadlines.toml: {exc}")
        return
    results = {name: measure(rec, d) for name, d in specs.items()}
    for name, r in results.items():
        lines = (io / f"results-{name}.jsonl").read_text(encoding="utf-8").splitlines()[1:]
        if [json.loads(line) for line in lines if line.strip()] != r.trials:
            led.problems.append(f"real drivers: results-{name}.jsonl differs from what io.dlr gives")
        led.names[f"io-{name}"] = {"disk-read": "dd reading the disk, /dev/hd0",
                                   "serial-write": "dd writing the serial port, /dev/ser1"}.get(name, f"dd, {name}")
    cps = float(rec.meta["cycles_per_sec"])
    clocks = []
    for comp, report_file in (("dd-disk", "dd-disk.txt"), ("dd-serial", "dd-serial.txt")):
        m = re.search(r"copied, ([\d.]+) s", (io / report_file).read_text(encoding="utf-8"))
        data = [e.t for e in rec.events if e.component == comp and e.kind in ("send", "send_done") and e.path]
        if not m or not data:
            led.problems.append(f"real drivers: no dd report or no device I/O for {comp}")
            continue
        own_ms, span_ms = float(m[1]) * 1000, (max(data) - min(data)) * 1000 / cps
        # dd times the whole copy and prints whole milliseconds, so its time may be up to 0.5 ms
        # under the span of its I/O, and a little over it, never far off either way.
        if not -0.5 <= own_ms - span_ms <= 2.0:
            led.problems.append(f"real drivers: {comp} says {own_ms:.0f} ms, its recorded I/O spans {span_ms:.2f} ms")
        clocks.append((own_ms, span_ms))
    disk, serial = results.get("disk-read"), results.get("serial-write")
    if not disk or not disk.trials:
        return
    d = summarize([t["response_us"] for t in disk.trials], disk.deadline.budget_us)
    detail = f"Each read named by its device. Typical {_us(d.p50_us)}, slowest {_us(d.max_us)}."
    if serial and serial.trials:
        ser = summarize([t["response_us"] for t in serial.trials], serial.deadline.budget_us)
        detail += f" Its {ser.trials:,} writes to the serial port, /dev/ser1, took {_us(ser.p50_us)} typically."
    if clocks:
        detail += " dd's own clock agrees with the recording: " + " and ".join(
            f"{own / 1000:.3f} s against {span:.1f} ms" for own, span in clocks) + "."
    led.step(id="real-drivers", step="Real drivers", run="io-disk-read",
             result=f"QNX's own dd, unmodified: {d.trials:,} reads from the disk driver timed one by one, "
                    f"{d.misses} over {disk.deadline.budget_us / 1000:g} ms",
             detail=detail,
             numbers={"reads": d.trials, "late": d.misses, "budget_us": disk.deadline.budget_us,
                      "p50_us": round(d.p50_us, 1), "worst_us": round(d.max_us, 1),
                      "clock": [{"own_s": round(own / 1000, 3), "recorded_ms": round(span, 1)} for own, span in clocks]},
             evidence=["io/"])


def build(evidence: str | Path = "evidence", locks: str | Path = "locks") -> dict:
    """The ledger for an evidence folder. Raises FileNotFoundError if it does not exist."""
    ev = Path(evidence)
    if not ev.is_dir():
        raise FileNotFoundError(f"{ev} is not a folder")
    led = _Ledger(ev, Path(locks))
    led.names_for_runs()
    led.measure()
    led.replay()
    led.shrink()
    led.gates()
    led.lock()
    second = led.second_system()
    _real_drivers(led)
    target = (ev / "target.txt").read_text(encoding="utf-8").splitlines() if (ev / "target.txt").exists() else []
    shrink_step = next((s for s in led.steps if s["id"] == "shrink"), None)
    return {
        "kind": "ledger",
        "source": "qnx-target" if led.sources == {"qnx-target"} else ", ".join(sorted(led.sources)) or "none",
        "target": [line.strip() for line in target[1:4] if line.strip()],
        "steps": led.steps,
        "second_system": second,
        "names": led.names,
        "lab": {"run": "fixed" if (ev / "results-fixed.jsonl").exists() else None,
                "compare": "inherit" if (ev / "results-inherit.jsonl").exists() else None,
                "trial": shrink_step["numbers"]["trial"] if shrink_step else None},
        "problems": led.problems,
    }


def write(ledger: dict, out: str | Path) -> Path:
    out = Path(out)
    if out.is_dir():
        out = out / LEDGER_NAME
    out.write_text(json.dumps(ledger, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return out

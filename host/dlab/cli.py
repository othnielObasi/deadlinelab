"""`dlab` command line.

Phase 1 commands:
  dlab doctor  [--target IP]                     check the environment
  dlab analyze RESULTS [--faults FAULTS]         summarise one run
  dlab compare BASELINE VARIANT                  compare two live runs
  dlab serve   [--dir runs] [--port 8765]        dashboard with live run files

Phase 2 commands:
  dlab replay-plan RESULTS --faults FAULTS       plan to replay one late stop
  dlab fidelity REPLAY_RESULTS --plan PLAN       did the replays reproduce it?
  dlab inspect-recording RECORDING               drops, gaps and event counts

Phase 3 commands:
  dlab propose RESULTS --recording R --plan P    AI diagnostician: which catalogue fix to test
  dlab gate GATE_FOLDER [--proposal P]           evidence gate: accept a fix only on replays
  dlab shrink --plan P --recording R --run CMD   cut a late stop down to its causes and margins
  dlab lock GATE_FILE --folder GATE_FOLDER       turn an accepted fix into a regression test
  dlab lock-check CHECK_FOLDER --lock LOCK       does the locked fix still hold on this build?

Every command writes an event log to runs/<id>.jsonl and supports --json.
Only an explicit `dlab live-follow` SSH connection or `dlab propose` (without --no-ai or --dry-run) makes an outbound network request.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .correlate import correlate
from .doctor import format_checks, run_checks
from .events import EventLog
from .results import ResultFormatError, load_faults, load_results
from .stats import MIN_TRIALS_FOR_CLAIMS, compare, summarize
from .verdicts import LabelledResult, Verdict


def _fmt_rate(rate: float, low: float, high: float) -> str:
    return f"{rate:.3%}  (95% CI {low:.3%} to {high:.3%})"


def _source_warning(source: str) -> str | None:
    if source != "qnx-target":
        return (
            f"WARNING: source is '{source}', not 'qnx-target'. "
            "These numbers were not measured on QNX and must not be reported as results."
        )
    return None


def cmd_doctor(args: argparse.Namespace) -> int:
    log = EventLog("doctor")
    results = run_checks(args.target)
    log.emit("doctor_checks", checks=[c.__dict__ for c in results])
    if args.json:
        print(json.dumps([c.__dict__ for c in results], indent=2))
    else:
        print(format_checks(results))
    return 0 if all(c.ok or not c.required for c in results) else 1


def cmd_analyze(args: argparse.Namespace) -> int:
    log = EventLog("analyze")
    run = load_results(args.results)
    summary = summarize([t.response_us for t in run.trials], run.deadline_us)
    report: dict = {"label": run.label, "source": run.source, "deadline_us": run.deadline_us,
                    "summary": summary.to_dict(), "unanswered": int(run.meta.get("unanswered") or 0)}

    if args.faults:
        faults = load_faults(args.faults)
        fault_cps = faults.meta.get("cycles_per_sec")
        if fault_cps and run.meta.get("cycles_per_sec") and float(fault_cps) != float(run.meta["cycles_per_sec"]):
            print(f"error: {args.faults} was written with a different clock rate than {args.results}; "
                  "are they from the same run on the same target?", file=sys.stderr)
            return 2
        corr = correlate(run, faults)
        report["correlation"] = corr.to_dict()

    log.emit("analysis", input=str(run.path), report=report)

    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    warn = _source_warning(run.source)
    if warn:
        print(warn)
    print(f"Run: {run.label}   deadline {run.deadline_us:.0f} us   source {run.source}")
    print(f"  trials       {summary.trials}")
    print(f"  misses       {summary.misses}")
    print(f"  miss rate    {_fmt_rate(summary.miss_rate, summary.miss_rate_low95, summary.miss_rate_high95)}")
    print(f"  p50 / p99    {summary.p50_us:.1f} / {summary.p99_us:.1f} us")
    print(f"  max          {summary.max_us:.1f} us")
    if not summary.enough_trials:
        print(f"  note         fewer than {MIN_TRIALS_FOR_CLAIMS} trials: treat as exploratory")
    unanswered = int(run.meta.get("unanswered") or 0)
    if unanswered:
        print(f"  unanswered   {unanswered} starts never got a response at all: these are misses too, "
              "but have no time, so they are not in the numbers above")
    if "correlation" in report:
        c = report["correlation"]
        print("  interference overlap (co-occurrence, not proof of cause):")
        print(f"    missed trials overlapping a fault action   "
              f"{c['misses_with_overlap']}/{c['misses']} ({c['miss_overlap_share']:.0%})")
        print(f"    on-time trials overlapping a fault action  "
              f"{c['on_time_with_overlap']}/{c['on_time_trials']} ({c['on_time_overlap_share']:.1%})")
    print(f"Event log: {log.path}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    log = EventLog("compare")
    base = load_results(args.baseline)
    var = load_results(args.variant)
    if base.deadline_us != var.deadline_us:
        print("error: the two runs use different deadlines; compare like with like.", file=sys.stderr)
        return 2

    comp = compare([t.response_us for t in base.trials], [t.response_us for t in var.trials],
                   base.deadline_us)
    labelled = LabelledResult(Verdict.UNCONFIRMED, comparison_reason(base.label, var.label))
    report = {"baseline": base.label, "variant": var.label, "comparison": comp.to_dict(),
              **labelled.to_dict()}
    log.emit("comparison", baseline=str(base.path), variant=str(var.path), report=report)

    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    for warn in {_source_warning(base.source), _source_warning(var.source)} - {None}:
        print(warn)
    b, v = comp.baseline, comp.variant
    print(f"Compare: {base.label} (baseline) vs {var.label} (variant), deadline {base.deadline_us:.0f} us")
    print(f"  {'':12}{'baseline':>22}{'variant':>22}")
    print(f"  {'trials':12}{b.trials:>22}{v.trials:>22}")
    print(f"  {'misses':12}{b.misses:>22}{v.misses:>22}")
    print(f"  {'miss rate':12}{b.miss_rate:>22.3%}{v.miss_rate:>22.3%}")
    print(f"  {'p99 us':12}{b.p99_us:>22.1f}{v.p99_us:>22.1f}")
    print(f"  {'max us':12}{b.max_us:>22.1f}{v.max_us:>22.1f}")
    print(f"  miss-rate change {comp.miss_rate_diff:+.3%} "
          f"(95% CI {comp.miss_rate_diff_low95:+.3%} to {comp.miss_rate_diff_high95:+.3%})")
    print(f"  latency distributions differ: Mann-Whitney p = {comp.mann_whitney_p:.3g}")
    print(f"Verdict: {labelled.verdict.value}. {labelled.reason}")
    print(f"Event log: {log.path}")
    return 0


def comparison_reason(label_a: str, label_b: str) -> str:
    """Why a two-run comparison is Unconfirmed, in words true for these runs."""
    replays = [label.startswith("replay-") for label in (label_a, label_b)]
    if all(replays):
        return ("Both runs replay the same recorded failure, but a verdict also needs the evidence gate's "
                "interleaved runs and solo confirmation (Phase 3).")
    if any(replays):
        return "One run is a replay and the other a live run, so they are not like for like."
    return ("Live runs, not replays of the same failure: conditions are similar but not identical. "
            "A controlled verdict needs replay.")


def cmd_replay_plan(args: argparse.Namespace) -> int:
    from pathlib import Path

    from .replay import PlanError, build_plan

    log = EventLog("replay-plan")
    run = load_results(args.results)
    faults = load_faults(args.faults) if args.faults else None
    try:
        plan = build_plan(run, faults, trial=args.trial, repeat=args.repeat,
                          spacing_us=args.spacing_us, context_us=args.context_us)
    except PlanError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    Path(args.out).write_text(plan.to_text())
    log.emit("replay_plan", results=str(run.path), trial=plan.trial, bursts=len(plan.bursts), out=args.out)
    late = plan.original_response_us - plan.deadline_us
    print(f"Plan for trial {plan.trial} of {plan.source}: recorded response {plan.original_response_us:.1f} us "
          f"({'%.1f us late' % late if late > 0 else 'on time'}).")
    print(f"  {len(plan.bursts)} interference burst(s) overlapped it; {plan.repeat} repetitions, {plan.spacing_us} us apart.")
    if faults is None:
        print("  warning: no --faults file, so the plan has no interference and will probably not reproduce the miss.")
    elif not plan.bursts:
        print("  warning: no recorded interference overlapped this stop; something else made it late.")
    if late <= 0:
        print("  warning: this stop met its deadline, so there is no failure to reproduce.")
    print(f"Wrote {args.out}. On the target: sh replay-estop.sh {Path(args.out).name} fixed")
    return 0


def cmd_fidelity(args: argparse.Namespace) -> int:
    from .replay import PlanError, fidelity, load_plan

    log = EventLog("fidelity")
    replay = load_results(args.results)
    try:
        plan = load_plan(args.plan) if args.plan else None
        fid = fidelity(replay, plan)
    except PlanError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    log.emit("fidelity", results=str(replay.path), report=fid.to_dict())
    if args.json:
        print(json.dumps(fid.to_dict(), indent=2))
        return 0
    warn = _source_warning(replay.source)
    if warn:
        print(warn)
    print(f"Replay fidelity for {replay.label}: {fid.reproduced} of {fid.repetitions} replays missed the deadline again")
    print(f"  rate {_fmt_rate(fid.rate, fid.low95, fid.high95)}")
    print(f"Verdict: {fid.verdict.verdict.value}. {fid.verdict.reason}")
    print(f"Event log: {log.path}")
    return 0


def cmd_offline_plan(args: argparse.Namespace) -> int:
    from .recording import load_recording
    from .replay_plan import build_plan
    try:
        plan = build_plan(load_recording(args.recording), set(args.allow_name), set(args.allow_policy))
    except ValueError as exc:
        print(f"Plan rejected: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(plan, indent=2))
    return 0


def cmd_offline_fidelity(args: argparse.Namespace) -> int:
    from .fidelity import compare_observations
    from .recording import _reject_constant, _unique_object

    def read_json(path):
        return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)

    observations = read_json(args.observations)
    if not isinstance(observations, list):
        raise ValueError("observations must be a JSON array")
    comparison = compare_observations(read_json(args.plan), observations, tolerance_ns=args.tolerance_ns)
    complete = comparison.matched == comparison.expected and not comparison.problems
    print(json.dumps({
        "kind": "offline-fidelity",
        "complete": complete,
        "expected": comparison.expected,
        "matched": comparison.matched,
        "problems": comparison.problems,
    }, indent=2))
    return 0 if complete else 1


def cmd_isolated_replay(args: argparse.Namespace) -> int:
    from .isolated_replay import run_isolated_replay
    from .recording import _reject_constant, _unique_object
    from .stand_in_replay import run_stand_in_replay

    def read_json(path):
        limit = 512 * 1024
        with Path(path).open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("isolated replay input exceeds 512 KiB")
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)

    if args.stand_ins is not None:
        if not args.authorize_private_stand_ins:
            raise ValueError("configured replay requires --authorize-private-stand-ins")
        comparison, observations = run_stand_in_replay(read_json(args.plan), config=read_json(args.stand_ins),
                                                       executor=args.executor, tolerance_ns=args.tolerance_ns)
        kind = "private-stand-in-fidelity"
    else:
        if not args.authorize_private_echo:
            raise ValueError("isolated replay requires --authorize-private-echo")
        comparison, observations = run_isolated_replay(read_json(args.plan), destination=args.echo_destination,
                                                       executor=args.executor, tolerance_ns=args.tolerance_ns)
        kind = "private-echo-fidelity"
    complete = comparison.matched == comparison.expected and not comparison.problems
    print(json.dumps({
        "kind": kind,
        "complete": complete,
        "expected": comparison.expected,
        "matched": comparison.matched,
        "problems": comparison.problems,
        "observations": observations,
    }, indent=2))
    return 0 if complete else 1


def cmd_reduce_private(args: argparse.Namespace) -> int:
    from .recording import _reject_constant, _unique_object
    from .replay_experiment import reduce_stand_in_replay

    if not args.authorize_private_stand_ins:
        raise ValueError("private reduction requires --authorize-private-stand-ins")

    def read_json(path):
        with Path(path).open("rb") as stream:
            data = stream.read(512 * 1024 + 1)
        if len(data) > 512 * 1024:
            raise ValueError("private reduction input exceeds 512 KiB")
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)

    report = reduce_stand_in_replay(read_json(args.plan), read_json(args.stand_ins), read_json(args.dependencies),
                                    target=args.target, deadline_ns=args.deadline_ns, executor=args.executor,
                                    tolerance_ns=args.tolerance_ns, repeats=args.repeats, budget=args.budget)
    print(json.dumps(report, indent=2))
    return 0 if report["complete"] else 1


def _read_scenario_json(path):
    from .recording import _reject_constant, _unique_object

    with Path(path).open("rb") as stream:
        data = stream.read(512 * 1024 + 1)
    if len(data) > 512 * 1024:
        raise ValueError("scenario file exceeds 512 KiB")
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def cmd_application_equivalence(args: argparse.Namespace) -> int:
    from .application_equivalence import compare_application_equivalence
    from .recording import _reject_constant, _unique_object

    def read_evidence(path):
        with Path(path).open("rb") as stream:
            data = stream.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("equivalence evidence exceeds 16 MiB")
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)

    result = compare_application_equivalence(read_evidence(args.spec), read_evidence(args.application),
                                             read_evidence(args.stand_in))
    output = json.dumps(result, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(output, encoding="utf-8")
    print(output, end="")
    return 0 if result["matched_all_cases"] else 1


def cmd_scenario_collect(args: argparse.Namespace) -> int:
    from .scenario_collect import collect_scenario_experiment

    scenario = _read_scenario_json(args.scenario)
    if not isinstance(scenario, dict) or not isinstance(scenario.get("baseline"), str) or not isinstance(scenario.get("variant"), str):
        raise ValueError("scenario must identify baseline and variant")
    configs = {scenario["baseline"]: args.baseline_config, scenario["variant"]: args.variant_config}
    folder = collect_scenario_experiment(
        args.plan, configs, scenario, executor=args.executor, out_dir=args.out_dir,
        authorize_private_stand_ins=args.authorize_private_stand_ins,
        smoke=args.smoke, blocks=args.blocks, per_block=args.per_block, solo=args.solo,
    )
    print(json.dumps({"kind": "private-stand-in-experiment", "folder": str(folder), "complete": True}))
    return 0


def cmd_scenario_gate(args: argparse.Namespace) -> int:
    from .gate import check_scenario, evaluate_scenario

    evaluation = evaluate_scenario(args.folder, _read_scenario_json(args.scenario))
    result = evaluation["gate"]
    if args.check:
        problems = check_scenario(evaluation, args.check)
        print(json.dumps({"matches": not problems, "problems": problems, "verdict": result["verdict"]}, indent=2))
        return 1 if problems else 0
    output = json.dumps(result, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(output, encoding="utf-8")
    print(output, end="")
    return 0 if result["verdict"] == Verdict.FIX_ACCEPTED.value else 3


def cmd_scenario_lock(args: argparse.Namespace) -> int:
    from .lock import make_scenario_lock

    lock = make_scenario_lock(args.folder, _read_scenario_json(args.scenario))
    output = json.dumps(lock, indent=2) + "\n"
    Path(args.out).write_text(output, encoding="utf-8")
    print(output, end="")
    return 0


def cmd_scenario_lock_check(args: argparse.Namespace) -> int:
    from .lock import EXIT, check_scenario_lock

    result = check_scenario_lock(_read_scenario_json(args.lock), args.folder)
    print(json.dumps(result, indent=2))
    return EXIT[result["outcome"]]


def cmd_replay_preflight(args: argparse.Namespace) -> int:
    from .recording import load_recording
    from .eligibility import assess
    result = assess(load_recording(args.recording), set(args.allow_name))
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.eligible else 1


def cmd_inspect_recording(args: argparse.Namespace) -> int:
    from .recording import inspect, load_recording

    log = EventLog("inspect-recording")
    rec = load_recording(args.recording)
    report = inspect(rec)
    log.emit("recording_inspected", recording=str(rec.path), report=report.to_dict())
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0 if report.complete else 1
    print(f"Recording {rec.meta.get('label', rec.path.name)}: {len(rec.events)} events, {report.trials_marked} trials marked")
    for name, c in report.components.items():
        kinds = ", ".join(f"{k} {v}" for k, v in sorted(c.kinds.items())) or "none"
        print(f"  {name:18} {c.events:>8} events  dropped {c.dropped}  gaps {c.gaps}  over {c.span_ms:.0f} ms  ({kinds})")
    if report.complete:
        print("Complete: no drops, no gaps.")
    else:
        print("Incomplete:")
        for p in report.problems:
            print(f"  - {p}")
    if getattr(args, "events", 0):
        from .recording import event_lines
        print()
        print("\n".join(event_lines(rec, args.events)))
    return 0 if report.complete else 1



def cmd_live_follow(args: argparse.Namespace) -> int:
    from .live_follow import FollowError, follow_remote

    print(f"Following the selected QNX recording into {args.dir}; press Ctrl+C to stop.")
    try:
        follow_remote(host=args.host, user=args.user, remote_path=args.recording,
                      directory=Path(args.dir), port=args.port, identity=args.identity,
                      known_hosts=args.known_hosts, interval=args.interval,
                      replace_cache=args.replace_cache, wait_seconds=args.wait_seconds)
    except (FollowError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Live relay stopped. The target recording continues independently.")
        return 130
    print("Recording ended. Transfer and inspect the original recording before final analysis.")
    return 0

def cmd_serve(args: argparse.Namespace) -> int:
    from pathlib import Path

    from .serve import default_dashboard, make_server

    runs_dir = Path(args.dir)
    dashboard = Path(args.dashboard) if args.dashboard else default_dashboard()
    if not dashboard.is_file():
        print(f"error: dashboard not found at {dashboard}; pass --dashboard PATH", file=sys.stderr)
        return 2
    runs_dir.mkdir(parents=True, exist_ok=True)
    try:
        server = make_server(runs_dir, args.host, args.port, dashboard, tuple(args.allow_host),
                             auth_file=args.auth_file, tls_cert=args.tls_cert, tls_key=args.tls_key)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    host, port = server.server_address[:2]
    shown = {"0.0.0.0": "127.0.0.1", "::": "[::1]"}.get(host, f"[{host}]" if ":" in host else host)
    scheme = "https" if args.tls_cert else "http"
    print(f"DeadlineLab: {scheme}://{shown}:{port}/  (live data only)")
    print("Dashboard authentication is " + ("enabled." if args.auth_file else "disabled; local access only."))
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("  For access by machine name, add --allow-host NAME and use a matching TLS certificate.")
    print(f"Watching {runs_dir.resolve()} for results-<mode>.jsonl and related files. Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


def cmd_deadlines(args: argparse.Namespace) -> int:
    from .deadlines import DeadlineError, flows, load_deadlines, measure, write_results
    from .recording import inspect, load_recording

    rec = load_recording(args.recording)
    report = inspect(rec)
    if args.suggest:
        if not report.complete:
            print("warning: the recording is incomplete; these flows are for diagnosis only:", file=sys.stderr)
            for problem in report.problems:
                print(f"  - {problem}", file=sys.stderr)
        rows = flows(rec)
        if not rows:
            print("The recording has no messages. Was recording on (DLAB_RECORD=1, or the preload library)?")
            return 1
        print(f"Message flows in {rec.path.name}, most frequent first. A deadline's start and end")
        print("are usually two of these. 'type' is the message's first 2 bytes (marks: their code);")
        print("'what' names QNX I/O (read, write, devctl...) and the device it went to.\n")
        print(f"  {'component':<24} {'event':<8} {'type':>8} {'count':>8} {'bytes':>6}  what")
        for comp, kind, tag, n, size, what in rows[: args.limit]:
            shown = "-" if tag is None else (f"{tag}" if kind == "mark" else f"0x{tag:04x}")
            print(f"  {comp:<24} {kind:<8} {shown:>8} {n:>8} {size:>6}  {what}".rstrip())
        if len(rows) > args.limit:
            print(f"  ... and {len(rows) - args.limit} more (--limit)")
        print("\nNext: write deadlines.toml (see docs/YOUR-SYSTEM.md) and run: dlab deadlines deadlines.toml RECORDING")
        return 0 if report.complete else 1
    if not args.spec:
        print("error: give a deadline file, or --suggest to see what the recording holds", file=sys.stderr)
        return 2
    try:
        specs = load_deadlines(args.spec)
    except DeadlineError as exc:
        print(f"error: {args.spec}: {exc}", file=sys.stderr)
        return 2
    warn = _source_warning(str(rec.meta.get("source", "")))
    if warn:
        print(warn)
    if not report.complete:
        print("error: the recording is incomplete, so deadline results cannot be trusted:", file=sys.stderr)
        for problem in report.problems:
            print(f"  - {problem}", file=sys.stderr)
        print("  Inspect it with dlab inspect-recording, or use --suggest for diagnosis.", file=sys.stderr)
        return 2

    # Validate all deadlines before writing any output: otherwise a later
    # incomplete measurement could leave earlier results looking usable.
    results = []
    for spec in specs:
        for matcher in (spec.start, spec.end):
            if matcher.type is not None or matcher.io is not None:
                if any(ev.component == matcher.component and ev.kind == matcher.event
                       and ev.full_length >= 2 and len(ev.payload) < 2 for ev in rec.events):
                    print(f"error: incomplete payload prevents identifying events for {spec.name}", file=sys.stderr)
                    return 2
        try:
            res = measure(rec, spec)
        except DeadlineError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        if res.unreadable_ids:
            print(f"error: incomplete payload or short messages prevent reading {res.unreadable_ids} "
                  f"matching IDs for {spec.name}; no results written", file=sys.stderr)
            return 2
        results.append((spec, res))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    worst = 0
    for spec, res in results:
        path = write_results(res, rec, out_dir / f"results-{spec.name}.jsonl")
        n = len(res.trials)
        print(f"\n{spec.name}: {spec.start.component} {spec.start.event} -> {spec.end.component} {spec.end.event}, "
              f"budget {spec.budget_us:g} us")
        if n == 0:
            print("  no start and end pairs found. Check component names, event kinds and types with --suggest.")
            worst = max(worst, 1)
        else:
            summary = summarize([t["response_us"] for t in res.trials], spec.budget_us)
            print(f"  responses    {n}")
            print(f"  late         {res.misses} ({_fmt_rate(summary.miss_rate, summary.miss_rate_low95, summary.miss_rate_high95)})")
            print(f"  p50 / p99    {summary.p50_us:.1f} / {summary.p99_us:.1f} us    max {summary.max_us:.1f} us")
        if res.unanswered:
            print(f"  unanswered   {res.unanswered}: started but never answered within the budget")
        if res.unmatched_ends:
            print(f"  note         {res.unmatched_ends} end events had no start (recording began mid-flow?)")
        if res.unreadable_ids:
            print(f"  note         {res.unreadable_ids} messages were too short to hold the ID; check [deadline.id]")
        if res.in_flight:
            print(f"  note         {res.in_flight} still in flight when the recording ended (not judged)")
        print(f"  -> {path}")
        if res.misses or res.unanswered:
            worst = max(worst, 3)
    print("\nSee them: dlab serve --dir " + str(out_dir) + "   or share: dlab report " + str(out_dir / "results-*.jsonl"))
    return worst


def cmd_report(args: argparse.Namespace) -> int:
    from .report import ReportError, write_report

    paths = [Path(p) for p in args.files]
    out = Path(args.output)
    try:
        names = write_report(paths, out)
    except ReportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    runs = [n for n in names if n.startswith("results-")]
    sources = {load_results(p).source for p in paths if p.name.startswith("results-")}
    print(f"Report: {out}  ({len(runs)} run{'s' if len(runs) != 1 else ''}, {out.stat().st_size / 1e6:.1f} MB)")
    print("It opens in any browser with no server and makes no network requests.")
    if sources != {"qnx-target"}:
        print("note: some runs were not measured on QNX; the report says so on every page.")
    return 0


def cmd_propose(args: argparse.Namespace) -> int:
    from .propose import PROVIDER_NAMES, ProposeError, ask, build_evidence, build_request, make_proposal

    log = EventLog("propose")
    try:
        ev = build_evidence(args.results, args.recording, args.plan, args.system, args.replay)
        request = build_request(ev, args.model, args.effort, args.provider)
        if args.dry_run:
            print(json.dumps(request, indent=2))
            print("Dry run: nothing was sent.", file=sys.stderr)
            return 0
        answer = provenance = None
        if not args.no_ai:
            print(f"Sending the evidence summary (see --dry-run) to the {PROVIDER_NAMES[args.provider]} API "
                  f"({request['model']})...", file=sys.stderr)
            answer, provenance = ask(args.provider, request)
        proposal = make_proposal(ev, answer, provenance)
    except ProposeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    Path(args.out).write_text(json.dumps(proposal, indent=2) + "\n")
    log.emit("proposal", out=args.out, chosen=proposal["chosen"], proposed_by=proposal["proposed_by"],
             provenance=proposal["provenance"])
    if args.json:
        print(json.dumps(proposal, indent=2))
        return 0
    print(f"Proposed by {proposal['proposed_by']}: a hypothesis for the evidence gate, not a verdict.")
    print(f"Diagnosis: {proposal['diagnosis']}")
    print(f"Cause: {proposal['cause']}")
    print("Fixes, best first:")
    for i, p in enumerate(proposal["proposals"], start=1):
        print(f"  {i}. {p['fix']}: {p['rationale']}")
    for p in proposal["not_recommended"]:
        print(f"  not recommended: {p['fix']}: {p['reason']}")
    if proposal["uncertainty"]:
        print(f"Uncertainty: {proposal['uncertainty']}")
    tb = proposal["textbook"]
    if tb["fix"]:
        agrees = "the same fix" if tb["fix"] == proposal["chosen"] else "a different fix"
        print(f"Textbook rule: {tb['cause']} -> {tb['fix']} ({agrees}).")
    else:
        print(f"Textbook rule: {tb['rule']}.")
    print(f"Wrote {args.out}. Next, on the target: sh gate-estop.sh plan.txt {proposal['variant']}")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    from .gate import FIX_MISS_RATE_UPPER95_MAX, GateError, check, evaluate, write_outputs

    log = EventLog("gate")
    proposal = None
    if args.proposal:
        proposal = json.loads(Path(args.proposal).read_text())
        if proposal.get("kind") != "proposal":
            print(f"error: {args.proposal} is not a proposal from `dlab propose`", file=sys.stderr)
            return 2
    elif args.proposed_by:
        proposal = {"proposed_by": args.proposed_by}
    try:
        result = evaluate(args.folder, proposal)
    except GateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    gate = result["gate"]
    if args.check:
        problems = check(result, args.check)
        for p in problems:
            print(f"mismatch: {p}")
        if problems:
            print(f"{args.check} does not match the evidence in {args.folder}.")
            return 1
        print(f"{args.check} matches the evidence in {args.folder}: {gate['verdict']}.")
        return 0
    paths = write_outputs(result, args.out_dir)
    log.emit("gate", folder=str(args.folder), verdict=gate["verdict"], fix=gate["fix"], files=[str(p) for p in paths])
    accepted = gate["verdict"] == Verdict.FIX_ACCEPTED.value
    if args.json:
        print(json.dumps(gate, indent=2))
        return 0 if accepted else 3
    warn = _source_warning(gate["source"])
    if warn:
        print(warn)
    print(f"Evidence gate for '{gate['fix']}': {gate['change']}")
    print(f"  proposed by {gate['proposed_by']}; replays trial {gate['trial']}"
          + (f"; textbook fix: {gate['textbook_fix']}" if gate["textbook_fix"] else ""))
    for st in gate["stages"]:
        mark = {True: "PASS", False: "FAIL", None: "----"}[st["pass"]]
        nums = []
        if "baseline_misses" in st:
            nums.append(f"before {st['baseline_misses']} of {st['trials']} late")
        if "variant_misses" in st:
            nums.append(f"after {st['variant_misses']} of {st['trials']} late")
        if st["name"] == "Full":
            nums.append(f"upper 95% bound {st['variant_rate_high95']:.2%} (limit {FIX_MISS_RATE_UPPER95_MAX:.2%})")
        print(f"  {st['name']:<9} {mark}  {', '.join(nums) if nums else st['detail']}")
    print(f"Verdict: {gate['verdict']}. {gate['reason']}")
    for p in paths:
        print(f"  -> {p}")
    return 0 if accepted else 3


def cmd_shrink(args: argparse.Namespace) -> int:
    import os
    import shlex
    import subprocess

    from .propose import ProposeError, _message_names, load_system, stop_timeline
    from .recording import load_recording
    from .replay import PlanError, load_plan
    from .shrink import ShrinkError, check, report, shrink, write_reports

    log = EventLog("shrink")
    if args.check:
        minimal = json.loads(Path(args.check).read_text())
        if minimal.get("kind") != "minimal_cause":
            print(f"error: {args.check} is not a minimal-cause file", file=sys.stderr)
            return 2
        folder = Path(args.check).parent / f"shrink-trial{minimal['trial']}"
        problems = check(folder, minimal)
        for p in problems:
            print(f"mismatch: {p}")
        print(f"{args.check} {'does not match' if problems else 'matches'} the experiments in {folder}"
              + ("." if problems else f": {minimal.get('verdict')}."))
        return 1 if problems else 0
    if not (args.plan and args.recording and args.run):
        print("error: give --plan, --recording and --run (or --check MINIMAL_FILE)", file=sys.stderr)
        return 2
    try:
        plan = load_plan(args.plan)
        system = load_system(args.system)
        rec = load_recording(args.recording)
        names = _message_names(system)
        timeline = stop_timeline(rec.events, float(rec.meta.get("cycles_per_sec") or 0), plan.trial, names)["events"]
        recorded = len(timeline)
        # When the late stop's blocking call to the fixed-priority server began, from the recording.
        comps = system.get("component", [])
        server = next((c["name"] for c in comps if c.get("fixed_priority")), None)
        client = next((c["name"] for c in comps if server and server in c.get("calls", [])), None)
        call_us = next((e["t_us"] for e in timeline if e["component"] == client and e["event"].startswith("MsgSend")
                        and server in e["event"]), 0.0)
    except (PlanError, ProposeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out_dir)
    work = out / f"shrink-trial{plan.trial}"
    if work.exists() and any(work.iterdir()):
        print(f"error: {work} already holds a shrink; move it away first", file=sys.stderr)
        return 2
    (work / "plans").mkdir(parents=True, exist_ok=True)

    def runner(candidate, variant, stem):
        plan_file = work / "plans" / f"{stem}.txt"
        plan_file.write_text(candidate.to_text())
        results, wakeups = work / f"{stem}.jsonl", work / f"wakeups-{stem}.jsonl"
        values = {"plan": str(plan_file), "variant": variant, "out": str(results), "wakeups": str(wakeups)}
        env = None
        if os.name == "nt":
            # cmd expands environment references once, keeping percent signs in
            # the argument values distinct from references in the command template.
            env = os.environ.copy()
            placeholders = {}
            for key, value in values.items():
                if any(character in value for character in '\r\n"'):
                    raise ShrinkError(f"the Windows runner cannot quote the {key} argument")
                name = f"DLAB_SHRINK_RUN_{key.upper()}"
                env[name] = value
                placeholders[key] = f'"%{name}%"'
        else:
            placeholders = {key: shlex.quote(value) for key, value in values.items()}
        command = args.run.format(**placeholders)
        done = subprocess.run(command, shell=True, stdout=subprocess.DEVNULL, env=env)
        if done.returncode != 0 or not results.exists():
            raise ShrinkError(f"the runner failed for '{stem}' (exit {done.returncode}); the shrink is incomplete")
        late = sum(1 for t in load_results(results).trials if t.miss)
        print(f"  {stem}: late in {late} of {candidate.repeat}", flush=True)
        return results, (wakeups if wakeups.exists() else None)

    print(f"Shrinking the late stop of trial {plan.trial}: {args.replays} replays per experiment", flush=True)
    try:
        lab = shrink(plan, runner, work, args.replays, tuple(args.fix or ("inherit", "log-after-stop")))
    except (ShrinkError, PlanError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    minimal, margin = report(lab, system, recorded + len(plan.bursts), call_us)
    paths = write_reports(minimal, margin, out, args.mode)
    log.emit("shrink", trial=plan.trial, verdict=minimal["verdict"], experiments=len(lab.experiments))
    print(f"{len(minimal['causing_events'])} causes out of {minimal['recorded_events']} recorded events:")
    for ev in minimal["causing_events"]:
        print(f"  - at {ev['t_us']} us: {ev['what']}. {ev['evidence']}.")
    if minimal["conclusion"]:
        print(minimal["conclusion"])
    print(f"Verdict: {minimal['verdict']}. {minimal['reason']}")
    for p in paths:
        print(f"  -> {p}")
    return 0 if minimal["verdict"] == Verdict.MINIMAL_CAUSE_CONFIRMED.value else 3


def cmd_lock(args: argparse.Namespace) -> int:
    from .lock import LockError, make_lock, write_lock

    log = EventLog("lock")
    try:
        lock = make_lock(args.gate_file, args.folder, args.replays, args.sanity)
    except LockError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    json_path, plan_path = write_lock(lock, args.out_dir)
    log.emit("lock", lock=str(json_path), fix=lock["fix"], trial=lock["trial"])
    print(f"Locked '{lock['fix']}' against the late stop of trial {lock['trial']}: on every build it must keep the stop "
          f"on time in all {lock['replays']} replays ({lock['sanity']['replays']} more without it must still fail).")
    print(f"  -> {json_path}\n  -> {plan_path}")
    print(f"On the target: sh lock-check.sh {plan_path.name} {lock['variant']}")
    return 0


def cmd_lock_check(args: argparse.Namespace) -> int:
    from .gate import GateError
    from .lock import EXIT, LockError, check_lock, load_lock

    log = EventLog("lock-check")
    try:
        result = check_lock(load_lock(args.lock), args.folder)
    except (LockError, GateError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    log.emit("lock_check", folder=str(args.folder), lock=result["lock"], outcome=result["outcome"])
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2) + "\n")
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Lock {result['lock']}: {result['outcome'].upper()}. {result['reason']}")
    return EXIT[result["outcome"]]


def cmd_ledger(args: argparse.Namespace) -> int:
    from .ledger import build, write

    ledger = build(args.evidence, args.locks)
    if args.out:
        print(f"Ledger: {write(ledger, args.out)}")
    if args.json:
        print(json.dumps(ledger, indent=1, ensure_ascii=False))
    else:
        for s in ledger["steps"]:
            label = s["verdict"] or s["outcome"] or "measured"
            print(f"  {s['step']:<16} {label:<24} {s['result']}")
        print(f"Source: {ledger['source']}. {len(ledger['names'])} runs named.")
    for p in ledger["problems"]:
        print(f"problem: {p}", file=sys.stderr)
    # A ledger that does not add up, or rests on anything not measured on QNX, is not reported.
    return 1 if ledger["problems"] or ledger["source"] != "qnx-target" else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dlab", description="DeadlineLab host tools")
    parser.add_argument("--version", action="version", version=f"dlab {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="check the QNX development environment")
    p.add_argument("--target", help="QNX target IP or hostname to test for reachability")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("analyze", help="summarise one run from the target")
    p.add_argument("results", help="results-<mode>.jsonl copied from the target")
    p.add_argument("--faults", help="faults-<mode>.jsonl from the same run")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("compare", help="compare two live runs (not yet a controlled experiment)")
    p.add_argument("baseline")
    p.add_argument("variant")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("replay-plan", help="make a plan to replay one late stop on the target")
    p.add_argument("results", help="results-<mode>.jsonl from the failing run")
    p.add_argument("--faults", help="faults-<mode>.jsonl from the same run")
    p.add_argument("--trial", default="worst", help="trial number, or 'worst' (default)")
    p.add_argument("--repeat", type=int, default=100)
    p.add_argument("--spacing-us", type=int, default=None, help="gap between repetitions (default: automatic)")
    p.add_argument("--context-us", type=int, default=0, help="also include bursts ending up to this long before the signal")
    p.add_argument("-o", "--out", default="plan.txt")
    p.set_defaults(func=cmd_replay_plan)

    p = sub.add_parser("fidelity", help="how often a replayed late stop missed its deadline again")
    p.add_argument("results", help="results-replay-<variant>.jsonl from the target")
    p.add_argument("--plan", help="the plan that was replayed")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_fidelity)

    p = sub.add_parser("offline-plan", help="generate a non-executable named-service workload plan")
    p.add_argument("recording")
    p.add_argument("--allow-name", action="append", required=True)
    p.add_argument("--allow-policy", action="append", type=int, required=True)
    p.set_defaults(func=cmd_offline_plan)

    p = sub.add_parser("offline-fidelity", help="compare supplied observations against an offline plan")
    p.add_argument("plan", help="JSON plan from offline-plan")
    p.add_argument("observations", help="JSON array of observation objects")
    p.add_argument("--tolerance-ns", type=int, required=True, help="maximum timing deviation in nanoseconds")
    p.set_defaults(func=cmd_offline_fidelity)

    p = sub.add_parser("isolated-replay", help="run an offline plan against private QNX stand-ins")
    p.add_argument("plan", help="JSON plan from offline-plan")
    p.add_argument("--executor", required=True, help="path to the local dlab-isolated-replay binary")
    mapping = p.add_mutually_exclusive_group(required=True)
    mapping.add_argument("--echo-destination", help="recorded service mapped to the built-in private echo channel")
    mapping.add_argument("--stand-ins", help="JSON service transitions and independent response/state expectations")
    authorization = p.add_mutually_exclusive_group()
    authorization.add_argument("--authorize-private-echo", action="store_true", help="authorize the private echo run")
    authorization.add_argument("--authorize-private-stand-ins", action="store_true", help="authorize the configured private stand-ins")
    p.add_argument("--tolerance-ns", type=int, required=True, help="maximum timing deviation in nanoseconds")
    p.set_defaults(func=cmd_isolated_replay)

    p = sub.add_parser("reduce-private", help="reduce a delay observed on private stand-ins")
    p.add_argument("plan", help="JSON plan from offline-plan")
    p.add_argument("--stand-ins", required=True, help="stand-in configuration and independent expectations")
    p.add_argument("--dependencies", required=True, help="JSON mapping from operation indexes to prerequisites")
    p.add_argument("--executor", required=True, help="path to the local private executor")
    p.add_argument("--target", required=True, help="index of the operation whose duration is measured")
    p.add_argument("--deadline-ns", required=True, type=int)
    p.add_argument("--tolerance-ns", required=True, type=int)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--budget", type=int, default=100)
    p.add_argument("--authorize-private-stand-ins", action="store_true")
    p.set_defaults(func=cmd_reduce_private)

    p = sub.add_parser("application-equivalence", help="compare observed application and stand-in cases")
    p.add_argument("--spec", required=True, help="case specification JSON")
    p.add_argument("--application", required=True, help="application observation JSON")
    p.add_argument("--stand-in", required=True, help="independent stand-in observation JSON")
    p.add_argument("--out", help="write the comparison report JSON")
    p.set_defaults(func=cmd_application_equivalence)

    p = sub.add_parser("scenario-collect", help="collect interleaved private stand-in trial evidence")
    p.add_argument("plan", help="scenario plan JSON")
    p.add_argument("--scenario", required=True, help="scenario configuration JSON")
    p.add_argument("--baseline-config", required=True, help="baseline stand-in configuration JSON")
    p.add_argument("--variant-config", required=True, help="variant stand-in configuration JSON")
    p.add_argument("--executor", required=True, help="local executor path")
    p.add_argument("--out-dir", required=True, help="new evidence directory")
    p.add_argument("--authorize-private-stand-ins", action="store_true")
    p.add_argument("--smoke", type=int, default=10)
    p.add_argument("--blocks", type=int, default=10)
    p.add_argument("--per-block", type=int, default=100)
    p.add_argument("--solo", type=int, default=200)
    p.set_defaults(func=cmd_scenario_collect)

    p = sub.add_parser("scenario-gate", help="evaluate an interleaved scenario from its replay evidence")
    p.add_argument("folder", help="folder containing run and fidelity evidence")
    p.add_argument("--scenario", required=True, help="scenario configuration JSON")
    p.add_argument("--out", help="write the computed gate JSON")
    p.add_argument("--check", help="compare a stored gate against recomputed evidence")
    p.set_defaults(func=cmd_scenario_gate)

    p = sub.add_parser("scenario-lock", help="lock a scenario accepted by recomputed evidence")
    p.add_argument("folder", help="folder containing the accepted gate evidence")
    p.add_argument("--scenario", required=True, help="scenario configuration JSON")
    p.add_argument("--out", required=True, help="write the scenario lock JSON")
    p.set_defaults(func=cmd_scenario_lock)

    p = sub.add_parser("scenario-lock-check", help="recheck a scenario lock against new evidence")
    p.add_argument("folder", help="folder containing fresh run and fidelity evidence")
    p.add_argument("--lock", required=True, help="scenario lock JSON")
    p.set_defaults(func=cmd_scenario_lock_check)

    p = sub.add_parser("replay-preflight", help="check named-service replay prerequisites without executing IPC")
    p.add_argument("recording")
    p.add_argument("--allow-name", action="append", required=True)
    p.set_defaults(func=cmd_replay_preflight)

    p = sub.add_parser("inspect-recording", help="check a recording for drops and gaps")
    p.add_argument("recording", help="recording-<mode>.dlr from the target")
    p.add_argument("--events", type=int, default=0, metavar="N",
                   help="also print the first N events, one per line, in time order")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inspect_recording)

    p = sub.add_parser("deadlines", help="measure your own deadlines in any recording")
    p.add_argument("spec", nargs="?", help="deadlines.toml: which events start and end each deadline, and its budget")
    p.add_argument("recording", help="a recording (.dlr) from dlab-recorder")
    p.add_argument("--suggest", action="store_true", help="list the message flows in the recording, to help write the file")
    p.add_argument("--limit", type=int, default=25, help="rows to show with --suggest")
    p.add_argument("-o", "--out-dir", default="runs", help="where to write results-<deadline>.jsonl (default: runs)")
    p.set_defaults(func=cmd_deadlines)

    p = sub.add_parser("report", help="turn run files into one HTML file you can share")
    p.add_argument("files", nargs="+", help="results-, faults- and gate- files to include")
    p.add_argument("-o", "--output", default="deadlinelab-report.html", help="where to write the report")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("propose", help="AI diagnostician: which catalogue fix to put through the gate")
    p.add_argument("results", help="results-<mode>.jsonl of the recorded run")
    p.add_argument("--recording", required=True, help="the recording of the same run (.dlr)")
    p.add_argument("--plan", required=True, help="the replay plan for the late stop (dlab replay-plan)")
    p.add_argument("--replay", help="results-replay-fixed.jsonl: the plan replayed, to include its fidelity")
    p.add_argument("--system", default="examples/estop-system.toml", help="components, priorities and channels")
    p.add_argument("-o", "--out", default="proposal.json")
    p.add_argument("--provider", default="anthropic", choices=["anthropic", "openai"],
                   help="Claude (ANTHROPIC_API_KEY) or OpenAI (OPENAI_API_KEY)")
    p.add_argument("--model", help="default: claude-opus-5-5 (anthropic) or gpt-6-luna (openai)")
    p.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"],
                   help="how hard the model reasons (default high)")
    p.add_argument("--no-ai", action="store_true", help="use the textbook rule only; makes no network request")
    p.add_argument("--dry-run", action="store_true", help="print exactly what would be sent, and send nothing")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_propose)

    p = sub.add_parser("gate", help="evidence gate: accept a fix only if interleaved replays prove it")
    p.add_argument("folder", help="the gate-<variant> folder gate-estop.sh wrote on the target")
    p.add_argument("--proposal", help="proposal.json from dlab propose")
    p.add_argument("--proposed-by", help="who chose this fix, when there is no proposal file (for example 'a developer')")
    p.add_argument("-o", "--out-dir", default="runs", help="where to write gate-fix-<variant>.json and its results")
    p.add_argument("--check", metavar="GATE_FILE", help="recompute and compare with an existing gate file; write nothing")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("shrink", help="cut a recorded late stop down to its causes and measure its margins")
    p.add_argument("--plan", help="the replay plan of the late stop (dlab replay-plan)")
    p.add_argument("--recording", help="the recording of the same run, to count its events")
    p.add_argument("--run", help="command that replays one plan on the target; placeholders {plan} {variant} {out} {wakeups}")
    p.add_argument("--system", default="examples/estop-system.toml", help="components, priorities and channels")
    p.add_argument("--fix", action="append", default=None,
                   help="catalogue variant to replay the recording with; repeatable (default: inherit and log-after-stop)")
    p.add_argument("--replays", type=int, default=10, help="replays per experiment (default 10)")
    p.add_argument("--mode", default="fixed", help="run the reports attach to: minimal-<mode>.json (default fixed)")
    p.add_argument("-o", "--out-dir", default="runs")
    p.add_argument("--check", metavar="MINIMAL_FILE", help="recompute a stored minimal cause from its experiments")
    p.set_defaults(func=cmd_shrink)

    p = sub.add_parser("lock", help="turn a fix the gate accepted into a timing regression test")
    p.add_argument("gate_file", help="gate-fix-<variant>.json that says Fix accepted")
    p.add_argument("--folder", required=True, help="that gate's folder (gate-<variant>), for its plan")
    p.add_argument("--replays", type=int, default=200, help="replays with the fix on every check (default 200)")
    p.add_argument("--sanity", type=int, default=20, help="replays without the fix, which must still fail (default 20)")
    p.add_argument("-o", "--out-dir", default="locks")
    p.set_defaults(func=cmd_lock)

    p = sub.add_parser("lock-check", help="does a locked fix still hold? (exit 0 pass, 1 fail, 2 inconclusive)")
    p.add_argument("folder", help="the lock-<variant> folder lock-check.sh wrote on the target")
    p.add_argument("--lock", required=True, help="the lock's .json in locks/")
    p.add_argument("-o", "--out", help="also write the result as JSON to this file")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_lock_check)

    p = sub.add_parser("ledger", help="recompute the headline results from evidence/ for the app's overview")
    p.add_argument("evidence", nargs="?", default="evidence", help="the evidence folder (default: evidence)")
    p.add_argument("--locks", default="locks", help="the locks folder (default: locks)")
    p.add_argument("-o", "--out", help="write ledger-qnx.json here (a file, or a folder such as runs/)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_ledger)

    p = sub.add_parser("live-follow", help="pull a bounded provisional live sample from a QNX target over SSH")
    p.add_argument("--host", required=True, help="QNX target hostname or IP address")
    p.add_argument("--user", required=True, help="SSH user with read access to the recording")
    p.add_argument("--recording", required=True, help="absolute target path of the recording started with --live")
    p.add_argument("--dir", default="runs", help="local dashboard run directory (default: runs)")
    p.add_argument("--port", type=int, default=22, help="SSH port (default: 22)")
    p.add_argument("--identity", help="SSH private key file; defaults to the SSH agent or local keys")
    p.add_argument("--known-hosts", help="additional OpenSSH known-hosts file; unknown keys are rejected")
    p.add_argument("--interval", type=float, default=2.0, help="refresh interval in seconds, 0.5 to 5 (default: 2)")
    p.add_argument("--wait-seconds", type=float, default=30.0, help="time to wait for the target recording (default: 30)")
    p.add_argument("--replace-cache", action="store_true", help="explicitly replace existing local live cache files")
    p.set_defaults(func=cmd_live_follow)

    p = sub.add_parser("serve", help="serve the dashboard with live run files")
    p.add_argument("--dir", default="runs", help="folder holding results-<mode>.jsonl and related files")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--dashboard", help="path to dashboard/index.html (default: the repository copy)")
    p.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                   help="also answer to this host name (for example the target lab PC's name); repeatable")
    p.add_argument("--auth-file", metavar="PATH", help="password verifier created by python -m dlab.web_auth")
    p.add_argument("--tls-cert", metavar="PATH", help="PEM TLS certificate chain")
    p.add_argument("--tls-key", metavar="PATH", help="PEM TLS private key")
    p.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ResultFormatError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:   # for example, a results file with no trials in it
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

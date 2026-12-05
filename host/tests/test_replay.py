import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import write_faults, write_results
from dlab.cli import main
from dlab.replay import PlanError, build_plan, fidelity, minimum_spacing_us, parse_plan, schedule
from dlab.results import load_faults, load_results
from dlab.verdicts import Verdict

TARGET = Path(__file__).resolve().parents[2] / "target"


def failing_run(tmp_path, source="synthetic-test"):
    # Trials start every 10,000 us. Trial 3 (t = 30,000 us) is late; one burst covers its start.
    results = write_results(tmp_path / "results-fixed.jsonl", [800.0, 820.0, 6200.0, 790.0],
                            label="estop-fixed", source=source)
    faults = write_faults(tmp_path / "faults-fixed.jsonl",
                          [(5_000, 6_000), (29_660, 35_660), (60_000, 61_000)])
    return load_results(results), load_faults(faults)


def test_plan_picks_worst_trial_and_overlapping_bursts(tmp_path):
    run, faults = failing_run(tmp_path)
    plan = build_plan(run, faults)
    assert plan.trial == 3 and plan.source == "estop-fixed"
    assert [(b.start_us, b.end_us) for b in plan.bursts] == [(-340, 5660)]   # the other bursts do not overlap
    assert plan.original_response_us == pytest.approx(6200.0)


def test_plan_spacing_is_automatic_and_safe(tmp_path):
    run, faults = failing_run(tmp_path)
    plan = build_plan(run, faults)
    assert plan.spacing_us >= minimum_spacing_us(plan.deadline_us, plan.bursts)
    assert plan.spacing_us >= 50_000 and plan.spacing_us % 1000 == 0
    with pytest.raises(PlanError, match="overlap"):
        build_plan(run, faults, spacing_us=8_000)


def test_plan_for_specific_and_unknown_trials(tmp_path):
    run, faults = failing_run(tmp_path)
    assert build_plan(run, faults, trial=2).trial == 2
    with pytest.raises(PlanError, match="not in"):
        build_plan(run, faults, trial=99)
    with pytest.raises(PlanError, match="number or 'worst'"):
        build_plan(run, faults, trial="slowest")


def test_plan_text_round_trip(tmp_path):
    run, faults = failing_run(tmp_path)
    plan = build_plan(run, faults, repeat=25)
    again = parse_plan(plan.to_text())
    assert (again.trial, again.deadline_us, again.repeat, again.spacing_us, again.source) == \
           (plan.trial, plan.deadline_us, plan.repeat, plan.spacing_us, plan.source)
    assert [(b.start_us, b.end_us, b.priority) for b in again.bursts] == [(-340, 5660, 30)]


def test_fidelity_verdicts(tmp_path):
    reproduced = write_results(tmp_path / "r1.jsonl", [6100.0] * 97 + [900.0] * 3, label="replay-fixed", source="qnx-target")
    weak = write_results(tmp_path / "r2.jsonl", [6100.0] * 60 + [900.0] * 40, label="replay-fixed", source="qnx-target")
    synthetic = write_results(tmp_path / "r3.jsonl", [6100.0] * 100, label="replay-fixed")
    few = write_results(tmp_path / "r4.jsonl", [6100.0] * 10, label="replay-fixed", source="qnx-target")
    assert fidelity(load_results(reproduced)).verdict.verdict.value == "Reproduced"
    assert fidelity(load_results(weak)).verdict.verdict.value == "Unconfirmed"
    assert "Not measured on a QNX target" in fidelity(load_results(synthetic)).verdict.reason
    assert "Only 10 repetitions" in fidelity(load_results(few)).verdict.reason


def test_fidelity_refuses_a_plan_for_an_on_time_stop(tmp_path):
    run, faults = failing_run(tmp_path)
    plan = build_plan(run, faults, trial=1)
    replay = write_results(tmp_path / "r.jsonl", [900.0] * 100, source="qnx-target")
    assert "no failure to reproduce" in fidelity(load_results(replay), plan).verdict.reason


def test_cli_replay_plan_and_fidelity(tmp_path, capsys):
    run, _ = failing_run(tmp_path)
    out = tmp_path / "plan.txt"
    assert main(["replay-plan", str(run.path), "--faults", str(tmp_path / "faults-fixed.jsonl"),
                 "--repeat", "100", "-o", str(out)]) == 0
    assert "Plan for trial 3" in capsys.readouterr().out
    replay = write_results(tmp_path / "results-replay-fixed.jsonl", [6100.0] * 100, source="qnx-target")
    assert main(["fidelity", str(replay), "--plan", str(out), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "Reproduced"


# ------------------------------------------------------------ against the C code

@pytest.fixture(scope="session")
def host_tools():
    if not shutil.which("cc") or not shutil.which("make"):
        pytest.skip("needs a C compiler and make")
    done = subprocess.run(["make", "-s", "-C", str(TARGET), "host-build"], capture_output=True, text=True)
    if done.returncode != 0:
        pytest.fail("target host build failed:\n" + done.stdout + done.stderr)
    return TARGET / "build" / "host"


def test_target_parser_produces_the_same_schedule(tmp_path, host_tools):
    run, faults = failing_run(tmp_path)
    plan = build_plan(run, faults, repeat=5)
    plan.bursts.append(plan.bursts[0].__class__(2000, 7000, 35))     # overlapping burst: both sides must merge it
    path = tmp_path / "plan.txt"
    path.write_text(plan.to_text())
    done = subprocess.run([str(host_tools / "dlab-replay"), "--plan", str(path), "--dry-run"],
                          capture_output=True, text=True, check=True)
    lines = [ln.split() for ln in done.stdout.splitlines() if not ln.startswith("plan ")]
    c_schedule = [("signal", int(p[1]), int(p[2])) if p[0] == "signal"
                  else ("burst", int(p[1]), int(p[2]), int(p[3]), int(p[4]), int(p[5])) for p in lines]
    assert c_schedule == schedule(plan)


def test_target_rejects_what_the_host_would_reject(tmp_path, host_tools):
    path = tmp_path / "bad.txt"
    path.write_text("dlab-replay-plan 1\ntrial 1\ndeadline_us 5000\nrepeat 2\nspacing_us 8000\nburst -340 5660 30\n")
    done = subprocess.run([str(host_tools / "dlab-replay"), "--plan", str(path), "--dry-run"], capture_output=True, text=True)
    assert done.returncode != 0 and "overlap" in done.stderr


def test_host_rejects_what_the_target_rejects():
    # Regression: the host parser accepted plans the target would refuse.
    head = "dlab-replay-plan 1\ndeadline_us 5000\nrepeat 2\nspacing_us 50000\n"
    for bad, fragment in [
        ("burst 10 5 30\n", "end after"),
        ("burst 0 5 300\n", "priority"),
        ("burst -99999999999 5 30\n", "within 10 s"),
        ("lead_us -1\n", "lead_us"),
        ("trial -2\n", "trial"),
        ("source two words\n", "one word"),
        ("deadline_us five\n", "whole number"),
    ]:
        with pytest.raises(PlanError, match=fragment):
            parse_plan(head + bad)
    with pytest.raises(PlanError, match="overlap"):
        parse_plan("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 2\nspacing_us 8000\nburst -340 5660 30\n")
    with pytest.raises(PlanError, match="repeat"):
        parse_plan("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 4294967301\nspacing_us 50000\n")


def test_plan_file_carries_the_recorded_response(tmp_path):
    # Regression: fidelity's "this stop was on time" check could never fire
    # for a plan loaded from a file, because the recorded response was lost.
    run, faults = failing_run(tmp_path)
    plan = parse_plan(build_plan(run, faults, trial=1).to_text())
    assert plan.original_response_us == pytest.approx(800.0)
    replay = write_results(tmp_path / "rep.jsonl", [900.0] * 100, source="qnx-target")
    assert fidelity(load_results(replay), plan).verdict.verdict == Verdict.UNCONFIRMED
    assert "on time" in fidelity(load_results(replay), plan).verdict.reason


def test_fidelity_checks_the_results_belong_to_the_plan(tmp_path):
    run, faults = failing_run(tmp_path)
    plan = parse_plan(build_plan(run, faults, repeat=100).to_text())
    short = write_results(tmp_path / "short.jsonl", [6100.0] * 80, source="qnx-target")
    fid = fidelity(load_results(short), plan)
    assert fid.verdict.verdict == Verdict.PARTIAL and "100" in fid.verdict.reason
    other = write_results(tmp_path / "other.jsonl", [6100.0] * 100, deadline_us=3000, source="qnx-target")
    with pytest.raises(PlanError, match="deadline"):
        fidelity(load_results(other), plan)


def test_target_accepts_every_plan_the_host_writes(tmp_path, host_tools):
    run, faults = failing_run(tmp_path)
    path = tmp_path / "plan.txt"
    path.write_text(build_plan(run, faults, repeat=3).to_text())
    assert "recorded_response_us" in path.read_text()
    done = subprocess.run([str(host_tools / "dlab-replay"), "--plan", str(path), "--dry-run"],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_faults_from_another_clock_are_refused(tmp_path):
    run, _ = failing_run(tmp_path)
    other = tmp_path / "faults-other.jsonl"
    other.write_text('{"meta": {"fault": "cpu_hog", "cycles_per_sec": 2400000000}}\n'
                     '{"action": "cpu_hog_burst", "t_start": 1, "t_end": 2}\n')
    with pytest.raises(PlanError, match="clock rate"):
        build_plan(run, load_faults(other))


def test_cli_reports_a_bad_plan_instead_of_crashing(tmp_path, capsys):
    replay = write_results(tmp_path / "rep.jsonl", [6100.0] * 30, source="qnx-target")
    bad = tmp_path / "bad.txt"
    bad.write_text("not a plan\n")
    assert main(["fidelity", str(replay), "--plan", str(bad)]) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_reports_an_empty_results_file(tmp_path, capsys):
    empty = tmp_path / "results-empty.jsonl"
    empty.write_text('{"meta": {"label": "x", "deadline_us": 5000, "cycles_per_sec": 1000000000}}\n')
    assert main(["analyze", str(empty)]) == 2
    assert "no trial rows" in capsys.readouterr().err


def test_few_replays_are_not_enough_to_claim_reproduced(tmp_path):
    # Regression: 19 of 20 is 95%, but its interval reaches down to about 76%.
    run, faults = failing_run(tmp_path)
    plan = parse_plan(build_plan(run, faults, repeat=20).to_text())
    replay = write_results(tmp_path / "few.jsonl", [6100.0] * 19 + [900.0], source="qnx-target")
    fid = fidelity(load_results(replay), plan)
    assert fid.verdict.verdict == Verdict.PARTIAL
    assert "as low as" in fid.verdict.reason


def test_host_reads_numbers_and_spacing_exactly_like_the_target(tmp_path, host_tools):
    # Regression: Python's int() took "5_000" (the target refuses it), and the
    # host refused tab-separated lines (the target accepts them).
    plans = {
        "underscore": ("dlab-replay-plan 1\ndeadline_us 5_000\nrepeat 2\nspacing_us 50000\n", False),
        "tabs": ("dlab-replay-plan 1\ndeadline_us\t5000\nrepeat\t2\nspacing_us 50000\n", True),
        "plus": ("dlab-replay-plan 1\ndeadline_us +5000\nrepeat 2\nspacing_us 50000\n", True),
    }
    for name, (text, ok) in plans.items():
        path = tmp_path / f"{name}.txt"
        path.write_text(text)
        target_ok = subprocess.run([str(host_tools / "dlab-replay"), "--plan", str(path), "--dry-run"],
                                   capture_output=True, text=True).returncode == 0
        try:
            parse_plan(text)
            host_ok = True
        except PlanError:
            host_ok = False
        assert (host_ok, target_ok) == (ok, ok), name


def test_plan_builder_never_writes_a_plan_the_target_refuses(tmp_path):
    # Regression: a large --context-us could pull in a burst more than 10 s
    # before the signal; the plan was written and then refused on the target.
    run, _ = failing_run(tmp_path)
    t = run.trials[0]
    cps = run.meta["cycles_per_sec"]
    far = tmp_path / "faults-far.jsonl"
    far.write_text('{"meta": {"fault": "cpu_hog", "priority": 30, "cycles_per_sec": %d}}\n' % cps
                   + '{"action": "cpu_hog_burst", "t_start": %d, "t_end": %d}\n'
                   % (t.t_signal - 12 * cps, t.t_signal + cps // 1000))
    with pytest.raises(PlanError, match="10 s"):
        build_plan(run, load_faults(far), trial=t.trial, context_us=13_000_000)

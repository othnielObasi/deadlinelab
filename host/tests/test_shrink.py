"""dlab shrink: cut a late stop down to its causes, on a simulated e-stop with known answers.

The simulation is the e-stop's timing, simplified: the controller's log call
starts 30 us after the signal; the log server needs 200 us of CPU at fixed
priority 10, so a priority-30 burst pre-empts it; the stop arrives 320 us after
the log call returns. With priority inheritance the burst cannot pre-empt the
server; with the log call after the stop command it is off the path.
"""

import json
import sys
from pathlib import Path

import pytest
from conftest import write_results
from test_deadlines import estop_msg, ev, write_recording
from test_gate import write_wakeups

from dlab import shrink as S
from dlab.cli import main
from dlab.replay import Burst, Plan

ROOT = Path(__file__).resolve().parents[2]
SYSTEM = ROOT / "examples" / "estop-system.toml"
PLAN = Plan(source="estop-fixed", trial=7, deadline_us=5000, repeat=100, spacing_us=50000,
            bursts=[Burst(59, 6059, 30)], original_response_us=6610.0)


def response_us(bursts, variant):
    """The simulated stop's response time."""
    if variant == "log-after-stop":
        return 350.0
    delay = 0
    if variant != "inherit":
        for b in bursts:
            if 30 <= b.start_us < 230:
                delay += b.end_us - b.start_us        # pre-empts the server mid-call
            elif b.start_us < 30 < b.end_us:
                delay += b.end_us - 30                # already running when the call starts
    return 550.0 + delay


def sim_runner(out, source="qnx-target", wake_late_us=150):
    def run(candidate, variant, stem):
        path = out / f"{stem}.jsonl"
        write_results(path, [response_us(candidate.bursts, variant)] * candidate.repeat, source=source)
        wakeups = out / f"wakeups-{stem}.jsonl"
        write_wakeups(wakeups, candidate.repeat, wake_late_us)
        return path, wakeups
    return run


def test_shrink_finds_the_cause_and_its_exact_margins(tmp_path):
    lab = S.shrink(PLAN, sim_runner(tmp_path), tmp_path)
    assert lab.necessary == [Burst(59, 6059, 30)] and lab.sufficient
    assert lab.margins["shortest_late_us"] == 4500 and lab.margins["longest_on_time_us"] == 4450
    assert lab.margins["latest_start_us"] == 209
    assert lab.margins["earliest_start_us"] == -1491
    assert {v: e.outcome for v, (_, e) in lab.config.items()} == {"inherit": "on time", "log-after-stop": "on time"}


def test_reports_for_the_dashboard(tmp_path):
    import tomllib
    system = tomllib.loads(SYSTEM.read_text())
    minimal, margin = S.report(S.shrink(PLAN, sim_runner(tmp_path), tmp_path), system, recorded_events=14)
    assert minimal["verdict"] == "Minimal cause confirmed" and minimal["source"] == "qnx-target"
    assert len(minimal["causing_events"]) == 2 and minimal["recorded_events"] == 14
    assert minimal["causing_events"][0]["evidence"] == "Without it the stop is on time in 10 of 10 replays"
    assert "log-server" in minimal["causing_events"][1]["what"] and "priority inversion" in minimal["conclusion"]
    assert margin["messages"] == [{"message": "Call to log-server", "from": "estop-controller",
                                   "to": "log-server", "margin_us": 4450}]
    assert S.check(tmp_path, minimal) == []


def test_check_catches_a_minimal_cause_that_does_not_match_its_runs(tmp_path):
    import tomllib
    minimal, _ = S.report(S.shrink(PLAN, sim_runner(tmp_path), tmp_path), tomllib.loads(SYSTEM.read_text()), 14)
    minimal["experiments"][1]["late"] = 10            # claim removing the burst did not help
    assert any("the file says 10 of 10" in p for p in S.check(tmp_path, minimal))


def test_a_failure_that_does_not_reproduce_is_refused(tmp_path):
    with pytest.raises(S.ShrinkError, match="does not reproduce"):
        S.shrink(Plan(**{**PLAN.__dict__, "bursts": [Burst(300, 900, 30)]}), sim_runner(tmp_path), tmp_path)


@pytest.mark.parametrize("kw, words", [
    ({"source": "synthetic-test"}, "Not every run was measured on a QNX target"),
    ({"wake_late_us": 1000}, "not a valid experiment"),
])
def test_runs_that_are_not_faithful_qnx_replays_cannot_confirm(tmp_path, kw, words):
    import tomllib
    minimal, _ = S.report(S.shrink(PLAN, sim_runner(tmp_path, **kw), tmp_path), tomllib.loads(SYSTEM.read_text()), 14)
    assert minimal["verdict"] == "Unconfirmed" and words in minimal["reason"]


SIM_SCRIPT = '''
import json, sys
from pathlib import Path
sys.path[:0] = [sys.argv[5], str(Path(sys.argv[5]).parent)]   # the tests, and host/ for dlab
from conftest import write_results
from test_gate import write_wakeups
from test_shrink import response_us
from dlab.replay import load_plan
plan, variant, out, wakeups = load_plan(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
from pathlib import Path
write_results(Path(out), [response_us(plan.bursts, variant)] * plan.repeat, source="qnx-target")
write_wakeups(Path(wakeups), plan.repeat, 150)
'''


def test_cli_runs_each_experiment_through_the_run_command(tmp_path, capsys):
    script = tmp_path / "sim.py"
    script.write_text(SIM_SCRIPT)
    plan_file = tmp_path / "plan.txt"
    plan_file.write_text(PLAN.to_text())
    events = [ev("estop-sensor", 0, 70_000, "send", estop_msg(0x1001, 7)),
              ev("estop-controller", 0, 70_025, "receive", estop_msg(0x1001, 7)),
              ev("estop-actuator", 0, 76_610, "receive", estop_msg(0x1003, 7))]
    rec = write_recording(tmp_path / "rec.dlr", events)
    tests_dir = Path(__file__).parent
    run = f"{sys.executable} {script} {{plan}} {{variant}} {{out}} {{wakeups}} {tests_dir}"
    out = tmp_path / "runs with spaces & symbols"
    assert main(["shrink", "--plan", str(plan_file), "--recording", str(rec), "--run", run,
                 "--system", str(SYSTEM), "-o", str(out)]) == 0
    text = capsys.readouterr().out
    assert "Verdict: Minimal cause confirmed." in text and "01-as-recorded: late in 10 of 10" in text
    minimal = json.loads((out / "minimal-fixed.json").read_text())
    assert minimal["recorded_events"] == 3 + 1 and (out / "margin-fixed.json").exists()
    assert main(["shrink", "--check", str(out / "minimal-fixed.json")]) == 0

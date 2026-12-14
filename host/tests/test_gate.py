"""dlab gate: the evidence gate decides on replays, never on a claim.

Gate folders here are synthetic. Some are labelled source="qnx-target" so
the verdict logic itself can be tested; they live only in tmp_path.
"""

import json

import pytest
from conftest import write_results

from dlab.cli import main
from dlab.gate import GateError, check, evaluate, write_outputs
from dlab.replay import Burst, Plan

LATE, ON_TIME = 6100.0, 600.0


def write_wakeups(path, n, late_us=150, timer="high-resolution", burst_late_us=None):
    rows = [json.dumps({"meta": {"kind": "replay-log", "source": "estop-fixed", "trial": 1839, "repeat": n,
                                 "timer": timer, "tick_ns": 1000000}})]
    burst = late_us if burst_late_us is None else burst_late_us
    rows += [json.dumps({"rep": i, "signal_late_us": late_us, "burst_late_us": burst}) for i in range(1, n + 1)]
    path.write_text("\n".join(rows) + "\n")


def make_gate(tmp_path, variant="inherit", base_late=1.0, var_late=0.0, solo_late=0, smoke=10, blocks=10,
              per_block=100, solo=200, source="qnx-target", complete=True, trial=1839,
              wake_late_us=150, timer="high-resolution", wakeups=True, burst_start_us=None):
    folder = tmp_path / f"gate-{variant}"
    folder.mkdir()

    def put(path, responses, **kw):
        """A replay run's results file, plus its wake-up log as gate-estop.sh keeps it."""
        write_results(path, responses, **kw)
        if wakeups:
            write_wakeups(path.parent / f"wakeups-{path.name}", len(responses), wake_late_us, timer, burst_start_us)

    plan = Plan(source="estop-fixed", trial=trial, deadline_us=5000, repeat=100, spacing_us=50000,
                bursts=[Burst(-300, 5700, 30)], original_response_us=6616.0)
    (folder / "plan.txt").write_text(plan.to_text())

    def arm(n, late_fraction):
        k = round(n * late_fraction)
        return [LATE] * k + [ON_TIME] * (n - k)

    put(folder / "smoke-fixed.jsonl", arm(smoke, base_late), source=source)
    put(folder / f"smoke-{variant}.jsonl", arm(smoke, var_late), source=source)
    order = ["baseline fixed", f"variant {variant}", f"smoke {smoke}", f"blocks {blocks}",
             f"per_block {per_block}", f"solo {solo}"]
    for b in range(1, blocks + 1):
        nn = f"{b:02d}"
        first, second = ("fixed", variant) if b % 2 else (variant, "fixed")
        order.append(f"block {nn} {first} {second}")
        put(folder / f"full-{nn}-fixed.jsonl", arm(per_block, base_late), source=source)
        put(folder / f"full-{nn}-{variant}.jsonl", arm(per_block, var_late), source=source)
    put(folder / f"solo-{variant}.jsonl", [LATE] * solo_late + [ON_TIME] * (solo - solo_late), source=source)
    if complete:
        order.append("complete")
    (folder / "order.txt").write_text("\n".join(order) + "\n")
    return folder


def stage(gate, name):
    return next(s for s in gate["stages"] if s["name"] == name)


def test_a_fix_that_removes_the_failure_is_accepted(tmp_path):
    result = evaluate(make_gate(tmp_path))
    gate = result["gate"]
    assert gate["verdict"] == "Fix accepted"
    assert [s["pass"] for s in gate["stages"]] == [True, True, True, True]
    full = stage(gate, "Full")
    assert (full["trials"], full["baseline_misses"], full["variant_misses"]) == (1000, 1000, 0)
    assert full["variant_rate_high95"] <= 0.005
    assert gate["fix"] == "client-driven-priority" and gate["textbook_fix"] == "Priority inheritance"
    assert (gate["baseline"], gate["variant"]) == ("fix-inherit-before", "fix-inherit")


def test_outputs_are_complete_results_files_the_dashboard_can_read(tmp_path):
    paths = write_outputs(evaluate(make_gate(tmp_path)), tmp_path / "out")
    assert [p.name for p in paths] == ["gate-fix-inherit.json", "results-fix-inherit-before.jsonl",
                                       "results-fix-inherit.jsonl"]
    lines = paths[2].read_text().splitlines()
    meta = json.loads(lines[0])["meta"]
    assert meta["source"] == "qnx-target" and meta["deadline_us"] == 5000 and meta["gate"] == "fix-inherit"
    rows = [json.loads(x) for x in lines[1:]]
    assert [r["trial"] for r in rows] == list(range(1, 1001))      # renumbered, nothing dropped
    assert json.loads(paths[0].read_text())["kind"] == "gate"


def test_a_change_that_does_not_help_is_not_accepted(tmp_path):
    gate = evaluate(make_gate(tmp_path, variant="controller-up", var_late=1.0))["gate"]
    assert gate["verdict"] == "Unconfirmed"
    assert stage(gate, "Full")["pass"] is False
    assert "did not remove the failure" in gate["reason"]


def test_a_real_improvement_short_of_the_bar_is_partial(tmp_path):
    # 10 of 1,000 late after: clearly better than 1,000 of 1,000, but its upper bound is above 0.5%.
    gate = evaluate(make_gate(tmp_path, var_late=0.01))["gate"]
    assert gate["verdict"] == "Partial"
    assert stage(gate, "Full")["pass"] is False


def test_one_late_stop_with_the_fix_alone_fails_solo(tmp_path):
    gate = evaluate(make_gate(tmp_path, solo_late=1))["gate"]
    assert stage(gate, "Solo")["pass"] is False
    assert gate["verdict"] == "Partial"


def test_no_verdict_against_a_failure_that_does_not_reproduce(tmp_path):
    gate = evaluate(make_gate(tmp_path, base_late=0.5))["gate"]
    assert gate["verdict"] == "Unconfirmed"
    assert "reproduces in at least 95%" in gate["reason"]


def test_files_not_measured_on_qnx_cannot_accept_a_fix(tmp_path):
    gate = evaluate(make_gate(tmp_path, source="synthetic-test"))["gate"]
    assert gate["verdict"] == "Unconfirmed" and gate["source"] == "synthetic-test"
    assert "not every file was measured on a qnx target" in gate["reason"].lower()


def test_an_unfinished_gate_is_refused(tmp_path):
    with pytest.raises(GateError, match="did not finish"):
        evaluate(make_gate(tmp_path, complete=False))


def test_a_short_block_is_refused_not_counted(tmp_path):
    folder = make_gate(tmp_path)
    write_results(folder / "full-03-inherit.jsonl", [ON_TIME] * 99, source="qnx-target")
    with pytest.raises(GateError, match="99 replays, 100 expected"):
        evaluate(folder)


def test_a_missing_file_is_refused(tmp_path):
    folder = make_gate(tmp_path)
    (folder / "solo-inherit.jsonl").unlink()
    with pytest.raises(GateError, match="missing"):
        evaluate(folder)


def test_replays_woken_on_the_coarse_tick_are_not_a_valid_experiment(tmp_path):
    # Regression (found on QNX 8.0): on ordinary 1 ms-tick timers a burst could wake a whole
    # tick late and whole runs did not reproduce, yet nothing in the gate checked how the
    # replays were timed. Every run's wake-ups must come from high-resolution timers, never
    # later than half a tick.
    gate = evaluate(make_gate(tmp_path, wake_late_us=1000))["gate"]
    assert stage(gate, "Validity")["pass"] is False
    assert gate["verdict"] == "Unconfirmed" and "1000 us late" in gate["reason"]
    assert gate["replay_timing"]["worst_signal_late_us"] == 1000


def test_a_fix_that_makes_the_hog_wait_is_not_a_timing_fault(tmp_path):
    # Found on QNX 8.0: with priority inheritance the log server outranks the priority-30
    # burst, so the burst thread starts ~500-800 us after its wake-up: it was released on
    # time and then waited for the CPU, which is the fix working. Only the top-priority
    # signal thread's wake-up measures the timer.
    gate = evaluate(make_gate(tmp_path, wake_late_us=180, burst_start_us=813))["gate"]
    assert stage(gate, "Validity")["pass"] is True and gate["verdict"] == "Fix accepted"
    assert gate["replay_timing"]["worst_burst_start_us"] == 813


def test_replays_without_high_resolution_timers_or_logs_are_not_valid(tmp_path):
    gate = evaluate(make_gate(tmp_path, timer="clock_nanosleep (Linux test build)"))["gate"]
    assert stage(gate, "Validity")["pass"] is False and "high-resolution" in gate["reason"]
    (tmp_path / "b").mkdir()
    gate = evaluate(make_gate(tmp_path / "b", wakeups=False))["gate"]
    assert stage(gate, "Validity")["pass"] is False and "no wake-up log" in gate["reason"]


def test_the_gate_reports_how_the_replays_were_timed(tmp_path):
    gate = evaluate(make_gate(tmp_path, wake_late_us=180))["gate"]
    assert gate["verdict"] == "Fix accepted"
    assert gate["replay_timing"] == {"timer": "high-resolution", "worst_signal_late_us": 180,
                                     "worst_burst_start_us": 180, "limit_us": 500, "runs": 23}


def test_a_proposal_for_another_fix_fails_validity(tmp_path):
    proposal = {"kind": "proposal", "chosen": "priority-ceiling", "variant": "ceiling", "trial": 1839}
    gate = evaluate(make_gate(tmp_path), proposal)["gate"]
    assert stage(gate, "Validity")["pass"] is False
    assert gate["verdict"] == "Unconfirmed"


def test_the_proposal_and_textbook_are_carried_into_the_gate(tmp_path):
    proposal = {"kind": "proposal", "chosen": "client-driven-priority", "variant": "inherit", "trial": 1839,
                "proposed_by": "AI diagnostician (claude-opus-5-5)", "diagnosis": "The log server ...",
                "textbook": {"fix": "client-driven-priority"}}
    gate = evaluate(make_gate(tmp_path), proposal)["gate"]
    assert gate["proposed_by"] == "AI diagnostician (claude-opus-5-5)"
    assert gate["textbook_fix"] == "Priority inheritance (same change)"
    assert gate["diagnosis"] == "The log server ..."


def test_who_chose_the_fix_can_be_named_without_a_proposal(tmp_path, capsys):
    folder = make_gate(tmp_path, variant="ceiling")
    assert main(["gate", str(folder), "--proposed-by", "catalogue sweep", "-o", str(tmp_path / "out"), "--json"]) == 0
    gate = json.loads(capsys.readouterr().out)
    assert gate["proposed_by"] == "catalogue sweep" and gate["stages"][0]["pass"] is True


def test_check_catches_a_gate_file_that_claims_more_than_its_evidence(tmp_path):
    folder = make_gate(tmp_path, variant="controller-up", var_late=1.0)
    result = evaluate(folder)
    gate_file = write_outputs(result, tmp_path / "out")[0]
    assert check(result, gate_file) == []
    tampered = json.loads(gate_file.read_text())
    tampered["verdict"] = "Fix accepted"
    gate_file.write_text(json.dumps(tampered))
    assert any("verdict" in p for p in check(result, gate_file))
    assert main(["gate", str(folder), "--check", str(gate_file)]) == 1


def test_cli_exit_codes(tmp_path, capsys):
    out = tmp_path / "out"
    assert main(["gate", str(make_gate(tmp_path)), "-o", str(out)]) == 0
    assert "Verdict: Fix accepted." in capsys.readouterr().out
    (tmp_path / "b").mkdir()
    assert main(["gate", str(make_gate(tmp_path / "b", variant="controller-up", var_late=1.0)), "-o", str(out)]) == 3
    (tmp_path / "c").mkdir()
    assert main(["gate", str(make_gate(tmp_path / "c", complete=False)), "-o", str(out)]) == 2



@pytest.mark.parametrize('mutation', ['empty', 'missing_signal', 'duplicate', 'missing_rep', 'missing_repeat'])
def test_invalid_wakeup_evidence_never_confirms_fix(tmp_path, mutation):
    folder = make_gate(tmp_path)
    path = folder / 'wakeups-smoke-fixed.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if mutation == 'empty':
        rows = rows[:1]
    elif mutation == 'missing_signal':
        rows[1].pop('signal_late_us')
    elif mutation == 'duplicate':
        rows[2]['rep'] = rows[1]['rep']
    elif mutation == 'missing_rep':
        rows[1].pop('rep')
    else:
        rows[0]['meta'].pop('repeat')
    path.write_text('\n'.join(json.dumps(row) for row in rows) + '\n')
    gate = evaluate(folder)['gate']
    assert gate['verdict'] == 'Unconfirmed'
    assert not stage(gate, 'Validity')['pass']



def make_scenario_gate(tmp_path, source='qnx-target'):
    import hashlib

    folder = make_gate(tmp_path, source=source)
    op = dict(component='sender', pid=1, tid=2, sequence=3, destination='svc',
              offset_ns=0, duration_ns=10, payload_hex='01', expected_status=0,
              expected_response_hex='02', expected_state=1)
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[op])
    raw = json.dumps(plan).encode()
    (folder / 'plan.json').write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    config = dict(version=1, scenario_id='brake', baseline='fixed', variant='inherit',
                  deadline_us=5000, tolerance_ns=0, plan_sha256=digest,
                  deadline_operation=dict(component='sender', pid=1, tid=2, sequence=3),
                  arm_config_sha256={'fixed': 'a' * 64, 'inherit': 'b' * 64})
    for path in sorted(folder.glob('*.jsonl')):
        if path.name.startswith('wakeups-'):
            continue
        lines = path.read_text().splitlines()
        rows = [json.loads(line) for line in lines]
        run_id = path.stem
        arm = 'fixed' if run_id.endswith('-fixed') else 'inherit'
        config_sha = config['arm_config_sha256'][arm]
        rows[0]['meta'].update(run_id=run_id, scenario_id='brake', plan_sha256=digest, arm=arm,
                               config_sha256=config_sha, execution_kind='private-stand-in')
        path.write_text('\n'.join(json.dumps(row) for row in rows) + '\n')
        wakeup = path.parent / f'wakeups-{path.name}'
        wakeup_rows = [json.loads(line) for line in wakeup.read_text().splitlines()]
        wakeup_rows[0]['meta'].update(run_id=run_id, scenario_id='brake', plan_sha256=digest, arm=arm,
                                      config_sha256=config_sha, execution_kind='private-stand-in')
        wakeup.write_text('\n'.join(json.dumps(row) for row in wakeup_rows) + '\n')
        observation = dict(op, status=0, response_hex='02', state=1)
        evidence = dict(version=1, scenario_id='brake', run_id=run_id, plan_sha256=digest, arm=arm, config_sha256=config_sha, execution_kind='private-stand-in',
                        trials=[dict(trial=row['trial'], observations=[dict(observation, duration_ns=int(row['response_us'] * 1000))])
                                for row in rows[1:]])
        (folder / f'fidelity-{path.name}.json').write_text(json.dumps(evidence))
    return folder, config


def test_scenario_gate_recomputes_fidelity_but_stand_ins_remain_unconfirmed(tmp_path):
    from dlab.gate import evaluate_scenario
    folder, config = make_scenario_gate(tmp_path)
    result = evaluate_scenario(folder, config)
    assert result['gate']['kind'] == 'scenario-gate'
    assert result['gate']['verdict'] == 'Unconfirmed'
    assert 'equivalence' in result['gate']['reason']
    assert result['gate']['scenario_id'] == 'brake'
    assert result['gate']['plan_sha256'] == config['plan_sha256']


def test_scenario_gate_never_accepts_synthetic_source(tmp_path):
    from dlab.gate import evaluate_scenario
    folder, config = make_scenario_gate(tmp_path, source='synthetic-test')
    assert evaluate_scenario(folder, config)['gate']['verdict'] == 'Unconfirmed'


@pytest.mark.parametrize('mutation', ['wrong_state', 'missing_observations', 'wrong_run', 'wrong_plan', 'reused_block', 'wrong_duration', 'duplicate_json', 'wrong_config'])
def test_scenario_gate_rejects_invalid_or_mixed_evidence(tmp_path, mutation):
    from dlab.gate import evaluate_scenario
    folder, config = make_scenario_gate(tmp_path)
    if mutation == 'wrong_plan':
        (folder / 'plan.json').write_text('{}')
    elif mutation == 'reused_block':
        path = folder / 'order.txt'
        path.write_text(path.read_text().replace('block 02 inherit fixed', 'block 01 inherit fixed'))
    else:
        path = folder / 'fidelity-smoke-fixed.jsonl.json'
        evidence = json.loads(path.read_text())
        if mutation == 'wrong_state':
            evidence['trials'][0]['observations'][0]['state'] = 2
        elif mutation == 'missing_observations':
            evidence['trials'][0]['observations'] = []
        elif mutation == 'wrong_run':
            evidence['run_id'] = 'different-run'
        if mutation == 'wrong_duration':
            evidence['trials'][0]['observations'][0]['duration_ns'] += 1000
        if mutation == 'wrong_config':
            evidence['config_sha256'] = config['arm_config_sha256']['inherit']
        if mutation == 'duplicate_json':
            path.write_text('{"version": 1, "version": 1}')
        else:
            path.write_text(json.dumps(evidence))
    with pytest.raises(GateError):
        evaluate_scenario(folder, config)



def test_scenario_check_compares_complete_recomputed_gate(tmp_path):
    from dlab.gate import check_scenario, evaluate_scenario
    folder, config = make_scenario_gate(tmp_path)
    result = evaluate_scenario(folder, config)
    path = tmp_path / 'gate.json'
    path.write_text(json.dumps(result['gate']))
    assert check_scenario(result, path) == []
    altered = dict(result['gate'], plan_sha256='a' * 64)
    path.write_text(json.dumps(altered))
    assert 'plan_sha256 differs from recomputed evidence' in check_scenario(result, path)
    path.write_text('{"version": 1, "version": 1}')
    with pytest.raises(GateError, match='duplicate'):
        check_scenario(result, path)

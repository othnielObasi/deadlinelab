"""dlab lock / lock-check: an accepted fix becomes a timing regression test."""

import json

import pytest
from conftest import write_results
from test_gate import make_gate, write_wakeups

from dlab.cli import main
from dlab.gate import evaluate, write_outputs
from dlab.lock import LockError, check_lock, make_lock, write_lock

LATE, ON_TIME = 6100.0, 600.0


def accepted_gate(tmp_path, **kw):
    folder = make_gate(tmp_path, **kw)
    gate_file = write_outputs(evaluate(folder), tmp_path / "out")[0]
    return gate_file, folder


def make_check(tmp_path, lock, locked_late=0, sanity_late=None, source="qnx-target", wake_late_us=150,
               complete=True, replays=None, variant=None):
    folder = tmp_path / f"lock-{lock['variant']}"
    folder.mkdir()
    (folder / "plan.txt").write_text(lock["plan"])
    n, s = replays or lock["replays"], lock["sanity"]["replays"]
    sanity_late = s if sanity_late is None else sanity_late
    write_results(folder / "sanity-fixed.jsonl", [LATE] * sanity_late + [ON_TIME] * (s - sanity_late), source=source)
    write_wakeups(folder / "wakeups-sanity-fixed.jsonl", s, wake_late_us)
    v = lock["variant"]
    write_results(folder / f"locked-{v}.jsonl", [LATE] * locked_late + [ON_TIME] * (n - locked_late), source=source)
    write_wakeups(folder / f"wakeups-locked-{v}.jsonl", n, wake_late_us)
    order = [f"variant {variant or v}", f"replays {n}", f"sanity {s}"] + (["complete"] if complete else [])
    (folder / "order.txt").write_text("\n".join(order) + "\n")
    return folder


def test_only_an_accepted_fix_can_be_locked(tmp_path):
    gate_file, folder = accepted_gate(tmp_path)
    lock = make_lock(gate_file, folder)
    assert (lock["fix"], lock["variant"], lock["trial"]) == ("client-driven-priority", "inherit", 1839)
    assert lock["replays"] == 200 and lock["max_late"] == 0 and lock["sanity"]["variant"] == "fixed"
    (tmp_path / "b").mkdir()
    bad_file, bad_folder = accepted_gate(tmp_path / "b", variant="controller-up", var_late=1.0)
    with pytest.raises(LockError, match="only a fix the gate accepted"):
        make_lock(bad_file, bad_folder)


def test_lock_files_hold_the_plan_for_the_target(tmp_path):
    gate_file, folder = accepted_gate(tmp_path)
    json_path, plan_path = write_lock(make_lock(gate_file, folder), tmp_path / "locks")
    assert json_path.name == "trial1839-client-driven-priority.json"
    assert plan_path.read_text().startswith("# DeadlineLab replay plan") and "trial 1839" in plan_path.read_text()


@pytest.fixture
def lock(tmp_path):
    where = tmp_path / "gate"
    where.mkdir()
    gate_file, folder = accepted_gate(where)
    return make_lock(gate_file, folder)


def test_the_fix_holding_passes(tmp_path, lock):
    result = check_lock(lock, make_check(tmp_path, lock))
    assert result["outcome"] == "pass" and result["locked"] == {"replays": 200, "late": 0, "worst_us": 600.0}


def test_the_late_stop_coming_back_fails(tmp_path, lock):
    result = check_lock(lock, make_check(tmp_path, lock, locked_late=3))
    assert result["outcome"] == "fail" and "Regression" in result["reason"] and "3 of 200" in result["reason"]


@pytest.mark.parametrize("kw, words", [
    ({"sanity_late": 5}, "no longer re-creates it"),
    ({"wake_late_us": 1000}, "not a valid test"),
    ({"source": "synthetic-test"}, "Not measured on a QNX target"),
])
def test_a_check_that_cannot_tell_is_inconclusive_not_a_pass(tmp_path, lock, kw, words):
    result = check_lock(lock, make_check(tmp_path, lock, **kw))
    assert result["outcome"] == "inconclusive" and words in result["reason"]


@pytest.mark.parametrize("kw, words", [
    ({"complete": False}, "did not finish"),
    ({"variant": "ceiling"}, "the lock is for"),
])
def test_unusable_check_folders_are_refused(tmp_path, lock, kw, words):
    with pytest.raises(LockError, match=words):
        check_lock(lock, make_check(tmp_path, lock, **kw))


def test_cli_exit_codes(tmp_path, lock, capsys):
    lock_path = tmp_path / "lock.json"
    lock_path.write_text(json.dumps(lock))
    assert main(["lock-check", str(make_check(tmp_path, lock)), "--lock", str(lock_path)]) == 0
    assert "PASS" in capsys.readouterr().out
    (tmp_path / "f").mkdir()
    assert main(["lock-check", str(make_check(tmp_path / "f", lock, locked_late=1)), "--lock", str(lock_path)]) == 1
    (tmp_path / "i").mkdir()
    assert main(["lock-check", str(make_check(tmp_path / "i", lock, sanity_late=0)), "--lock", str(lock_path)]) == 2



def test_lock_rejects_modified_plan_even_if_trial_matches(tmp_path, lock):
    folder = make_check(tmp_path, lock)
    plan_path = folder / "plan.txt"
    plan_path.write_text(plan_path.read_text().replace("lead_us 2000", "lead_us 2001"))
    with pytest.raises(LockError, match="plan.*does not match"):
        check_lock(lock, folder)



def test_scenario_lock_rechecks_complete_evidence_and_rejects_tampering(tmp_path):
    from test_gate import make_scenario_gate
    from dlab.gate import GateError
    from dlab.lock import make_scenario_lock, check_scenario_lock, _scenario_digest

    folder, scenario = make_scenario_gate(tmp_path)
    with pytest.raises(LockError, match='accepted by the recomputed evidence gate'):
        make_scenario_lock(folder, scenario)
    lock = {'kind': 'scenario-lock', 'version': 1, 'name': 'brake-inherit', 'scenario': scenario,
            'scenario_sha256': _scenario_digest(scenario), 'plan_sha256': scenario['plan_sha256'],
            'original_run_ids': ['original-gate-run']}
    assert check_scenario_lock(lock, folder)['outcome'] == 'inconclusive'
    changed = json.loads(json.dumps(lock))
    changed['scenario']['deadline_us'] += 1
    with pytest.raises(LockError, match='configuration digest'):
        check_scenario_lock(changed, folder)
    plan_path = folder / 'plan.json'
    original = plan_path.read_bytes()
    plan_path.write_bytes(original + b' ')
    with pytest.raises(GateError, match='plan digest'):
        check_scenario_lock(lock, folder)
    plan_path.write_bytes(original)
    evidence_path = folder / 'fidelity-smoke-fixed.jsonl.json'
    evidence = json.loads(evidence_path.read_text())
    evidence['run_id'] = 'other-run'
    evidence_path.write_text(json.dumps(evidence))
    with pytest.raises(GateError, match='fidelity'):
        check_scenario_lock(lock, folder)


def test_scenario_lock_rejects_incomplete_evidence(tmp_path):
    from test_gate import make_scenario_gate
    from dlab.gate import GateError
    from dlab.lock import check_scenario_lock, _scenario_digest

    folder, scenario = make_scenario_gate(tmp_path)
    lock = {'kind': 'scenario-lock', 'version': 1, 'name': 'brake-inherit', 'scenario': scenario,
            'scenario_sha256': _scenario_digest(scenario), 'plan_sha256': scenario['plan_sha256'],
            'original_run_ids': ['original-gate-run']}
    (folder / 'fidelity-smoke-fixed.jsonl.json').unlink()
    with pytest.raises(GateError, match='fidelity'):
        check_scenario_lock(lock, folder)



def test_scenario_lock_cannot_confirm_model_only_regression(tmp_path):
    from test_gate import make_scenario_gate
    from dlab.lock import check_scenario_lock, _scenario_digest

    folder, scenario = make_scenario_gate(tmp_path)
    lock = {'kind': 'scenario-lock', 'version': 1, 'name': 'brake-inherit', 'scenario': scenario,
            'scenario_sha256': _scenario_digest(scenario), 'plan_sha256': scenario['plan_sha256'],
            'original_run_ids': ['original-gate-run']}
    path = folder / 'full-01-inherit.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[1]['response_us'] = 6100
    rows[1]['t_arrive'] = rows[1]['t_signal'] + 6100000
    rows[1]['miss'] = True
    path.write_text('\n'.join(json.dumps(row) for row in rows) + '\n')
    evidence_path = folder / 'fidelity-full-01-inherit.jsonl.json'
    evidence = json.loads(evidence_path.read_text())
    evidence['trials'][0]['observations'][0]['duration_ns'] = 6100000
    evidence_path.write_text(json.dumps(evidence))
    assert check_scenario_lock(lock, folder)['outcome'] == 'inconclusive'



def test_scenario_lock_rejects_original_or_invalid_run_ids(tmp_path, monkeypatch):
    from test_gate import make_scenario_gate
    from dlab import gate as gate_module
    from dlab.lock import make_scenario_lock, check_scenario_lock

    folder, scenario = make_scenario_gate(tmp_path)
    evaluation = gate_module.evaluate_scenario(folder, scenario)
    evaluation['gate']['verdict'] = 'Fix accepted'
    evaluation['gate']['source'] = 'qnx-target'
    evaluation['run_ids'] = ['original-1', 'original-2']
    next(stage for stage in evaluation['gate']['stages'] if stage['name'] == 'Validity')['pass'] = True
    monkeypatch.setattr(gate_module, 'evaluate_scenario', lambda *_: evaluation)
    lock = make_scenario_lock(folder, scenario)
    assert lock['original_run_ids'] == ['original-1', 'original-2']
    with pytest.raises(LockError, match='reuses'):
        check_scenario_lock(lock, folder)
    evaluation['run_ids'] = ['new-1', 'new-2']
    assert check_scenario_lock(lock, folder)['outcome'] == 'pass'
    for invalid in ([], ['same', 'same'], ['bad id'], None):
        evaluation['run_ids'] = invalid
        with pytest.raises(LockError, match='run IDs'):
            check_scenario_lock(lock, folder)
    evaluation['run_ids'] = ['new-1']
    lock['original_run_ids'] = []
    with pytest.raises(LockError, match='run IDs'):
        check_scenario_lock(lock, folder)

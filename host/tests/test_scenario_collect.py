import hashlib
import json

import pytest

from dlab.scenario_collect import collect_scenario_run


@pytest.fixture
def fixture(tmp_path):
    op = dict(component='sender', pid=1, tid=2, sequence=3, destination='service', generation=1,
              offset_ns=1000, duration_ns=2000, payload_hex='aa', priority=10, policy=2, expected_status=0,
              expected_response_hex='bb', expected_state=1)
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[op])
    config = {'version': 1, 'services': {'service': {'initial_state': 0, 'transitions': [
        dict(state=0, request_hex='aa', next_state=1, status=0, response_hex='bb')]}},
        'expectations': [dict(component='sender', pid=1, tid=2, sequence=3, response_hex='bb', state=1)]}
    plan_path, config_path = tmp_path / 'plan.json', tmp_path / 'config.json'
    plan_path.write_bytes(json.dumps(plan).encode())
    config_path.write_bytes(json.dumps(config).encode())
    plan_hash = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    config_hash = hashlib.sha256(config_path.read_bytes()).hexdigest()
    scenario = dict(version=1, scenario_id='brake', baseline='before', variant='after', deadline_us=1,
                    tolerance_ns=1000, plan_sha256=plan_hash,
                    arm_config_sha256={'before': config_hash, 'after': 'b' * 64},
                    deadline_operation=dict(component='sender', pid=1, tid=2, sequence=3))
    return plan_path, config_path, scenario


def native_output(request, source='linux-test-build', timer='clock_nanosleep', row='0 1200 2000 1100 0 1 aa bb'):
    parts = request[0].split()
    identity = ' '.join(parts[5:])
    return f'DLAB-STAND-IN-2 {source} {timer} CLOCK_MONOTONIC 1000000000 {identity}\n{row}\n'.encode()


def test_collects_measured_trials_without_upgrading_source(fixture, monkeypatch):
    plan, config, scenario = fixture
    calls = []
    def executor(path, mode, request):
        assert mode == '--private-stand-ins-evidence'
        calls.append(request)
        return native_output(request)
    monkeypatch.setattr('dlab.scenario_collect._run_executor', executor)
    results, wakeups, fidelity = collect_scenario_run(plan, config, scenario, arm='before',
                                                       executor='executor', repeats=2, run_id='run-1')
    result_rows = [json.loads(line) for line in results.splitlines()]
    wake_rows = [json.loads(line) for line in wakeups.splitlines()]
    proof = json.loads(fidelity)
    assert len(calls) == 2
    assert result_rows[0]['meta']['source'] == 'linux-test-build'
    assert result_rows[1] == dict(trial=1, t_signal=1200, t_arrive=3200, response_us=2.0, miss=True)
    assert wake_rows[0]['meta']['timer'] == 'clock_nanosleep'
    assert wake_rows[1] == dict(rep=1, signal_late_us=1, burst_late_us=1)
    assert proof['execution_kind'] == 'private-stand-in'
    assert proof['trials'][0]['observations'][0]['wake_offset_ns'] == 1100


@pytest.mark.parametrize('mutation', ['source', 'identity', 'early', 'missing', 'response', 'config', 'expectation'])
def test_rejects_inconsistent_evidence(fixture, monkeypatch, mutation):
    plan, config, scenario = fixture
    def executor(path, mode, request):
        if mutation == 'source':
            return native_output(request, source='linux-test-build', timer='high-resolution')
        if mutation == 'identity':
            return native_output(request).replace(b'run-1', b'other')
        if mutation == 'early':
            return native_output(request, row='0 1200 2000 999 0 1 aa bb')
        if mutation == 'missing':
            return native_output(request).split(b'\n', 1)[0] + b'\n'
        if mutation == 'response':
            return native_output(request, row='0 1200 2000 1100 0 1 aa cc')
        return native_output(request)
    if mutation == 'config':
        scenario['arm_config_sha256']['before'] = 'c' * 64
    if mutation == 'expectation':
        data = json.loads(config.read_text())
        data['expectations'][0]['state'] = 2
        config.write_text(json.dumps(data))
        scenario['arm_config_sha256']['before'] = hashlib.sha256(config.read_bytes()).hexdigest()
    monkeypatch.setattr('dlab.scenario_collect._run_executor', executor)
    with pytest.raises(ValueError):
        collect_scenario_run(plan, config, scenario, arm='before', executor='executor', repeats=1, run_id='run-1')


def test_aborts_partial_run_when_a_later_trial_fails(fixture, monkeypatch):
    plan, config, scenario = fixture
    count = 0
    def executor(path, mode, request):
        nonlocal count
        count += 1
        if count == 2:
            raise ValueError('executor failed')
        return native_output(request)
    monkeypatch.setattr('dlab.scenario_collect._run_executor', executor)
    with pytest.raises(ValueError, match='executor failed'):
        collect_scenario_run(plan, config, scenario, arm='before', executor='executor', repeats=2, run_id='run-1')



def test_collects_interleaved_experiment_gate_can_read(fixture, monkeypatch, tmp_path):
    from dlab.gate import evaluate_scenario
    from dlab.scenario_collect import collect_scenario_experiment

    plan, baseline, scenario = fixture
    variant = tmp_path / 'variant.json'
    variant.write_bytes(baseline.read_bytes() + b' ')
    scenario['arm_config_sha256']['after'] = hashlib.sha256(variant.read_bytes()).hexdigest()
    monkeypatch.setattr('dlab.scenario_collect._run_executor',
                        lambda path, mode, request: native_output(request))
    folder = collect_scenario_experiment(
        plan, {'before': baseline, 'after': variant}, scenario,
        executor='executor', out_dir=tmp_path / 'experiment',
        authorize_private_stand_ins=True, smoke=1, blocks=2, per_block=1, solo=1)
    assert (folder / 'order.txt').read_text().splitlines()[-3:] == [
        'block 01 before after', 'block 02 after before', 'complete']
    report = evaluate_scenario(folder, scenario)['gate']
    assert report['verdict'] == 'Unconfirmed'
    assert report['source'] == 'linux-test-build'


def test_experiment_failure_leaves_an_incomplete_evidence_directory(fixture, monkeypatch, tmp_path):
    from dlab.scenario_collect import collect_scenario_experiment

    plan, baseline, scenario = fixture
    variant = tmp_path / 'variant.json'
    variant.write_bytes(baseline.read_bytes() + b' ')
    scenario['arm_config_sha256']['after'] = hashlib.sha256(variant.read_bytes()).hexdigest()
    calls = 0
    def executor(path, mode, request):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise ValueError('runner failed')
        return native_output(request)
    monkeypatch.setattr('dlab.scenario_collect._run_executor', executor)
    folder = tmp_path / 'incomplete'
    with pytest.raises(ValueError, match='runner failed'):
        collect_scenario_experiment(plan, {'before': baseline, 'after': variant}, scenario,
                                    executor='executor', out_dir=folder, authorize_private_stand_ins=True,
                                    smoke=1, blocks=1, per_block=1, solo=1)
    assert 'complete' not in (folder / 'order.txt').read_text().splitlines()
    assert (folder / 'smoke-before.jsonl').is_file()
    assert not (folder / 'full-01-before.jsonl').exists()



from test_stand_in_evidence_native import native_executor


def test_collector_receives_real_linux_executor_observations(fixture, native_executor):
    plan, config, scenario = fixture
    data = json.loads(plan.read_text())
    data['operations'][0].update(offset_ns=50000000, duration_ns=1000, priority=0, policy=0)
    plan.write_text(json.dumps(data))
    scenario['plan_sha256'] = hashlib.sha256(plan.read_bytes()).hexdigest()
    scenario['tolerance_ns'] = 500000
    results, wakeups, fidelity = collect_scenario_run(plan, config, scenario, arm='before',
                                                       executor=native_executor, repeats=2, run_id='real-stub')
    result_rows = [json.loads(line) for line in results.splitlines()]
    wake_rows = [json.loads(line) for line in wakeups.splitlines()]
    assert result_rows[0]['meta']['source'] == 'linux-test-build'
    assert len(result_rows) == len(wake_rows) == 3
    assert wake_rows[0]['meta']['timer'] == 'clock_nanosleep'
    assert json.loads(fidelity)['trials'][0]['observations'][0]['response_hex'] == 'bb'

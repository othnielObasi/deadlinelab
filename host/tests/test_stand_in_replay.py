import json
import subprocess

import pytest

from dlab.cli import main
from dlab.stand_in_replay import run_stand_in_replay


@pytest.fixture
def scenario(tmp_path):
    first = dict(component='planner', pid=1, tid=2, sequence=3, destination='map', generation=1,
                 offset_ns=0, duration_ns=100, payload_hex='aa', priority=10, policy=2, expected_status=0)
    second = dict(first, component='controller', pid=4, sequence=5, destination='brake', payload_hex='bb')
    plan = dict(kind='offline-named-service-plan', executable=False, version=1, operations=[first, second])
    config = {'version': 1, 'services': {
        'map': {'initial_state': 0, 'transitions': [dict(state=0, request_hex='aa', next_state=1, status=0, response_hex='11')]},
        'brake': {'initial_state': 2, 'transitions': [dict(state=2, request_hex='bb', next_state=3, status=0, response_hex='22')]},
    }, 'expectations': [
        dict(component='planner', pid=1, tid=2, sequence=3, response_hex='11', state=1),
        dict(component='controller', pid=4, tid=2, sequence=5, response_hex='22', state=3),
    ]}
    executor = tmp_path / 'executor'
    executor.touch()
    return plan, config, executor


def test_concurrent_senders_and_application_fidelity(scenario, monkeypatch, capsys, tmp_path):
    plan, config, executor = scenario
    plan_path, config_path = tmp_path / 'plan.json', tmp_path / 'models.json'
    plan_path.write_text(json.dumps(plan), encoding='utf-8')
    config_path.write_text(json.dumps(config), encoding='utf-8')

    def native(command, **options):
        assert command == [str(executor), '--private-stand-ins']
        assert options['input'].splitlines() == [
            b'DLAB-STAND-IN-1 2 2 2 2', b'2 10', b'2 10', b'0', b'2',
            b'0 0 1 0 aa 11', b'1 2 3 0 bb 22', b'0 0 0 aa', b'1 1 0 bb',
        ]
        return subprocess.CompletedProcess(command, 0, stdout=b'DLAB-STAND-IN-1\n0 0 100 0 1 aa 11\n1 0 100 0 3 bb 22\n')

    monkeypatch.setattr(subprocess, 'run', native)
    args = ['isolated-replay', str(plan_path), '--executor', str(executor), '--stand-ins', str(config_path),
            '--tolerance-ns', '0']
    assert main(args) == 2
    assert 'authorize-private-stand-ins' in capsys.readouterr().err
    assert main([*args, '--authorize-private-stand-ins']) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['kind'] == 'private-stand-in-fidelity' and report['matched'] == 2 and report['complete']
    assert report['observations'][1]['response_hex'] == '22' and report['observations'][1]['state'] == 3


def test_response_and_state_expectations_are_independent_of_model(scenario, monkeypatch):
    plan, config, executor = scenario
    config['expectations'][1].update(response_hex='00', state=9)
    output = b'DLAB-STAND-IN-1\n0 0 100 0 1 aa 11\n1 0 100 0 3 bb 22\n'
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess([], 0, stdout=output))
    result, _ = run_stand_in_replay(plan, config=config, executor=executor, tolerance_ns=0)
    assert result.matched == 1
    assert any('response mismatch' in problem for problem in result.problems)
    assert any('state mismatch' in problem for problem in result.problems)


@pytest.mark.parametrize('problem, message', [
    ('unknown', 'no authorized private stand-in'), ('overlap', 'non-overlapping'),
    ('expectation', 'missing response/state expectation'), ('ambiguous', 'ambiguous transition'),
])
def test_invalid_configuration_rejected_before_launch(scenario, monkeypatch, problem, message):
    plan, config, executor = scenario
    if problem == 'unknown':
        plan['operations'][1]['destination'] = 'unmapped'
    elif problem == 'overlap':
        plan['operations'][1].update(component='planner', pid=1)
    elif problem == 'expectation':
        config['expectations'].pop()
    else:
        rules = config['services']['map']['transitions']
        rules.append(dict(rules[0], next_state=9))
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: pytest.fail('started executor'))
    with pytest.raises(ValueError, match=message):
        run_stand_in_replay(plan, config=config, executor=executor, tolerance_ns=0)

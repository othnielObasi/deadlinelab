import json
import subprocess

import pytest

from dlab.cli import main
from dlab.isolated_replay import run_isolated_replay


@pytest.fixture
def plan():
    operation = dict(component='sender', pid=1, tid=2, sequence=3, destination='service',
                     generation=1, offset_ns=0, duration_ns=100, payload_hex='abcd',
                     priority=10, policy=2, expected_status=0)
    return dict(kind='offline-named-service-plan', executable=False, version=1,
                operations=[operation])


@pytest.fixture
def executor(tmp_path):
    path = tmp_path / 'executor'
    path.touch()
    return path


def test_cli_maps_plan_to_echo_and_compares_actual_observation(plan, executor, tmp_path, monkeypatch, capsys):
    plan_path = tmp_path / 'plan.json'
    plan_path.write_text(json.dumps(plan), encoding='utf-8')

    def echo(command, **options):
        assert command == [str(executor), '--private-echo']
        assert options['input'] == b'DLAB-ECHO-1 1 2 10\n0 abcd\n'
        assert options['timeout'] == 15 and 'shell' not in options
        return subprocess.CompletedProcess(command, 0, stdout=b'DLAB-ECHO-1\n0 5 106 0 abcd\n')

    monkeypatch.setattr(subprocess, 'run', echo)
    args = ['isolated-replay', str(plan_path), '--executor', str(executor),
            '--echo-destination', 'service', '--tolerance-ns', '6']
    assert main(args) == 2
    assert 'authorize-private-echo' in capsys.readouterr().err
    assert main([*args, '--authorize-private-echo']) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['complete'] and report['observations'][0]['duration_ns'] == 106


@pytest.mark.parametrize('changes, error', [
    ({'destination': 'other'}, 'authorized echo mapping'),
    ({'payload_hex': 'h1'}, 'invalid echo payload'),
    ({'offset_ns': 5_000_000_000}, 'within five seconds'),
    ({'expected_status': 5}, 'only supports successful'),
    ({'priority': True}, 'invalid configured scheduling'),
])
def test_invalid_plan_never_launches_executor(plan, executor, monkeypatch, changes, error):
    plan['operations'][0].update(changes)
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kwargs: pytest.fail('executor launched'))
    with pytest.raises(ValueError, match=error):
        run_isolated_replay(plan, destination='service', executor=executor, tolerance_ns=0)


def test_incomplete_output_is_rejected(plan, executor, monkeypatch):
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: subprocess.CompletedProcess([], 0, stdout=b'DLAB-ECHO-1\n'))
    with pytest.raises(ValueError, match='incomplete echo executor output'):
        run_isolated_replay(plan, destination='service', executor=executor, tolerance_ns=0)


def test_fidelity_uses_measured_time(plan, executor, monkeypatch):
    output = b'DLAB-ECHO-1\n0 0 999 0 abcd\n'
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: subprocess.CompletedProcess([], 0, stdout=output))
    result, _ = run_isolated_replay(plan, destination='service', executor=executor, tolerance_ns=0)
    assert result.matched == 0 and 'mismatch' in result.problems[0]



def test_accepts_plan_generated_from_recording(tmp_path, executor, monkeypatch):
    from test_eligibility import load
    from test_replay_plan_offline import sample
    from dlab.replay_plan import build_plan

    plan = build_plan(load(tmp_path, sample()), {'service'}, {1})
    operation = plan['operations'][0]

    def echo(command, **options):
        assert options['input'] == f"DLAB-ECHO-1 1 1 {operation['priority']}\n0 0002\n".encode()
        return subprocess.CompletedProcess(command, 0, stdout=b'DLAB-ECHO-1\n0 0 1000 0 0002\n')

    monkeypatch.setattr(subprocess, 'run', echo)
    result, observations = run_isolated_replay(
        plan, destination='service', executor=executor, tolerance_ns=0,
    )
    assert result.matched == result.expected == 1 and not result.problems
    assert observations[0]['destination'] == operation['destination']

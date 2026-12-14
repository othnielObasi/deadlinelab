from dlab.fidelity import Fidelity
from dlab.replay_experiment import reduce_stand_in_replay


def fixture():
    def operation(seq):
        return dict(component='x', pid=1, tid=1, sequence=seq, destination='s', generation=1,
                    offset_ns=seq * 1000, duration_ns=100, payload_hex='aa', priority=1,
                    policy=1, expected_status=0)
    plan = dict(kind='offline-named-service-plan', executable=False, version=1,
                operations=[operation(0), operation(1), operation(2)])
    config = dict(version=1, services={'s': {}}, expectations=[
        dict(component='x', pid=1, tid=1, sequence=n, response_hex='', state=0) for n in range(3)])
    return plan, config


def test_reduction_runs_selected_plans_with_fidelity_and_unique_ids(monkeypatch):
    plan, config = fixture()
    def replay(candidate, *, config, executor, tolerance_ns):
        indexes = [op['sequence'] for op in candidate['operations']]
        assert len(config['expectations']) == len(indexes)
        rows = [dict(component='x', pid=1, tid=1, sequence=n,
                     duration_ns=101 if 1 in indexes else 99) for n in indexes]
        return Fidelity(len(rows), len(rows), ()), rows
    monkeypatch.setattr('dlab.replay_experiment.run_stand_in_replay', replay)
    result = reduce_stand_in_replay(plan, config, {'0': [], '1': [], '2': ['0']},
                                    target='2', deadline_ns=100, executor='fake', tolerance_ns=10, repeats=2)
    assert result['complete'] and result['retained'] == ['0', '1', '2']
    assert result['verdict'] == 'Unconfirmed' and result['source'] == 'private-stand-in'
    assert len({trial['trial_id'] for trial in result['trials']}) == len(result['trials'])


def test_fidelity_failure_stops_experiment_without_claim(monkeypatch):
    plan, config = fixture()
    monkeypatch.setattr('dlab.replay_experiment.run_stand_in_replay',
                        lambda *a, **kw: (Fidelity(3, 2, ('state mismatch',)), []))
    result = reduce_stand_in_replay(plan, config, {'0': [], '1': [], '2': []},
                                    target='2', deadline_ns=100, executor='fake', tolerance_ns=10)
    assert not result['complete'] and result['verdict'] == 'Unconfirmed'
    assert result['trials'][0]['outcome'] == 'fidelity mismatch'


def test_inconsistent_baseline_is_inconclusive(monkeypatch):
    plan, config = fixture()
    results = iter([101, 99])
    def replay(candidate, **kwargs):
        rows = [dict(component='x', pid=1, tid=1, sequence=2, duration_ns=next(results))]
        return Fidelity(3, 3, ()), rows
    monkeypatch.setattr('dlab.replay_experiment.run_stand_in_replay', replay)
    result = reduce_stand_in_replay(plan, config, {'0': [], '1': [], '2': []},
                                    target='2', deadline_ns=100, executor='fake', tolerance_ns=10)
    assert not result['complete'] and 'inconsistent' in result['reason']



def test_cli_requires_authorization_and_outputs_inconclusive_report(tmp_path, monkeypatch, capsys):
    import json
    from dlab.cli import main

    plan, config = fixture()
    dependencies = {'0': [], '1': [], '2': []}
    paths = []
    for name, data in [('plan', plan), ('config', config), ('dependencies', dependencies)]:
        path = tmp_path / name
        path.write_text(json.dumps(data), encoding='utf-8')
        paths.append(str(path))
    args = ['reduce-private', paths[0], '--stand-ins', paths[1], '--dependencies', paths[2],
            '--target', '2', '--deadline-ns', '100', '--tolerance-ns', '10', '--executor', 'fake']
    assert main(args) == 2
    assert 'authorize-private-stand-ins' in capsys.readouterr().err
    monkeypatch.setattr('dlab.replay_experiment.run_stand_in_replay',
                        lambda *a, **kw: (Fidelity(3, 2, ('state mismatch',)), []))
    assert main([*args, '--authorize-private-stand-ins']) == 1
    report = json.loads(capsys.readouterr().out)
    assert report['verdict'] == 'Unconfirmed' and not report['complete']


def test_budget_exhaustion_keeps_original_selection(monkeypatch):
    plan, config = fixture()
    def replay(candidate, **kwargs):
        rows = [dict(component='x', pid=1, tid=1, sequence=2, duration_ns=101)]
        return Fidelity(3, 3, ()), rows
    monkeypatch.setattr('dlab.replay_experiment.run_stand_in_replay', replay)
    result = reduce_stand_in_replay(plan, config, {'0': [], '1': [], '2': []},
                                    target='2', deadline_ns=100, executor='fake',
                                    tolerance_ns=10, repeats=2, budget=3)
    assert not result['complete'] and result['reason'] == 'experiment budget exhausted'
    assert result['retained'] == ['0', '1', '2']



def test_scenario_commands_expose_recomputed_gate_and_lock(tmp_path, monkeypatch, capsys):
    import json
    from dlab.cli import main

    scenario = tmp_path / 'scenario.json'
    scenario.write_text('{"version": 1}', encoding='utf-8')
    gate = {'verdict': 'Fix accepted', 'scenario_id': 'example'}
    lock = {'kind': 'scenario-lock', 'name': 'example'}
    monkeypatch.setattr('dlab.gate.evaluate_scenario', lambda folder, config: {'gate': gate})
    monkeypatch.setattr('dlab.lock.make_scenario_lock', lambda folder, config: lock)
    monkeypatch.setattr('dlab.lock.check_scenario_lock',
                        lambda loaded, folder: {'outcome': 'fail', 'lock': loaded['name']})
    assert main(['scenario-gate', str(tmp_path), '--scenario', str(scenario)]) == 0
    assert json.loads(capsys.readouterr().out) == gate
    path = tmp_path / 'lock.json'
    assert main(['scenario-lock', str(tmp_path), '--scenario', str(scenario), '--out', str(path)]) == 0
    capsys.readouterr()
    assert json.loads(path.read_text()) == lock
    assert main(['scenario-lock-check', str(tmp_path), '--lock', str(path)]) == 1
    assert json.loads(capsys.readouterr().out)['outcome'] == 'fail'



def test_scenario_collect_cli_requires_authorization(tmp_path, monkeypatch, capsys):
    import json
    from dlab.cli import main
    scenario = tmp_path / 'scenario.json'
    scenario.write_text(json.dumps({'baseline': 'before', 'variant': 'after'}), encoding='utf-8')
    called = []
    def collect(plan, configs, scenario, **kwargs):
        called.append(kwargs)
        if not kwargs['authorize_private_stand_ins']:
            raise ValueError('explicit private stand-in authorization is required')
        return tmp_path / 'run'
    monkeypatch.setattr('dlab.scenario_collect.collect_scenario_experiment', collect)
    args = ['scenario-collect', 'plan.json', '--scenario', str(scenario),
            '--baseline-config', 'before.json', '--variant-config', 'after.json',
            '--executor', 'executor', '--out-dir', str(tmp_path / 'run')]
    assert main(args) == 2
    assert 'authorization' in capsys.readouterr().err
    assert main([*args, '--authorize-private-stand-ins']) == 0
    assert json.loads(capsys.readouterr().out)['complete']
    assert called[-1]['blocks'] == 10 and called[-1]['per_block'] == 100

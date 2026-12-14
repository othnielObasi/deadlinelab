from dlab.fidelity import compare_observations

def test_comparison():
    op = dict(component='x', pid=1, tid=2, sequence=3, offset_ns=100, duration_ns=50, expected_status=0, payload_hex='ab', destination='svc')
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[op])
    obs = dict(op, status=0)
    assert compare_observations(plan, [obs], tolerance_ns=0).ratio == 1
    assert compare_observations(plan, [obs, obs], tolerance_ns=0).ratio == 0
    assert compare_observations(plan, [], tolerance_ns=0).ratio == 0
    assert compare_observations(plan, [dict(obs, duration_ns=51)], tolerance_ns=0).ratio == 0



def test_invalid_observation_identity_cannot_match_planned_operation():
    op = dict(component='x', pid=1, tid=2, sequence=3, offset_ns=100, duration_ns=50,
              expected_status=0, payload_hex='ab', destination='svc')
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[op])
    observations = [dict(op, status=0, pid=True), {'component': 'x'}, {'component': []}]
    result = compare_observations(plan, observations, tolerance_ns=0)
    assert result.matched == 0
    assert sum('invalid observation identity' in problem for problem in result.problems) == 3
    assert any('missing observation' in problem for problem in result.problems)



def test_offline_fidelity_cli(tmp_path, capsys):
    import json
    from dlab.cli import main

    op = dict(component='x', pid=1, tid=2, sequence=3, offset_ns=100, duration_ns=50,
              expected_status=0, payload_hex='ab', destination='svc')
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[op])
    plan_file, observations = tmp_path / 'plan.json', tmp_path / 'observations.json'
    plan_file.write_text(json.dumps(plan), encoding='utf-8')
    args = ['offline-fidelity', str(plan_file), str(observations), '--tolerance-ns', '0']

    def run(rows):
        observations.write_text(json.dumps(rows), encoding='utf-8')
        code = main(args)
        captured = capsys.readouterr()
        return code, captured

    observation = dict(op, status=0)
    code, captured = run([observation])
    assert code == 0 and json.loads(captured.out)['complete']
    code, captured = run([observation, dict(observation, sequence=4)])
    result = json.loads(captured.out)
    assert code == 1 and not result['complete'] and result['matched'] == 1
    code, captured = run([])
    assert code == 1 and 'missing observation' in captured.out
    code, captured = run({})
    assert code == 2 and 'observations must be a JSON array' in captured.err
    plan_file.write_text(json.dumps({**plan, 'operations': []}), encoding='utf-8')
    code, captured = run([])
    assert code == 2 and 'nonempty operations array' in captured.err

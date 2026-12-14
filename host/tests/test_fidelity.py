from dlab.fidelity import compare_observations

def test_comparison():
    op = dict(component='x', pid=1, tid=2, sequence=3, offset_ns=100, duration_ns=50, expected_status=0, payload_hex='ab', destination='svc')
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[op])
    obs = dict(op, status=0)
    assert compare_observations(plan, [obs], tolerance_ns=0).ratio == 1
    assert compare_observations(plan, [obs, obs], tolerance_ns=0).ratio == 0
    assert compare_observations(plan, [], tolerance_ns=0).ratio == 0
    assert compare_observations(plan, [dict(obs, duration_ns=51)], tolerance_ns=0).ratio == 0

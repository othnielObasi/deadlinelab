import pytest

from dlab.stand_in_replay import _compile_services


def test_workers_and_service_time_are_carried_to_native_request():
    services = {'map': {'initial_state': 0, 'workers': 2, 'transitions': [
        dict(state=0, request_hex='aa', next_state=0, status=0, response_hex='bb', service_ns=15_000_000),
    ]}}
    indices, initial, rules = _compile_services(services)
    assert indices == {'map': 0}
    assert initial == ['0 2']
    assert rules == ['0 0 0 0 aa bb 15000000']


@pytest.mark.parametrize('field, value', [('workers', 0), ('workers', 9), ('workers', True),
                                          ('service_ns', -1), ('service_ns', 50_000_001), ('service_ns', True)])
def test_invalid_worker_or_service_time_is_rejected(field, value):
    rule = dict(state=0, request_hex='aa', next_state=0, status=0, response_hex='bb')
    model = dict(initial_state=0, transitions=[rule])
    (model if field == 'workers' else rule)[field] = value
    with pytest.raises(ValueError):
        _compile_services({'map': model})



def test_active_worker_state_and_explicit_scheduling_are_encoded():
    model = {'initial_state': 0, 'workers': 2, 'state_mode': 'active_workers',
             'worker_policy': 2, 'worker_priority': 20, 'worker_cpu': 1,
             'transitions': [dict(state=0, request_hex='aa', next_state=0, status=0, response_hex='')]}
    assert _compile_services({'map': model})[1] == ['0 2 2 20 1 1']
    del model['worker_cpu']
    with pytest.raises(ValueError):
        _compile_services({'map': model})


def test_active_worker_state_without_explicit_scheduling():
    model = {'initial_state': 0, 'workers': 2, 'state_mode': 'active_workers',
             'transitions': [dict(state=0, request_hex='aa', next_state=0, status=0, response_hex='')]}
    assert _compile_services({'map': model})[1] == ['0 2 1']



def test_sender_affinity_is_encoded_and_conflicting_or_invalid_cpu_is_rejected():
    from dlab.stand_in_replay import _compile_operations
    operation = dict(component='planner', pid=1, tid=2, sequence=3, destination='map', generation=1,
                     offset_ns=0, duration_ns=100, payload_hex='aa', priority=45, policy=2,
                     expected_status=0, cpu=0)
    identity = ('planner', 1, 2, 3)
    schedules, _, _ = _compile_operations([operation], {'map': 0}, {identity: ('', 1)})
    assert schedules == ['2 45 0']
    operation['cpu'] = 32
    with pytest.raises(ValueError, match='sender CPU'):
        _compile_operations([operation], {'map': 0}, {identity: ('', 1)})

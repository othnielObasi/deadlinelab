import pytest

from dlab.stand_in_replay import run_stand_in_replay


def example():
    op = dict(component='client', pid=1, tid=2, sequence=3, destination='map', generation=1,
              offset_ns=0, duration_ns=100, payload_hex='aa', priority=10, policy=2,
              expected_status=0, expected_response_hex='11', expected_state=1)
    plan = dict(kind='offline-named-service-plan', executable=False, version=1, operations=[op])
    config = {'version': 1, 'services': {
        'map': {'initial_state': 0, 'transitions': [
            dict(state=0, request_hex='aa', next_state=1, status=0, response_hex='11')]}
    }, 'expectations': [dict(component='client', pid=1, tid=2, sequence=3, response_hex='11', state=1)]}
    return plan, config


@pytest.mark.parametrize('field, value', [('response_hex', '22'), ('state', 7)])
def test_conflicting_plan_and_config_expectations_fail_before_execution(monkeypatch, field, value):
    plan, config = example()
    config['expectations'][0][field] = value
    monkeypatch.setattr('dlab.stand_in_replay._run_executor',
                        lambda *args, **kwargs: pytest.fail('executor must not be launched'))
    with pytest.raises(ValueError, match='expectation.*plan'):
        run_stand_in_replay(plan, config=config, executor='unused', tolerance_ns=0)


def test_consistent_plan_expectations_remain_checked(monkeypatch):
    plan, config = example()
    monkeypatch.setattr('dlab.stand_in_replay._run_executor', lambda *args, **kwargs:
                        b'DLAB-STAND-IN-1\n0 0 100 0 1 aa 11\n')
    result, _ = run_stand_in_replay(plan, config=config, executor='unused', tolerance_ns=0)
    assert result.expected == result.matched == 1
    assert not result.problems


def test_legacy_plan_without_embedded_expectations_uses_independent_config(monkeypatch):
    plan, config = example()
    del plan['operations'][0]['expected_response_hex']
    del plan['operations'][0]['expected_state']
    monkeypatch.setattr('dlab.stand_in_replay._run_executor', lambda *args, **kwargs:
                        b'DLAB-STAND-IN-1\n0 0 100 0 1 aa 11\n')
    result, _ = run_stand_in_replay(plan, config=config, executor='unused', tolerance_ns=0)
    assert result.expected == result.matched == 1
    assert not result.problems

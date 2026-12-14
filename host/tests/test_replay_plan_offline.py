import pytest
from test_eligibility import rows, load
from dlab.replay_plan import build_plan
from dlab.results import ResultFormatError


def sample():
    data = rows()
    data[0]['meta']['cycles_per_sec'] = 1000000
    data[2]['policy'] = 1
    return data


def test_plan(tmp_path):
    plan = build_plan(load(tmp_path, sample()), {'service'}, {1})
    assert not plan['executable']
    op = plan['operations'][0]
    assert op['duration_ns'] == 1000 and op['offset_ns'] == 0
    assert op['payload_hex'] == '0002' and op['policy'] == 1

@pytest.mark.parametrize('policy', [None, 2])
def test_policy_required(tmp_path, policy):
    data = sample()
    if policy is None: del data[2]['policy']
    else: data[2]['policy'] = policy
    with pytest.raises(ValueError): build_plan(load(tmp_path,data), {'service'}, {1})

@pytest.mark.parametrize('policy', [True, -2, 2147483648])
def test_policy_invalid(tmp_path, policy):
    data = sample(); data[2]['policy'] = policy
    with pytest.raises(ResultFormatError): load(tmp_path,data)


def test_reverse_time(tmp_path):
    data = sample(); data[3]['t'] = 0
    with pytest.raises(ValueError): build_plan(load(tmp_path,data), {'service'}, {1})

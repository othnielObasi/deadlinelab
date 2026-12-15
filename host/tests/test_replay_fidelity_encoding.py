import pytest

from dlab.fidelity import compare_observations


@pytest.mark.parametrize('field, invalid', [
    ('payload_hex', 'zz'), ('payload_hex', 'a'), ('payload_hex', '00' * 1025),
    ('expected_response_hex', 'gg'), ('expected_response_hex', 'a'),
    ('destination', ''),
])
def test_invalid_plan_fields_cannot_produce_complete_fidelity(field, invalid):
    op = dict(component='client', pid=1, tid=2, sequence=3, offset_ns=10, duration_ns=5,
              expected_status=0, payload_hex='ab', destination='service', expected_response_hex='cd')
    op[field] = invalid
    observation = dict(op, status=0, response_hex=op['expected_response_hex'])
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[op])
    with pytest.raises(ValueError, match='invalid'):
        compare_observations(plan, [observation], tolerance_ns=0)

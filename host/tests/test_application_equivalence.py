import copy

import pytest

from dlab.application_equivalence import compare_application_equivalence


def evidence():
    spec = {'kind': 'application-equivalence-spec', 'version': 1, 'scenario_id': 'adas',
            'timing_tolerance_ns': 20, 'cases': [
                {'case_id': 'q1', 'request_hex': '0102',
                 'state_fields': {'road': 'response-derived', 'brake': 'application-output'}}]}
    row = {'case_id': 'q1', 'request_hex': '0102', 'response_hex': '50', 'status': 0,
           'start_tick': 100, 'end_tick': 200,
           'state': {'road': {'origin': 'response-derived', 'value': 80},
                     'brake': {'origin': 'application-output', 'value': False}}}
    app = {'kind': 'application-observations', 'version': 1, 'source': 'qnx-target',
           'scenario_id': 'adas', 'run_id': 'app-1', 'clock': 'ClockCycles',
           'ticks_per_second': 1_000_000_000, 'observations': [row]}
    model = copy.deepcopy(app)
    model.update(kind='stand-in-observations', run_id='model-1', clock='CLOCK_MONOTONIC')
    return spec, app, model


def test_equal_observations_are_scoped_to_supplied_cases():
    spec, app, model = evidence()
    result = compare_application_equivalence(spec, app, model)
    assert result['matched_all_cases'] and result['matched'] == 1
    assert result['verdict'] == 'Unconfirmed'
    assert result['application_run_id'] != result['stand_in_run_id']


@pytest.mark.parametrize('change, reason', [
    ('request', 'request mismatch'), ('response', 'response mismatch'),
    ('status', 'status mismatch'), ('state', 'state mismatch: brake'),
    ('duration', 'duration mismatch'),
])
def test_mismatched_observations_cannot_match(change, reason):
    spec, app, model = evidence()
    row = model['observations'][0]
    if change == 'request': row['request_hex'] = 'ff'
    if change == 'response': row['response_hex'] = 'ff'
    if change == 'status': row['status'] = 1
    if change == 'state': row['state']['brake']['value'] = True
    if change == 'duration': row['end_tick'] += 21
    result = compare_application_equivalence(spec, app, model)
    assert not result['matched_all_cases'] and reason in result['problems'][0]


@pytest.mark.parametrize('change, reason', [
    ('empty', 'missing or unexpected observations'), ('duplicate', 'missing or unexpected observations'),
    ('source', 'invalid provenance'), ('state_missing', 'missing response-derived observation'),
    ('state_origin', 'missing response-derived observation'), ('timestamp', 'invalid timestamps'),
    ('same_run', 'independent run IDs'), ('clock', 'unsupported clock'),
    ('state_bool_int', 'invalid state value'),
])
def test_incomplete_or_unreliable_evidence_is_rejected(change, reason):
    spec, app, model = evidence()
    row = model['observations'][0]
    if change == 'empty': model['observations'] = []
    if change == 'duplicate': model['observations'].append(copy.deepcopy(row))
    if change == 'source': model['source'] = 'linux-test-build'
    if change == 'state_missing': row['state'].pop('road')
    if change == 'state_origin': row['state']['road']['origin'] = 'instrumentation'
    if change == 'timestamp': row['end_tick'] = 99
    if change == 'same_run': model['run_id'] = app['run_id']
    if change == 'clock': model['clock'] = 'unknown'
    if change == 'state_bool_int': row['state']['road']['value'] = []
    with pytest.raises(ValueError, match=reason):
        compare_application_equivalence(spec, app, model)


def test_clock_frequencies_are_applied_before_comparison():
    spec, app, model = evidence()
    app['ticks_per_second'] = 1_000_000
    app['observations'][0].update(start_tick=10, end_tick=12)
    model['observations'][0].update(start_tick=100, end_tick=2100)
    assert compare_application_equivalence(spec, app, model)['matched_all_cases']


def test_bool_state_does_not_equal_integer_state():
    spec, app, model = evidence()
    model['observations'][0]['state']['brake']['value'] = 0
    result = compare_application_equivalence(spec, app, model)
    assert not result['matched_all_cases']
    assert 'state mismatch: brake' in result['problems'][0]



@pytest.mark.parametrize('which', ['state_origin', 'clock'])
def test_malformed_collection_fields_fail_with_value_error(which):
    spec, app, model = evidence()
    if which == 'state_origin':
        spec['cases'][0]['state_fields']['road'] = []
    else:
        app['clock'] = []
    with pytest.raises(ValueError):
        compare_application_equivalence(spec, app, model)



def test_cli_compares_independent_evidence_and_fails_on_mismatch(tmp_path, capsys):
    import json
    from dlab.cli import main

    spec, app, model = evidence()
    paths = []
    for name, content in [('spec', spec), ('application', app), ('model', model)]:
        path = tmp_path / name
        path.write_text(json.dumps(content), encoding='utf-8')
        paths.append(str(path))
    args = ['application-equivalence', '--spec', paths[0], '--application', paths[1], '--stand-in', paths[2]]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)['matched_all_cases']
    model['observations'][0]['response_hex'] = 'ff'
    (tmp_path / 'model').write_text(json.dumps(model), encoding='utf-8')
    assert main(args) == 1
    assert 'response mismatch' in capsys.readouterr().out
    (tmp_path / 'model').write_text('{"version":1,"version":1}', encoding='utf-8')
    assert main(args) == 2
    assert 'duplicate' in capsys.readouterr().err



def test_recording_derived_state_can_be_compared():
    spec, app, model = evidence()
    spec['cases'][0]['state_fields']['brake'] = 'recording-derived'
    app['observations'][0]['state']['brake']['origin'] = 'recording-derived'
    model['observations'][0]['state']['brake']['origin'] = 'recording-derived'
    assert compare_application_equivalence(spec, app, model)['matched_all_cases']



def test_state_fields_allow_distinct_truthful_origins():
    spec, app, model = evidence()
    spec['cases'][0]['state_fields']['brake'] = {
        'application': 'recording-derived', 'stand_in': 'instrumentation'}
    app['observations'][0]['state']['brake']['origin'] = 'recording-derived'
    model['observations'][0]['state']['brake']['origin'] = 'instrumentation'
    assert compare_application_equivalence(spec, app, model)['matched_all_cases']



def test_interarrival_timing_difference_rejects_match():
    spec, app, model = evidence()
    from copy import deepcopy
    case = deepcopy(spec['cases'][0]); case.update(case_id='q2')
    spec['cases'].append(case)
    spec['timing_pairs'] = [{'earlier': 'q1', 'later': 'q2', 'tolerance_ns': 50}]
    for capture in (app, model):
        row = deepcopy(capture['observations'][0])
        row.update(case_id='q2', start_tick=200, end_tick=300)
        capture['observations'].append(row)
    model['observations'][1].update(start_tick=300, end_tick=400)
    report = compare_application_equivalence(spec, app, model)
    assert not report['matched_all_cases']
    assert any('interarrival timing mismatch' in problem for problem in report['problems'])

"""Compare explicitly selected observations from an application and a stand-in.

The result describes only the supplied cases. It cannot verify unobserved
application state, establish general equivalence, or accept a corrective fix.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping


MAX_CASES = 10000
MAX_PAYLOAD_BYTES = 1024
MAX_STATE_FIELDS = 64
MAX_TICKS = 2**64 - 1
MAX_TOLERANCE_NS = 500_000
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z')
HEX = re.compile(r'(?:[0-9a-f]{2})*\Z')
STATE_ORIGINS = {'response-derived', 'recording-derived', 'application-output', 'instrumentation'}


def _name(value, label):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError(f'invalid {label}')
    return value


def _bytes(value, label):
    if not isinstance(value, str) or len(value) > 2 * MAX_PAYLOAD_BYTES or not HEX.fullmatch(value):
        raise ValueError(f'invalid {label}')
    return value


def _digest(value):
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    except (TypeError, ValueError) as exc:
        raise ValueError(f'evidence is not valid JSON data: {exc}') from exc
    return hashlib.sha256(encoded).hexdigest()


def _cases(spec):
    if (not isinstance(spec, Mapping) or spec.get('kind') != 'application-equivalence-spec'
            or type(spec.get('version')) is not int or spec['version'] != 1):
        raise ValueError('unsupported application-equivalence specification')
    scenario = _name(spec.get('scenario_id'), 'scenario ID')
    tolerance = spec.get('timing_tolerance_ns')
    if type(tolerance) is not int or not 0 <= tolerance <= MAX_TOLERANCE_NS:
        raise ValueError('timing tolerance must be an integer between 0 and 500000 ns')
    rows = spec.get('cases')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CASES:
        raise ValueError('specification must contain 1 to 10000 cases')
    cases = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError('invalid case')
        case_id = _name(row.get('case_id'), 'case ID')
        if case_id in cases:
            raise ValueError('duplicate case ID in specification')
        _bytes(row.get('request_hex'), 'case request')
        fields = row.get('state_fields')
        if not isinstance(fields, Mapping) or not 1 <= len(fields) <= MAX_STATE_FIELDS:
            raise ValueError(f'{case_id}: at least one observed state field is required')
        for field, origin in fields.items():
            _name(field, 'state field')
            if isinstance(origin, str):
                origins = [origin]
            elif isinstance(origin, Mapping) and set(origin) == {'application', 'stand_in'}:
                origins = list(origin.values())
            else:
                raise ValueError(f'{case_id}: invalid state origin')
            if any(not isinstance(value, str) or value not in STATE_ORIGINS for value in origins):
                raise ValueError(f'{case_id}: invalid state origin')
        cases[case_id] = row
    pairs = spec.get('timing_pairs', [])
    if not isinstance(pairs, list) or len(pairs) > MAX_CASES:
        raise ValueError('invalid input timing comparisons')
    seen_pairs = set()
    for pair in pairs:
        if not isinstance(pair, Mapping):
            raise ValueError('invalid input timing comparison')
        earlier, later, limit = pair.get('earlier'), pair.get('later'), pair.get('tolerance_ns')
        if (not isinstance(earlier, str) or not isinstance(later, str) or earlier == later
                or earlier not in cases or later not in cases or (earlier, later) in seen_pairs
                or type(limit) is not int or not 0 <= limit <= MAX_TOLERANCE_NS):
            raise ValueError('invalid input timing comparison')
        seen_pairs.add((earlier, later))
    return scenario, tolerance, cases, pairs


def _capture(capture, kind, scenario, cases):
    if (not isinstance(capture, Mapping) or capture.get('kind') != kind
            or type(capture.get('version')) is not int or capture['version'] != 1):
        raise ValueError(f'unsupported {kind} capture')
    if capture.get('source') != 'qnx-target' or capture.get('scenario_id') != scenario:
        raise ValueError(f'{kind}: invalid provenance or scenario')
    run_id = _name(capture.get('run_id'), 'run ID')
    if not isinstance(capture.get('clock'), str) or capture['clock'] not in {'CLOCK_MONOTONIC', 'ClockCycles'}:
        raise ValueError(f'{kind}: unsupported clock')
    frequency = capture.get('ticks_per_second')
    if type(frequency) is not int or not 1 <= frequency <= 10**12:
        raise ValueError(f'{kind}: invalid clock frequency')
    if capture['clock'] == 'CLOCK_MONOTONIC' and frequency != 1_000_000_000:
        raise ValueError(f'{kind}: monotonic timestamps must use nanoseconds')
    rows = capture.get('observations')
    if not isinstance(rows, list) or len(rows) != len(cases):
        raise ValueError(f'{kind}: missing or unexpected observations')
    indexed = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError(f'{kind}: invalid observation')
        case_id = _name(row.get('case_id'), 'observation case ID')
        if case_id not in cases or case_id in indexed:
            raise ValueError(f'{kind}: unexpected or duplicate case {case_id}')
        _bytes(row.get('request_hex'), 'observed request')
        _bytes(row.get('response_hex'), 'observed response')
        if type(row.get('status')) is not int or not -(2**31) <= row['status'] < 2**31:
            raise ValueError(f'{kind}: invalid status')
        start, end = row.get('start_tick'), row.get('end_tick')
        if (type(start) is not int or type(end) is not int or not 0 <= start <= end <= MAX_TICKS):
            raise ValueError(f'{kind}: invalid timestamps for {case_id}')
        state = row.get('state')
        if not isinstance(state, Mapping):
            raise ValueError(f'{kind}: missing state for {case_id}')
        for field, origins in cases[case_id]['state_fields'].items():
            origin = origins if isinstance(origins, str) else origins[
                'application' if kind == 'application-observations' else 'stand_in']
            observed = state.get(field)
            if not isinstance(observed, Mapping) or observed.get('origin') != origin or 'value' not in observed:
                raise ValueError(f'{kind}: missing {origin} observation {field} for {case_id}')
            value = observed['value']
            if not (type(value) in (int, bool, str) and len(str(value)) <= 1024):
                raise ValueError(f'{kind}: invalid state value {field} for {case_id}')
        indexed[case_id] = row
    return run_id, frequency, indexed


def compare_application_equivalence(spec, application, stand_in):
    """Compare request, response, status, duration and declared observed state.

    Durations are derived independently from each capture's own raw ticks and
    clock frequency. All declared cases must occur exactly once in both runs.
    """
    scenario, tolerance, cases, pairs = _cases(spec)
    app_run, app_frequency, app_rows = _capture(application, 'application-observations', scenario, cases)
    model_run, model_frequency, model_rows = _capture(stand_in, 'stand-in-observations', scenario, cases)
    if app_run == model_run:
        raise ValueError('application and stand-in captures must use independent run IDs')
    findings = []
    matched = 0
    per_case = []
    for case_id, case in cases.items():
        app, model = app_rows[case_id], model_rows[case_id]
        problems = []
        if app['request_hex'] != case['request_hex'] or model['request_hex'] != case['request_hex']:
            problems.append('request mismatch')
        if app['response_hex'] != model['response_hex']:
            problems.append('response mismatch')
        if app['status'] != model['status']:
            problems.append('status mismatch')
        for field in case['state_fields']:
            app_value = app['state'][field]['value']
            model_value = model['state'][field]['value']
            if type(app_value) is not type(model_value) or app_value != model_value:
                problems.append(f'state mismatch: {field}')
        app_ns = (app['end_tick'] - app['start_tick']) * 1_000_000_000 // app_frequency
        model_ns = (model['end_tick'] - model['start_tick']) * 1_000_000_000 // model_frequency
        if abs(app_ns - model_ns) > tolerance:
            problems.append('duration mismatch')
        if not problems:
            matched += 1
        findings.extend(f'{case_id}: {problem}' for problem in problems)
        per_case.append({'case_id': case_id, 'application_duration_ns': app_ns,
                         'stand_in_duration_ns': model_ns, 'problems': problems})
    intervals = []
    for pair in pairs:
        earlier, later = pair['earlier'], pair['later']
        app_delta = (app_rows[later]['start_tick'] - app_rows[earlier]['start_tick']) * 1_000_000_000 // app_frequency
        model_delta = (model_rows[later]['start_tick'] - model_rows[earlier]['start_tick']) * 1_000_000_000 // model_frequency
        if app_delta < 0 or model_delta < 0 or abs(app_delta - model_delta) > pair['tolerance_ns']:
            findings.append(f'{earlier} -> {later}: interarrival timing mismatch')
        intervals.append({'earlier': earlier, 'later': later, 'application_ns': app_delta,
                          'stand_in_ns': model_delta, 'tolerance_ns': pair['tolerance_ns']})
    return {
        'kind': 'application-equivalence-comparison', 'version': 1,
        'scenario_id': scenario, 'application_run_id': app_run, 'stand_in_run_id': model_run,
        'spec_sha256': _digest(spec), 'application_sha256': _digest(application),
        'stand_in_sha256': _digest(stand_in), 'cases': len(cases), 'matched': matched,
        'matched_all_cases': matched == len(cases) and not findings, 'verdict': 'Unconfirmed',
        'reason': 'The comparison covers only the supplied observations and declared state fields.',
        'problems': findings, 'observations': per_case, 'input_intervals': intervals,
    }

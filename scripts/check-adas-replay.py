"""Compare one directly driven ADAS map server with a QNX stand-in run."""
import hashlib
import json
import sys
from pathlib import Path

from dlab.application_equivalence import compare_application_equivalence
from dlab.recording import inspect, load_recording

BASE = Path(__file__).resolve().parents[1] / 'evidence' / 'adas-replay'
CASE = 'same-map-query'
FIELDS = ('speed_limit_kph', 'lanes', 'curvature')


def unique(events, label):
    if len(events) != 1:
        raise ValueError(f'{label}: expected exactly one event, got {len(events)}')
    return events[0]


def compare(worker_count, native_stem):
    folder = BASE / f'actual-same-input-{worker_count}'
    path = folder / 'recording.dlr'
    recording = load_recording(path)
    if not inspect(recording).complete or recording.meta.get('source') != 'qnx-target':
        raise ValueError('actual application recording is incomplete or not QNX')
    cps = recording.meta.get('cycles_per_sec')
    if type(cps) is not int or cps <= 0:
        raise ValueError('actual recording clock frequency is missing')
    client = [ev for ev in recording.events if ev.component == 'adas-real-client']
    query = unique([e for e in client if e.kind == 'send' and e.type == 0x301], 'query send')
    tile = unique([e for e in client if e.kind == 'send' and e.type == 0x302], 'tile send')
    def completion(event):
        return unique([e for e in client if e.kind == 'send_done' and e.pid == event.pid
                       and e.tid == event.tid and e.id == event.id and e.seq > event.seq], 'send completion')
    query_done, tile_done = completion(query), completion(tile)
    if (not all(e.payload_complete for e in (query, tile, query_done, tile_done))
            or query.destination != ('name_open', 'adas/map') or tile.destination != query.destination
            or not tile.t <= query.t <= tile_done.t or not query.t <= query_done.t
            or query_done.status != 0 or tile_done.status != 0 or len(query_done.payload) != 12):
        raise ValueError('actual request/reply events are incomplete or inconsistent')

    events = sorted((e for e in recording.events if e.component == 'map-server'
                     and e.kind in ('receive', 'reply')), key=lambda e: e.t)
    if any(a.t == b.t for a, b in zip(events, events[1:])):
        raise ValueError('simultaneous server event ordering is ambiguous')
    active, observations, tile_observations = {}, [], []
    for event in events:
        if event.kind == 'receive' and event.status == 0:
            continue  # channel pulse, not an active request
        if event.kind == 'receive':
            key = (event.pid, event.status)
            if event.status < 0 or key in active:
                raise ValueError('invalid server receive')
            active[key] = event
            if event.payload == query.payload:
                observations.append((event, len(active)))
            if event.payload == tile.payload:
                tile_observations.append((event, len(active)))
        else:
            key = (event.pid, event.id)
            if key not in active or active[key].tid != event.tid or event.status != 0:
                raise ValueError('unmatched server reply')
            if active[key].payload == query.payload and event.payload != query_done.payload:
                raise ValueError('server reply differs from independently recorded client response')
            if active[key].payload == tile.payload and event.payload != tile_done.payload:
                raise ValueError('tile reply differs from independently recorded client response')
            del active[key]
    if active:
        raise ValueError('server capture ends with active requests')
    received, active_count = unique(observations, 'server query receive')
    tile_received, tile_active = unique(tile_observations, 'server tile receive')
    if not query.t <= received.t <= query_done.t:
        raise ValueError('query receive is outside client request duration')
    if not tile.t <= tile_received.t <= tile_done.t:
        raise ValueError('tile receive is outside client request duration')
    with path.open('rb') as stream:
        raw_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    model_stem = Path(native_stem)
    native_output = model_stem.with_suffix('.output.txt').read_bytes()
    protocol_input = model_stem.with_suffix('.input.txt').read_bytes()
    plan_bytes = model_stem.with_suffix('.plan.json').read_bytes()
    config_bytes = model_stem.with_suffix('.config.json').read_bytes()
    header, *rows = native_output.decode('ascii').splitlines()
    header, request_header = header.split(), protocol_input.decode('ascii').splitlines()[0].split()
    if (len(header) != 10 or header[:5] != ['DLAB-STAND-IN-2', 'qnx-target', 'high-resolution',
                                            'CLOCK_MONOTONIC', '1000000000']
            or len(request_header) != 10 or header[5:] != request_header[5:]
            or header[8] != hashlib.sha256(plan_bytes).hexdigest()
            or header[9] != hashlib.sha256(config_bytes).hexdigest()):
        raise ValueError('invalid target source, identity, plan, or configuration')
    plan, config = json.loads(plan_bytes), json.loads(config_bytes)
    original_path = BASE / 'bug' / 'adas.dlr'
    with original_path.open('rb') as stream:
        original_digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    original = load_recording(original_path)
    if (original.meta.get('source') != 'qnx-target' or not inspect(original).complete
            or plan.get('source_recording_sha256') != original_digest):
        raise ValueError('stand-in plan does not match the original QNX recording')
    source_query = unique([event for event in original.events if event.component == 'planner'
                           and event.kind == 'send' and event.payload == query.payload], 'original query')
    source_tile = unique([event for event in original.events if event.component == 'hmi'
                          and event.kind == 'send' and event.payload == tile.payload], 'original tile')
    frequency = original.meta.get('cycles_per_sec')
    if (type(frequency) is not int or frequency <= 0 or source_tile.t > source_query.t
            or not source_query.payload_complete or not source_tile.payload_complete
            or plan.get('query_offset_ns') != (source_query.t - source_tile.t) * 1_000_000_000 // frequency):
        raise ValueError('stand-in plan input timing differs from the original recording')
    if (plan.get('query_request_hex') != query.payload.hex() or plan.get('tile_request_hex') != tile.payload.hex()
            or config.get('state_mode') != 'active_workers' or config.get('workers') != worker_count
            or config.get('query_sender_priority') != query.sender_priority
            or config.get('tile_sender_priority') != tile.sender_priority):
        raise ValueError('stand-in request, concurrency, or scheduling differs from actual application')
    def model_row(payload):
        matches = [line.split() for line in rows if len(line.split()) == 8 and line.split()[6] == payload.hex()]
        return unique(matches, 'stand-in operation')
    target_row, tile_row = model_row(query.payload), model_row(tile.payload)
    _, actual, duration, wake, status, workers, request, response = target_row
    actual, duration, wake, status, workers = map(int, (actual, duration, wake, status, workers))
    if wake > actual or duration < 0 or len(response) != 24:
        raise ValueError('invalid stand-in response or timing')
    _, tile_actual, tile_duration, tile_wake, tile_status, tile_workers, tile_request, tile_response = tile_row
    tile_actual, tile_duration, tile_wake, tile_status, tile_workers = map(
        int, (tile_actual, tile_duration, tile_wake, tile_status, tile_workers))
    if tile_wake > tile_actual or tile_duration < 0:
        raise ValueError('invalid stand-in tile timing')
    if tile_response == '-':
        tile_response = ''
    values = [int.from_bytes(query_done.payload[i:i+4], 'little') for i in (0, 4, 8)]
    returned = bytes.fromhex(response)
    model_values = [int.from_bytes(returned[i:i+4], 'little') for i in (0, 4, 8)]
    app_state = {field: {'origin': 'response-derived', 'value': value} for field, value in zip(FIELDS, values)}
    app_state['active_handlers'] = {'origin': 'recording-derived', 'value': active_count}
    model_state = {field: {'origin': 'response-derived', 'value': value} for field, value in zip(FIELDS, model_values)}
    model_state['active_handlers'] = {'origin': 'instrumentation', 'value': workers}
    state_fields = {field: 'response-derived' for field in FIELDS}
    state_fields['active_handlers'] = {'application': 'recording-derived', 'stand_in': 'instrumentation'}
    scenario = f'adas-same-input-{worker_count}'
    tile_fields = {'active_handlers': {'application': 'recording-derived', 'stand_in': 'instrumentation'}}
    spec = {'kind': 'application-equivalence-spec', 'version': 1, 'scenario_id': scenario,
            'timing_tolerance_ns': 500000, 'cases': [
                {'case_id': 'same-hmi-tile', 'request_hex': tile.payload.hex(), 'state_fields': tile_fields},
                {'case_id': CASE, 'request_hex': query.payload.hex(), 'state_fields': state_fields}],
            'timing_pairs': [{'earlier': 'same-hmi-tile', 'later': CASE, 'tolerance_ns': 500000}]}
    application = {'kind': 'application-observations', 'version': 1, 'source': recording.meta['source'],
                   'scenario_id': scenario, 'run_id': f'actual-{raw_sha[:24]}', 'clock': 'ClockCycles',
                   'ticks_per_second': cps, 'observations': [
                       {'case_id': 'same-hmi-tile', 'request_hex': tile.payload.hex(),
                        'response_hex': tile_done.payload.hex(), 'status': tile_done.status,
                        'start_tick': tile.t, 'end_tick': tile_done.t,
                        'state': {'active_handlers': {'origin': 'recording-derived', 'value': tile_active}}},
                       {'case_id': CASE, 'request_hex': query.payload.hex(),
                       'response_hex': query_done.payload.hex(), 'status': query_done.status,
                       'start_tick': query.t, 'end_tick': query_done.t, 'state': app_state}]}
    stand_in = {'kind': 'stand-in-observations', 'version': 1, 'source': header[1], 'scenario_id': scenario,
                'run_id': header[5], 'clock': header[3], 'ticks_per_second': int(header[4]),
                'observations': [
                    {'case_id': 'same-hmi-tile', 'request_hex': tile_request, 'response_hex': tile_response,
                     'status': tile_status, 'start_tick': tile_actual, 'end_tick': tile_actual + tile_duration,
                     'state': {'active_handlers': {'origin': 'instrumentation', 'value': tile_workers}}},
                    {'case_id': CASE, 'request_hex': request, 'response_hex': response,
                                  'status': status, 'start_tick': actual, 'end_tick': actual + duration,
                                  'state': model_state}]}
    result = compare_application_equivalence(spec, application, stand_in)
    report = {'spec': spec, 'application': application, 'stand_in': stand_in, 'comparison': result,
              'raw_recording_sha256': raw_sha, 'raw_executor_output_sha256': hashlib.sha256(native_output).hexdigest(),
              'tile_request_hex': tile.payload.hex(), 'actual_query_after_tile_ns': (query.t - tile.t) * 10**9 // cps,
              'model_query_after_tile_ns': int(target_row[1]) - int(tile_row[1]), 'model_plan': plan,
              'model_configuration': config}
    output = folder / 'same-input-equivalence.json'
    saved = json.loads(output.read_text(encoding='utf-8'))
    if report != saved or not result['matched_all_cases'] or result['verdict'] != 'Unconfirmed':
        raise ValueError(f'{output}: recorded comparison differs from source observations')
    print(f'{worker_count}-worker application and stand-in match on selected inputs')


def main():
    from dlab.deadlines import load_deadlines, measure
    from dlab.gate import check_scenario, evaluate_scenario
    import re

    deadline = next(d for d in load_deadlines(BASE / 'adas-deadlines.toml') if d.name == 'frame-to-brake')
    for name, expected_late in (('bug', 43), ('fix', 0)):
        folder = BASE / name
        rec = load_recording(folder / 'adas.dlr')
        if rec.meta.get('source') != 'qnx-target' or not inspect(rec).complete:
            raise ValueError(f'{name}: application recording is incomplete or not QNX')
        result = measure(rec, deadline)
        text = (folder / 'brake-summary.txt').read_text(encoding='utf-8')
        match = re.search(r'(\d+) frames, (\d+) over', text)
        if not match or (len(result.trials), result.misses) != (900, expected_late) or tuple(map(int, match.groups())) != (900, expected_late):
            raise ValueError(f'{name}: application and brake ECU counts differ')
        print(f'{name} application: {result.misses}/{len(result.trials)} late')

    compare(1, BASE / 'bug' / 'standin-bug-map-query-frame-291')
    compare(2, BASE / 'same-input' / 'standin-measured-bug-map-query-frame-291')

    gate_folder = BASE / 'gate'
    scenario = json.loads((gate_folder / 'scenario.json').read_text(encoding='utf-8'))
    provenance = json.loads((gate_folder / 'provenance.json').read_text(encoding='utf-8'))
    original_path = BASE / 'bug' / 'adas.dlr'
    original = load_recording(original_path)
    with original_path.open('rb') as stream:
        if provenance.get('recording_sha256') != hashlib.file_digest(stream, 'sha256').hexdigest():
            raise ValueError('gate provenance differs from the source recording')
    source_events = {(event.component, event.pid, event.seq): event for event in original.events}
    plan = json.loads((gate_folder / 'evidence' / 'plan.json').read_text(encoding='utf-8'))
    for operation in plan['operations']:
        key = (operation['component'], operation['pid'], operation['sequence'])
        event = source_events[key]
        completions = [row for row in original.events if row.component == event.component
                       and row.pid == event.pid and row.tid == event.tid and row.id == event.id
                       and row.kind == 'send_done' and row.seq > event.seq]
        if not completions:
            raise ValueError('gate source operation has no completion')
        done = min(completions, key=lambda row: row.seq)
        if (event.kind != 'send' or not event.payload_complete or not done.payload_complete
                or event.destination != ('name_open', operation['destination'])
                or event.payload.hex() != operation['payload_hex'] or done.payload.hex() != operation['expected_response_hex']
                or done.status != operation['expected_status'] or event.sender_policy != operation['policy']
                or event.sender_priority != operation['priority']
                or (done.t - event.t) * 1_000_000_000 // original.meta['cycles_per_sec'] != operation['duration_ns']):
            raise ValueError('gate plan differs from captured application operations')
    for arm, workers in (('baseline', 1), ('variant', 2)):
        config_bytes = (gate_folder / f'{arm}.json').read_bytes()
        if hashlib.sha256(config_bytes).hexdigest() != scenario['arm_config_sha256'][arm]:
            raise ValueError(f'{arm}: stand-in configuration digest differs')
        model = json.loads(config_bytes)['services']['adas/map']
        if model['workers'] != workers:
            raise ValueError(f'{arm}: unexpected stand-in worker count')
        observed = {rule['request_hex']: rule['service_ns'] for rule in model['transitions']}
        for label, seqs in provenance['server_receive_reply_seqs'].items():
            receives = [event for event in original.events if event.component == 'map-server' and event.seq == seqs[0]]
            replies = [event for event in original.events if event.component == 'map-server' and event.seq == seqs[1]]
            recv, reply = unique(receives, 'server receive'), unique(replies, 'server reply')
            if (recv.kind != 'receive' or reply.kind != 'reply' or recv.status != reply.id or recv.t > reply.t
                    or observed.get(recv.payload.hex()) != (reply.t - recv.t) * 1_000_000_000 // original.meta['cycles_per_sec']):
                raise ValueError(f'{arm}: {label} service time differs from captured application')
    result = evaluate_scenario(gate_folder / 'evidence', scenario)
    mismatches = check_scenario(result, gate_folder / 'gate.json')
    gate = result['gate']
    full = next(stage for stage in gate['stages'] if stage['name'] == 'Full')
    if (mismatches or gate['source'] != 'qnx-target' or gate['verdict'] != 'Unconfirmed'
            or (full['trials'], full['baseline_misses'], full['variant_misses']) != (1000, 997, 0)):
        raise ValueError('interleaved replay gate differs from its QNX evidence')
    print('private stand-in replay: 997/1000 baseline, 0/1000 variant; Unconfirmed')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'error: {exc}', file=sys.stderr)
        sys.exit(1)

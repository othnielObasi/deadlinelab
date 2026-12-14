"""Collect one bounded run of private stand-in replay evidence."""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from pathlib import Path

from .fidelity import compare_observations
from .isolated_replay import MAX_OPERATIONS, _run_executor
from .recording import _reject_constant, _unique_object
from .stand_in_replay import IDENTITY, _compile_operations, _compile_services, _expectations, _rows

MAX_INPUT = 512 * 1024
MAX_REPEATS = 1000
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z')
HEX = rb'(?:-|(?:[0-9a-f]{2}){1,1024})'
ROW = re.compile(rb'(\d{1,2}) (\d{1,19}) (\d{1,19}) (\d{1,19}) (\d{1,10}) (\d{1,10}) (' + HEX + rb') (' + HEX + rb')')


def _read(path):
    with Path(path).open('rb') as stream:
        data = stream.read(MAX_INPUT + 1)
    if len(data) > MAX_INPUT:
        raise ValueError('scenario input exceeds 512 KiB')
    value = json.loads(data, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    return value, hashlib.sha256(data).hexdigest()


def _identity(row):
    return tuple(row.get(field) for field in IDENTITY)


def _jsonl(meta, rows):
    return ('\n'.join(json.dumps(row, separators=(',', ':'), allow_nan=False)
                      for row in [{'meta': meta}, *rows]) + '\n').encode('utf-8')


def collect_scenario_run(plan_path, config_path, scenario, *, arm, executor, repeats, run_id=None):
    """Execute a single arm as fresh private stand-in trials and return three evidence files.

    The return values are results JSONL, wakeups JSONL, and fidelity JSON bytes.
    The caller owns persistence and must mark the full experiment complete only
    after every arm and block has been saved successfully.
    """
    if not isinstance(scenario, dict) or type(scenario.get('version')) is not int or scenario['version'] != 1:
        raise ValueError('unsupported scenario configuration')
    for field in ('scenario_id', 'baseline', 'variant'):
        if not isinstance(scenario.get(field), str) or not NAME.fullmatch(scenario[field]):
            raise ValueError(f'invalid scenario {field}')
    if scenario['baseline'] == scenario['variant'] or arm not in (scenario['baseline'], scenario['variant']):
        raise ValueError('invalid scenario arm')
    if type(repeats) is not int or not 1 <= repeats <= MAX_REPEATS:
        raise ValueError('repeats must be between 1 and 1000')
    if run_id is None:
        run_id = uuid.uuid4().hex
    if not isinstance(run_id, str) or not NAME.fullmatch(run_id):
        raise ValueError('invalid run ID')
    deadline = scenario.get('deadline_us')
    tolerance = scenario.get('tolerance_ns')
    if (type(deadline) is not int or not 1 <= deadline <= 2**31 - 1
            or type(tolerance) is not int or not 0 <= tolerance <= 500_000):
        raise ValueError('invalid deadline or timing tolerance')

    plan, plan_hash = _read(plan_path)
    config, config_hash = _read(config_path)
    if plan_hash != scenario.get('plan_sha256'):
        raise ValueError('plan digest differs from scenario')
    hashes = scenario.get('arm_config_sha256')
    if (not isinstance(hashes, dict) or set(hashes) != {scenario['baseline'], scenario['variant']}
            or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value) for value in hashes.values())
            or hashes[scenario['baseline']] == hashes[scenario['variant']] or hashes[arm] != config_hash):
        raise ValueError('stand-in configuration digest differs from scenario')
    operations = _rows(plan.get('operations') if isinstance(plan, dict) else None, MAX_OPERATIONS, 'operations')
    compare_observations(plan, [], tolerance_ns=tolerance)
    target = scenario.get('deadline_operation')
    if not isinstance(target, dict) or set(target) != set(IDENTITY):
        raise ValueError('invalid deadline operation identity')
    target_key = _identity(target)
    target_indices = [i for i, op in enumerate(operations) if _identity(op) == target_key]
    if (len(target_indices) != 1 or not isinstance(target['component'], str)
            or any(type(target[field]) is not int for field in IDENTITY[1:])):
        raise ValueError('deadline operation must identify exactly one planned operation')
    target_index = target_indices[0]
    if not isinstance(config, dict) or type(config.get('version')) is not int or config['version'] != 1:
        raise ValueError('unsupported stand-in configuration')
    services, initial, rules = _compile_services(config.get('services'))
    schedules, requests, enriched = _compile_operations(operations, services, _expectations(config.get('expectations')))
    if any(op.get('expected_response_hex') != expected['expected_response_hex']
           or op.get('expected_state') != expected['expected_state']
           for op, expected in zip(operations, enriched)):
        raise ValueError('stand-in expectations differ from the scenario plan')

    header = (f'DLAB-STAND-IN-2 {len(schedules)} {len(services)} {len(operations)} {len(rules)} '
              f'{run_id} {scenario["scenario_id"]} {arm} {plan_hash} {config_hash}')
    request = [header, *schedules, *initial, *rules, *requests]
    common = {'run_id': run_id, 'scenario_id': scenario['scenario_id'], 'arm': arm,
              'plan_sha256': plan_hash, 'config_sha256': config_hash, 'execution_kind': 'private-stand-in'}
    result_rows, wake_rows, fidelity_trials = [], [], []
    provenance = None
    for trial in range(1, repeats + 1):
        rows = _run_executor(executor, '--private-stand-ins-evidence', request).splitlines()
        if not rows or len(rows) != len(operations) + 1:
            raise ValueError('incomplete executor evidence')
        fields = rows[0].decode('ascii').split()
        if (len(fields) != 10 or fields[0] != 'DLAB-STAND-IN-2'
                or fields[3:5] != ['CLOCK_MONOTONIC', '1000000000']
                or fields[5:] != [run_id, scenario['scenario_id'], arm, plan_hash, config_hash]
                or (fields[1], fields[2]) not in {('qnx-target', 'high-resolution'),
                                                   ('linux-test-build', 'clock_nanosleep')}):
            raise ValueError('invalid executor provenance or run identity')
        if provenance is not None and provenance != tuple(fields[1:5]):
            raise ValueError('executor provenance changed between trials')
        provenance = tuple(fields[1:5])
        observations = []
        max_wake_late = max_send_late = 0
        for index, (op, raw) in enumerate(zip(operations, rows[1:])):
            match = ROW.fullmatch(raw)
            if not match or int(match[1]) != index:
                raise ValueError(f'invalid executor observation {index + 1}')
            actual, duration, wake, status, state = (int(match[group]) for group in range(2, 7))
            if (actual > 2**63 - 1 or duration > 2**63 - 1 - actual or wake > actual
                    or wake < op['offset_ns'] or status > 2**31 - 1 or state > 2**31 - 1):
                raise ValueError('invalid executor timestamp, status or state')
            payload, response = ('' if value == b'-' else value.decode('ascii') for value in match.groups()[6:])
            observation = {field: op[field] for field in (*IDENTITY, 'destination')}
            observation.update(offset_ns=actual, duration_ns=duration, wake_offset_ns=wake, status=status,
                               state=state, payload_hex=payload, response_hex=response)
            observations.append(observation)
            max_wake_late = max(max_wake_late, wake - op['offset_ns'])
            max_send_late = max(max_send_late, actual - op['offset_ns'])
        target_row = observations[target_index]
        compared = [dict(op, duration_ns=target_row['duration_ns']) if index == target_index else op
                    for index, op in enumerate(operations)]
        fidelity = compare_observations(dict(plan, operations=compared), observations, tolerance_ns=tolerance)
        if fidelity.problems or fidelity.matched != fidelity.expected:
            raise ValueError('trial fidelity failed: ' + '; '.join(fidelity.problems))
        duration = target_row['duration_ns']
        result_rows.append({'trial': trial, 't_signal': target_row['offset_ns'],
                            't_arrive': target_row['offset_ns'] + duration,
                            'response_us': duration / 1000, 'miss': duration > deadline * 1000})
        wake_rows.append({'rep': trial, 'signal_late_us': (max_wake_late + 999) // 1000,
                          'burst_late_us': (max_send_late + 999) // 1000})
        fidelity_trials.append({'trial': trial, 'observations': observations})

    source, timer, clock, frequency = provenance
    result_meta = dict(common, source=source, deadline_us=deadline, cycles_per_sec=int(frequency), clock=clock)
    wake_meta = dict(common, source=source, timer=timer, repeat=repeats, clock=clock)
    fidelity_doc = dict(common, version=1, trials=fidelity_trials)
    return (_jsonl(result_meta, result_rows), _jsonl(wake_meta, wake_rows),
            (json.dumps(fidelity_doc, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8'))



def collect_scenario_experiment(plan_path, config_paths, scenario, *, executor, out_dir,
                                authorize_private_stand_ins=False, smoke=10, blocks=10,
                                per_block=100, solo=200):
    """Collect alternating baseline/variant blocks into a new evidence directory.

    The completion marker is written only after every run and evidence file has
    been persisted. On failure, the incomplete directory remains for diagnosis.
    """
    if authorize_private_stand_ins is not True:
        raise ValueError("explicit private stand-in authorization is required")
    if not isinstance(scenario, dict):
        raise ValueError("invalid scenario")
    baseline, variant = scenario.get("baseline"), scenario.get("variant")
    if (not isinstance(baseline, str) or not NAME.fullmatch(baseline)
            or not isinstance(variant, str) or not NAME.fullmatch(variant) or baseline == variant
            or not isinstance(config_paths, dict) or set(config_paths) != {baseline, variant}):
        raise ValueError("scenario needs separate baseline and variant configurations")
    for label, value, limit in (("smoke", smoke, MAX_REPEATS), ("blocks", blocks, 100),
                                ("per_block", per_block, MAX_REPEATS), ("solo", solo, MAX_REPEATS)):
        if type(value) is not int or not 1 <= value <= limit:
            raise ValueError(f"{label} must be between 1 and {limit}")
    if 2 * smoke + 2 * blocks * per_block + solo > 5000:
        raise ValueError("scenario experiment exceeds the 5000 trial limit")

    plan, plan_hash = _read(plan_path)
    if plan_hash != scenario.get("plan_sha256"):
        raise ValueError("plan digest differs from scenario")
    hashes = scenario.get("arm_config_sha256")
    if not isinstance(hashes, dict) or set(hashes) != {baseline, variant}:
        raise ValueError("scenario requires both stand-in configuration digests")
    for arm in (baseline, variant):
        _, digest = _read(config_paths[arm])
        if hashes[arm] != digest:
            raise ValueError(f"{arm}: stand-in configuration digest differs from scenario")

    folder = Path(out_dir)
    folder.mkdir(mode=0o700)
    def write_atomic(name, content):
        target = folder / name
        temporary = folder / (name + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    write_atomic("plan.json", Path(plan_path).read_bytes())
    order = [f"baseline {baseline}", f"variant {variant}", f"smoke {smoke}",
             f"blocks {blocks}", f"per_block {per_block}", f"solo {solo}"]
    def save_order():
        write_atomic("order.txt", ("\n".join(order) + "\n").encode("ascii"))
    def run(label, arm, count):
        results, wakeups, fidelity = collect_scenario_run(
            plan_path, config_paths[arm], scenario, arm=arm, executor=executor, repeats=count)
        name = f"{label}-{arm}.jsonl"
        write_atomic(name, results)
        write_atomic("wakeups-" + name, wakeups)
        write_atomic("fidelity-" + name + ".json", fidelity)

    save_order()
    run("smoke", baseline, smoke)
    run("smoke", variant, smoke)
    for index in range(1, blocks + 1):
        name = f"{index:02d}"
        first, second = (baseline, variant) if index % 2 else (variant, baseline)
        run("full-" + name, first, per_block)
        run("full-" + name, second, per_block)
        order.append(f"block {name} {first} {second}")
        save_order()
    run("solo", variant, solo)
    order.append("complete")
    save_order()
    return folder

"""Compile declarative application stand-ins for the isolated native executor."""
import re

from .fidelity import compare_observations
from .isolated_replay import MAX_OFFSET_NS, MAX_OPERATIONS, MAX_PAYLOAD, _run_executor

MAX_PEERS = 8
MAX_RULES = 64
PROTOCOL = 'DLAB-STAND-IN-1'
IDENTITY = ('component', 'pid', 'tid', 'sequence')
HEX = rb'(?:-|(?:[0-9a-f]{2}){1,1024})'
OBSERVATION = re.compile(rb'(\d{1,2}) (\d{1,20}) (\d{1,20}) (\d{1,10}) (\d{1,10}) (' + HEX + rb') (' + HEX + rb')')


def _integer(value, field):
    if type(value) is not int or not 0 <= value <= 2**31 - 1:
        raise ValueError(f'{field} must be a nonnegative 32-bit signed integer')
    return value


def _hex(value, field):
    if (not isinstance(value, str) or len(value) > 2 * MAX_PAYLOAD
            or not re.fullmatch(r'(?:[0-9a-f]{2})*', value)):
        raise ValueError(f'invalid {field}')
    return value or '-'


def _rows(rows, limit, label):
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f'{label} must contain 1 to {limit} objects')
    return rows


def _compile_services(services):
    if (not isinstance(services, dict) or not 1 <= len(services) <= MAX_PEERS
            or not all(isinstance(name, str) and name and isinstance(model, dict) for name, model in services.items())):
        raise ValueError(f'stand-ins require 1 to {MAX_PEERS} named service objects')
    indices, initial_states, rules = {}, [], []
    for index, (name, model) in enumerate(services.items()):
        indices[name] = index
        initial = _integer(model.get('initial_state'), 'initial state')
        workers = _integer(model.get('workers', 1), 'workers')
        if not 1 <= workers <= MAX_PEERS:
            raise ValueError('workers must be between 1 and 8')
        state_mode = model.get('state_mode', 'model')
        if state_mode not in ('model', 'active_workers'):
            raise ValueError('state mode must be model or active_workers')
        scheduler = ('worker_policy', 'worker_priority', 'worker_cpu')
        configured = [field in model for field in scheduler]
        if any(configured) and not all(configured):
            raise ValueError('worker policy, priority and CPU must be configured together')
        if all(configured):
            policy, priority, cpu = (_integer(model[field], field) for field in scheduler)
            if not 1 <= priority <= 255 or cpu > 31:
                raise ValueError('invalid worker priority or CPU')
            initial_states.append(f'{initial} {workers} {policy} {priority} {cpu}')
        elif 'workers' in model or state_mode == 'active_workers':
            initial_states.append(f'{initial} {workers}')
        else:
            initial_states.append(str(initial))
        if state_mode == 'active_workers':
            initial_states[-1] += ' 1'
        seen = set()
        for rule in _rows(model.get('transitions'), MAX_RULES, 'transitions'):
            state = _integer(rule.get('state'), 'transition state')
            request = _hex(rule.get('request_hex'), 'transition request')
            key = (state, request)
            if key in seen:
                raise ValueError(f'{name}: ambiguous transition')
            seen.add(key)
            next_state = _integer(rule.get('next_state'), 'transition next state')
            status = _integer(rule.get('status'), 'transition status')
            response = _hex(rule.get('response_hex'), 'transition response')
            service_ns = _integer(rule.get('service_ns', 0), 'service time')
            if service_ns > 50_000_000:
                raise ValueError('service time exceeds 50 ms')
            line = f'{index} {state} {next_state} {status} {request} {response}'
            if 'service_ns' in rule:
                line += f' {service_ns}'
            rules.append(line)
    if len(rules) > MAX_RULES:
        raise ValueError(f'stand-ins support at most {MAX_RULES} transitions in total')
    return indices, initial_states, rules


def _expectations(rows):
    expected = {}
    for row in _rows(rows, MAX_OPERATIONS, 'expectations'):
        component = row.get('component')
        if not isinstance(component, str) or not component:
            raise ValueError('invalid expectation component')
        key = (component, *(_integer(row.get(field), field) for field in IDENTITY[1:]))
        if key in expected:
            raise ValueError('duplicate response/state expectation')
        _hex(row.get('response_hex'), 'expected response')
        expected[key] = (row['response_hex'], _integer(row.get('state'), 'expected state'))
    return expected


def _compile_operations(operations, services, expectations):
    senders, generations, requests, used_services, fidelity_ops = {}, {}, [], set(), []
    for op in operations:
        key = tuple(op[field] for field in IDENTITY)
        sender = key[:3]
        policy = _integer(op.get('policy'), 'policy')
        priority = _integer(op.get('priority'), 'priority')
        cpu = op.get('cpu')
        if cpu is not None and _integer(cpu, 'sender CPU') > 31:
            raise ValueError('sender CPU must be between 0 and 31')
        scheduling = (policy, priority, cpu)
        generation = _integer(op.get('generation'), 'connection generation')
        _integer(op.get('expected_status'), 'expected status')
        if sender not in senders:
            senders[sender] = (len(senders), scheduling, 0)
        index, configured, previous_end = senders[sender]
        if scheduling != configured:
            raise ValueError('configured scheduling changes within a sender')
        offset, duration = op['offset_ns'], op['duration_ns']
        if offset < previous_end or offset + duration > MAX_OFFSET_NS:
            raise ValueError('each sender needs ordered non-overlapping operations within five seconds')
        senders[sender] = (index, scheduling, offset + duration)
        destination = op['destination']
        if destination not in services:
            raise ValueError(f'{destination}: no authorized private stand-in')
        if generations.setdefault((sender, destination), generation) != generation:
            raise ValueError('connection generation changes within a sender and service')
        used_services.add(destination)
        requests.append(f"{index} {services[destination]} {offset} {_hex(op['payload_hex'], 'request payload')}")
        if key not in expectations:
            raise ValueError(f'{key}: missing response/state expectation')
        response, state = expectations.pop(key)
        # A plan may bind independent expected observations. Never replace those
        # with conflicting stand-in configuration expectations: that would
        # make the fidelity check validate a different experiment.
        if ('expected_response_hex' in op and op['expected_response_hex'] != response
                or 'expected_state' in op and op['expected_state'] != state):
            raise ValueError(f'{key}: response/state expectation conflicts with plan')
        fidelity_ops.append(dict(op, expected_response_hex=response, expected_state=state))
    if expectations or used_services != services.keys() or len(senders) > MAX_PEERS:
        raise ValueError('stand-ins and expectations must exactly cover the plan, with at most eight senders')
    schedules = []
    for _, (policy, priority, cpu), _ in senders.values():
        schedule = f'{policy} {priority}'
        if cpu is not None:
            schedule += f' {cpu}'
        schedules.append(schedule)
    return schedules, requests, fidelity_ops


def run_stand_in_replay(plan, *, config, executor, tolerance_ns):
    operations = _rows(plan.get('operations') if isinstance(plan, dict) else None, MAX_OPERATIONS, 'operations')
    compare_observations(plan, [], tolerance_ns=tolerance_ns)
    if not isinstance(config, dict) or type(config.get('version')) is not int or config['version'] != 1:
        raise ValueError('unsupported stand-in configuration version')
    services, initial_states, rules = _compile_services(config.get('services'))
    schedules, requests, fidelity_ops = _compile_operations(operations, services, _expectations(config.get('expectations')))
    header = f'{PROTOCOL} {len(schedules)} {len(services)} {len(requests)} {len(rules)}'
    output = _run_executor(executor, '--private-stand-ins', [header, *schedules, *initial_states, *rules, *requests])
    rows = output.splitlines()
    if not rows or rows[0] != PROTOCOL.encode() or len(rows) != len(operations) + 1:
        raise ValueError('incomplete stand-in executor output')
    observations = []
    for index, (op, row) in enumerate(zip(operations, rows[1:])):
        match = OBSERVATION.fullmatch(row)
        if not match or int(match[1]) != index:
            raise ValueError(f'invalid stand-in observation {index + 1}')
        observation = {field: op[field] for field in (*IDENTITY, 'destination')}
        request, response = ('' if word == b'-' else word.decode('ascii') for word in match.groups()[5:])
        observation.update(offset_ns=int(match[2]), duration_ns=int(match[3]), status=int(match[4]),
                           state=int(match[5]), payload_hex=request, response_hex=response)
        observations.append(observation)
    result = compare_observations(dict(plan, operations=fidelity_ops), observations, tolerance_ns=tolerance_ns)
    return result, observations

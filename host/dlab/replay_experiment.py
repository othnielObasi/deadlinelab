"""Run dependency-preserving reductions against private stand-in replay."""
import hashlib
import json
import uuid

from .experiment import reduce_events
from .fidelity import compare_observations
from .stand_in_replay import IDENTITY, run_stand_in_replay


def _digest(value):
    data = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def reduce_stand_in_replay(plan, config, dependencies, *, target, deadline_ns, executor,
                           tolerance_ns, repeats=3, budget=100):
    """Reduce a delay predicate using fresh private stand-ins on each trial.

    Numeric event identifiers are indexes in the input plan. A candidate which
    excludes the measured operation cannot exhibit that operation's delay.
    Results describe only the configured stand-ins and never establish a QNX
    or application-level causal verdict.
    """
    compare_observations(plan, [], tolerance_ns=tolerance_ns)
    operations = plan['operations']
    ids = [str(index) for index in range(len(operations))]
    if not isinstance(dependencies, dict) or set(dependencies) != set(ids):
        raise ValueError('dependencies must provide an array for every plan operation index')
    if any(not isinstance(value, list) or any(not isinstance(item, str) for item in value)
           for value in dependencies.values()):
        raise ValueError('operation dependencies must be arrays of operation indexes')
    if target not in ids:
        raise ValueError('target must identify a plan operation index')
    if type(deadline_ns) is not int or deadline_ns < 0:
        raise ValueError('deadline must be a nonnegative integer in nanoseconds')
    if type(budget) is not int or not 1 <= budget <= 1000:
        raise ValueError('experiment budget must be between 1 and 1000')
    if not isinstance(config, dict) or not isinstance(config.get('services'), dict) or not isinstance(config.get('expectations'), list):
        raise ValueError('invalid stand-in configuration')

    run_id = str(uuid.uuid4())
    trials = []
    report = {
        'kind': 'private-stand-in-reduction', 'version': 1, 'run_id': run_id,
        'plan_sha256': _digest(plan), 'config_sha256': _digest(config),
        'dependencies_sha256': _digest(dependencies), 'target': target,
        'deadline_ns': deadline_ns, 'tolerance_ns': tolerance_ns,
        'repeats': repeats, 'budget': budget, 'verdict': 'Unconfirmed',
        'source': 'private-stand-in', 'trials': trials,
    }

    def evaluate(selected):
        trial = {'trial_id': str(uuid.uuid4()), 'selected': list(selected)}
        trials.append(trial)
        if target not in selected:
            trial.update(outcome='target omitted', reproduced=False)
            return False
        selected_set = set(selected)
        candidate = [operation for index, operation in enumerate(operations) if str(index) in selected_set]
        keys = {tuple(row[field] for field in IDENTITY) for row in candidate}
        services = {op['destination'] for op in candidate}
        try:
            candidate_config = dict(config, services={name: model for name, model in config['services'].items() if name in services},
                                    expectations=[row for row in config['expectations']
                                                  if tuple(row[field] for field in IDENTITY) in keys])
            comparison, observations = run_stand_in_replay(
                dict(plan, operations=candidate), config=candidate_config, executor=executor, tolerance_ns=tolerance_ns)
        except (ValueError, OSError, KeyError) as exc:
            trial.update(outcome='execution error', error=str(exc))
            raise ValueError(f'experiment incomplete: {exc}') from exc
        trial['observations'] = observations
        trial['fidelity_problems'] = list(comparison.problems)
        if comparison.problems or comparison.matched != comparison.expected:
            trial['outcome'] = 'fidelity mismatch'
            raise ValueError('experiment incomplete: fidelity mismatch')
        target_key = tuple(operations[int(target)][field] for field in IDENTITY)
        matching = [row for row in observations if tuple(row[field] for field in IDENTITY) == target_key]
        if len(matching) != 1 or type(matching[0].get('duration_ns')) is not int or matching[0]['duration_ns'] < 0:
            trial['outcome'] = 'missing target observation'
            raise ValueError('experiment incomplete: missing target observation')
        trial['duration_ns'] = matching[0]['duration_ns']
        trial['reproduced'] = matching[0]['duration_ns'] > deadline_ns
        trial['outcome'] = 'completed'
        return trial['reproduced']

    try:
        result = reduce_events(dependencies, evaluate, budget=budget, repeats=repeats)
    except ValueError as exc:
        report.update(complete=False, one_minimal=False, reason=str(exc))
    else:
        report.update(complete=result.one_minimal, retained=list(result.retained),
                      experiments=result.experiments, one_minimal=result.one_minimal,
                      reason=result.inconclusive_reason)
    return report

import json
from pathlib import Path

from dlab.lock import _scenario_digest
from dlab.scenario_evidence import inspect_scenario_lock
from test_gate import make_scenario_gate


def test_lock_requires_fresh_complete_evidence_and_remains_inconclusive(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    evidence, scenario = make_scenario_gate(source)
    bundle = tmp_path / 'scenario-lock-test'
    bundle.mkdir()
    evidence.rename(bundle / 'evidence')
    lock = {'kind': 'scenario-lock', 'version': 1, 'name': 'test', 'scenario': scenario,
            'scenario_sha256': _scenario_digest(scenario), 'plan_sha256': scenario['plan_sha256'],
            'original_run_ids': ['an-earlier-run']}
    (bundle / 'lock.json').write_text(json.dumps(lock))
    result = inspect_scenario_lock(bundle)
    assert result['verified'] and result['outcome'] == 'inconclusive'
    assert result['gate_verdict'] == 'Unconfirmed'
    lock['original_run_ids'] = ['smoke-fixed']
    (bundle / 'lock.json').write_text(json.dumps(lock))
    result = inspect_scenario_lock(bundle)
    assert not result['verified'] and result['outcome'] == 'inconclusive'
    assert result['problems']

import json
from pathlib import Path

from dlab.gate import evaluate, write_outputs
from dlab.serve import inspect_evidence
from test_gate import make_gate
import pytest


def test_gate_claim_requires_complete_matching_raw_evidence(tmp_path):
    folder = make_gate(tmp_path)
    result = evaluate(folder)
    (claim, _, _) = write_outputs(result, tmp_path)
    checked = inspect_evidence(tmp_path)
    assert checked['gates'][0]['verdict'] == 'Fix accepted'
    assert checked['gates'][0]['combined_match'] is True
    arm = tmp_path / 'results-fix-inherit.jsonl'
    arm.write_text(arm.read_text().replace('"miss": false', '"miss": true', 1))
    assert inspect_evidence(tmp_path)['gates'][0]['combined_match'] is False
    original = json.loads(claim.read_text())
    original['verdict'] = 'Partial'
    claim.write_text(json.dumps(original))
    checked = inspect_evidence(tmp_path)
    assert checked['gates'][0]['verdict'] == 'Unconfirmed'
    assert checked['gates'][0]['verified'] is False
    assert checked['gates'][0]['problems']


def test_scenario_and_comparison_reports_are_recomputed_from_supplied_data(tmp_path):
    root = Path(__file__).resolve().parents[2] / 'evidence' / 'adas-replay'
    if not root.is_dir():
        pytest.skip('QNX reference evidence is not included')
    checked = inspect_evidence(root)
    scenario = next(x for x in checked['scenarios'] if x['name'] == 'gate')
    assert scenario['verified'] and scenario['verdict'] == 'Unconfirmed'
    full = next(x for x in scenario['stages'] if x['name'] == 'Full')
    assert (full['baseline_misses'], full['variant_misses'], full['trials']) == (997, 0, 1000)
    comparisons = checked['comparisons']
    assert len(comparisons) >= 2
    assert all(c['verdict'] == 'Unconfirmed' for c in comparisons)
    assert all(c['verified'] and c['matched'] == c['cases'] == 2 for c in comparisons)


def test_unknown_evidence_is_explicitly_unconfirmed(tmp_path):
    (tmp_path / 'gate-fix-x.json').write_text('{"verdict":"Fix accepted"}')
    checked = inspect_evidence(tmp_path)
    assert checked['gates'][0]['verdict'] == 'Unconfirmed'
    assert checked['gates'][0]['verified'] is False


def test_private_replay_evidence_checks_response_and_state(tmp_path):
    folder = tmp_path / 'replay-case'
    folder.mkdir()
    operation = dict(component='sender', pid=1, tid=2, sequence=3, destination='svc', offset_ns=0,
                     duration_ns=10, payload_hex='01', expected_status=0,
                     expected_response_hex='02', expected_state=1)
    plan = dict(kind='offline-named-service-plan', version=1, executable=False, operations=[operation])
    observation = dict(operation, status=0, response_hex='02', state=1)
    report = dict(kind='private-stand-in-fidelity', expected=1, matched=1, problems=[], observations=[observation])
    (folder / 'plan.json').write_text(json.dumps(plan))
    (folder / 'replay.json').write_text(json.dumps(report))
    (folder / 'fidelity-config.json').write_text(json.dumps({'tolerance_ns': 0}))
    item = inspect_evidence(tmp_path)['fidelity'][0]
    assert item['verified'] and item['matched'] == 1 and item['verdict'] == 'Unconfirmed'
    report['observations'][0]['response_hex'] = 'ff'
    (folder / 'replay.json').write_text(json.dumps(report))
    item = inspect_evidence(tmp_path)['fidelity'][0]
    assert not item['verified'] and item['verdict'] == 'Unconfirmed'

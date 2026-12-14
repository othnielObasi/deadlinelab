import importlib.util
import shutil
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('mutation', ['brake-count', 'stand-in-response'])
def test_adas_replay_evidence_check_rejects_tampering(tmp_path, monkeypatch, mutation):
    spec = importlib.util.spec_from_file_location('check_adas_replay', ROOT / 'scripts/check-adas-replay.py')
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    evidence = tmp_path / 'adas-replay'
    shutil.copytree(ROOT / 'evidence/adas-replay', evidence)
    monkeypatch.setattr(checker, 'BASE', evidence)
    if mutation == 'brake-count':
        summary = evidence / 'bug/brake-summary.txt'
        summary.write_text(summary.read_text().replace('43 over', '42 over'))
        with pytest.raises(ValueError, match='brake ECU counts differ'):
            checker.main()
    else:
        stem = evidence / 'bug/standin-bug-map-query-frame-291'
        output = stem.with_suffix('.output.txt')
        data = output.read_text()
        assert '500000000200000078000000' in data
        output.write_text(data.replace('500000000200000078000000', '510000000200000078000000'))
        with pytest.raises(ValueError, match='recorded comparison differs'):
            checker.compare(1, stem)

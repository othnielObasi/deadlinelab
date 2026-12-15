"""Site assembly keeps complete, safe evidence bundles for verdict checks."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

SCRIPT = Path(os.environ.get('DLAB_SITE_DATA', Path(__file__).resolve().parents[2] / 'scripts/site-data.sh'))
pytestmark = pytest.mark.skipif(os.name != 'posix' or shutil.which('bash') is None,
                                reason='site-data assembler requires a POSIX Bash host')


@pytest.fixture
def bundle(tmp_path):
    root = tmp_path / 'repository with spaces'
    (root / 'scripts').mkdir(parents=True)
    shutil.copy2(SCRIPT, root / 'scripts/site-data.sh')
    (root / 'host/dlab').mkdir(parents=True)
    (root / 'host/dlab/__init__.py').write_text('')
    (root / 'host/dlab/cli.py').write_text(
        'import pathlib,sys\n'
        'pathlib.Path(sys.argv[sys.argv.index("-o")+1],"ledger-qnx.json").write_text("ledger")\n')
    (root / 'evidence/gate-good').mkdir(parents=True)
    (root / 'evidence/gate-good/order.txt').write_text('block')
    (root / 'evidence/gate-fix-good.json').write_text('{}')
    (root / 'evidence/results-one.jsonl').write_text('{}\n')
    (root / 'evidence/faults-one.jsonl').write_text('{}\n')
    out = tmp_path / 'site output'
    out.mkdir()
    (out / 'unrelated.txt').write_text('keep')
    return root, out


def run(root, out):
    return subprocess.run(['bash', str(root / 'scripts/site-data.sh'), str(out)],
                          capture_output=True, text=True,
                          env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}, timeout=20)


def test_copies_gate_evidence_and_keeps_unrelated_files(bundle):
    root, out = bundle
    result = run(root, out)
    assert result.returncode == 0, result.stderr
    assert (out / 'gate-good/order.txt').read_text() == 'block'
    assert (out / 'gate-fix-good.json').is_file()
    assert (out / 'ledger-qnx.json').is_file()
    assert (out / 'unrelated.txt').read_text() == 'keep'
    again = run(root, out)
    assert again.returncode == 0, again.stderr
    assert (out / 'unrelated.txt').read_text() == 'keep'


def test_rejects_conflicting_directory_before_replacing_output(bundle):
    root, out = bundle
    (out / 'gate-good').mkdir()
    (out / 'gate-good/order.txt').write_text('different')
    (out / 'ledger-qnx.json').write_text('old ledger')
    (out / 'results-one.jsonl').write_text('old result')
    result = run(root, out)
    assert result.returncode != 0
    assert (out / 'gate-good/order.txt').read_text() == 'different'
    assert (out / 'ledger-qnx.json').read_text() == 'old ledger'
    assert (out / 'results-one.jsonl').read_text() == 'old result'
    assert (out / 'unrelated.txt').read_text() == 'keep'


@pytest.mark.parametrize('location', ['source-child', 'destination-root', 'destination-child'])
def test_rejects_symlink_evidence_without_touching_target(bundle, location, tmp_path):
    root, out = bundle
    outside = tmp_path / 'outside'
    outside.mkdir()
    sentinel = outside / 'sentinel'
    sentinel.write_text('keep')
    try:
        if location == 'source-child':
            (root / 'evidence/gate-good/unsafe').symlink_to(outside, target_is_directory=True)
        elif location == 'destination-root':
            (out / 'gate-good').symlink_to(outside, target_is_directory=True)
        else:
            (out / 'gate-good').mkdir()
            (out / 'gate-good/order.txt').write_text('block')
            (out / 'gate-good/unsafe').symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f'symlinks unavailable: {exc}')
    result = run(root, out)
    assert result.returncode != 0
    assert sentinel.read_text() == 'keep'
    assert (out / 'unrelated.txt').read_text() == 'keep'


def test_refuses_evidence_directory_as_output(bundle):
    root, _ = bundle
    result = run(root, root / 'evidence')
    assert result.returncode != 0
    assert (root / 'evidence/gate-good/order.txt').read_text() == 'block'
    assert (root / 'evidence/results-one.jsonl').is_file()

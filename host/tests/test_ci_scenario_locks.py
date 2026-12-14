import os
from pathlib import Path
import shutil
import subprocess

import pytest


SOURCE = Path(__file__).resolve().parents[2] / 'scripts' / 'ci-scenario-locks.sh'


@pytest.fixture
def runner(tmp_path):
    bash = shutil.which('bash')
    if os.name == 'nt' or not bash:
        pytest.skip('requires a Linux shell')
    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    shutil.copyfile(SOURCE, scripts / SOURCE.name)
    (scripts / 'ci-scenario-lock.sh').write_text('''#!/usr/bin/env bash
printf '%s\\n%s\\n' "$1" "$2" >> "$CHECK_LOG"
case "$(basename "$1")" in
  alpha.json) exit "${ALPHA_STATUS:-0}" ;;
  *) exit "${OTHER_STATUS:-0}" ;;
esac
''')
    (tmp_path / 'locks/scenarios').mkdir(parents=True)
    env = dict(os.environ, CHECK_LOG=str(tmp_path / 'calls'))
    env.pop('DLAB_SCENARIO_EVIDENCE', None)
    return bash, tmp_path, env


def run(runner):
    bash, root, env = runner
    return subprocess.run([bash, str(root / 'scripts' / SOURCE.name)], cwd=root, env=env,
                          capture_output=True, text=True)


def test_no_locks_succeeds_without_evidence(runner):
    result = run(runner)
    assert result.returncode == 0 and 'No scenario locks' in result.stdout


def test_requires_explicit_evidence_when_locks_exist(runner):
    _, root, _ = runner
    (root / 'locks/scenarios/alpha.json').write_text('{}')
    result = run(runner)
    assert result.returncode == 2 and 'DLAB_SCENARIO_EVIDENCE' in result.stderr


def test_missing_evidence_does_not_skip_other_locks(runner):
    _, root, env = runner
    for name in ('alpha', 'with spaces'):
        (root / 'locks/scenarios' / f'{name}.json').write_text('{}')
    evidence = root / 'evidence files'
    (evidence / 'with spaces').mkdir(parents=True)
    env['DLAB_SCENARIO_EVIDENCE'] = str(evidence)
    result = run(runner)
    assert result.returncode == 2 and 'alpha' in result.stderr
    calls = (root / 'calls').read_text().splitlines()
    assert calls == [str(root / 'locks/scenarios/with spaces.json'), str(evidence / 'with spaces')]


@pytest.mark.parametrize('alpha,other,expected', [(0, 0, 0), (1, 0, 1), (2, 1, 1), (19, 0, 19)])
def test_all_statuses_reach_ci(runner, alpha, other, expected):
    _, root, env = runner
    evidence = root / 'evidence'
    for name in ('alpha', 'beta'):
        (root / 'locks/scenarios' / f'{name}.json').write_text('{}')
        (evidence / name).mkdir(parents=True)
    env.update(DLAB_SCENARIO_EVIDENCE=str(evidence), ALPHA_STATUS=str(alpha), OTHER_STATUS=str(other))
    assert run(runner).returncode == expected
    assert len((root / 'calls').read_text().splitlines()) == 4


def test_shell_syntax(runner):
    bash, root, _ = runner
    assert subprocess.run([bash, '-n', str(root / 'scripts' / SOURCE.name)]).returncode == 0

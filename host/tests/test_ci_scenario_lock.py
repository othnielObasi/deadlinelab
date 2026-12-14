import os
from pathlib import Path
import shutil
import subprocess

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'ci-scenario-lock.sh'


@pytest.fixture
def checker(tmp_path):
    bash = shutil.which('bash')
    if os.name == 'nt' or not bash:
        pytest.skip('requires a Linux shell')
    bin_dir = tmp_path / 'fake bin'
    bin_dir.mkdir()
    fake = bin_dir / 'python3'
    fake.write_text('''#!/bin/sh
printf '%s\\n' "$PWD" "$PYTHONPATH" "$@" > "$CHECK_LOG"
exit "$CHECK_STATUS"
''')
    fake.chmod(0o755)
    lock = tmp_path / 'scenario lock.json'
    lock.write_text('{}')
    evidence = tmp_path / 'fresh evidence'
    evidence.mkdir()
    env = dict(os.environ, PATH=f'{bin_dir}{os.pathsep}{os.environ.get("PATH", "")}',
               PYTHONPATH='existing-pythonpath', CHECK_LOG=str(tmp_path / 'args'), CHECK_STATUS='0')
    return bash, lock, evidence, env


@pytest.mark.parametrize('exit_status', [0, 1, 2, 19])
def test_ci_scenario_lock_passes_paths_and_propagates_status(checker, tmp_path, exit_status):
    bash, lock, evidence, env = checker
    env['CHECK_STATUS'] = str(exit_status)
    result = subprocess.run([bash, str(SCRIPT), lock.name, evidence.name], cwd=tmp_path, env=env, capture_output=True)
    assert result.returncode == exit_status
    lines = (tmp_path / 'args').read_text().splitlines()
    assert lines == [str(tmp_path), f'{SCRIPT.parents[1] / "host"}:existing-pythonpath',
                     '-m', 'dlab.cli', 'scenario-lock-check', evidence.name, '--lock', lock.name]


@pytest.mark.parametrize('args', [[], ['missing.json', 'missing-dir']])
def test_ci_scenario_lock_rejects_missing_inputs(checker, tmp_path, args):
    bash, _, _, env = checker
    result = subprocess.run([bash, str(SCRIPT), *args], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert result.returncode == 2 and 'error:' in result.stderr
    assert not (tmp_path / 'args').exists()


def test_ci_scenario_lock_shell_syntax(checker):
    bash, _, _, _ = checker
    assert subprocess.run([bash, '-n', str(SCRIPT)]).returncode == 0

import os
import subprocess

import pytest

from test_session_generation import prepare


@pytest.mark.parametrize('expected', [False, True])
def test_wrapper_passes_opt_in_to_recorder(tmp_path, expected):
    args, env = prepare(tmp_path, 'wrapper')
    recorder = tmp_path / 'bin' / 'dlab-recorder'
    recorder.write_text(recorder.read_text().replace('#!/bin/sh\n', '#!/bin/sh\nprintf "%s\\n" "$@" > "$ARG_LOG"\n', 1))
    env['ARG_LOG'] = str(tmp_path / 'args')
    at = args.index('--')
    extra = ['--live'] + (['--components', 'sensor'] if expected else [])
    args[at:at] = extra
    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    seen = (tmp_path / 'args').read_text().splitlines()
    assert '--live' in seen
    assert ('--components' in seen) == expected


def test_self_test_cannot_enable_live_monitoring(tmp_path):
    args, env = prepare(tmp_path, 'wrapper')
    result = subprocess.run(['sh', args[1], '--live', '--self-test'], env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert 'cannot be combined' in result.stderr
    assert not (tmp_path / 'session').exists()

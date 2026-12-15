"""Verify the target runner propagates recorder failures using fake programs."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("recorder_exit", [0, 3, 4, 7])
def test_run_estop_propagates_recorder_exit(tmp_path, recorder_exit):
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in ("log-server", "estop-actuator", "estop-controller", "dlab-fault", "estop-sensor"):
        path = binaries / name
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)
    recorder = binaries / "dlab-recorder"
    recorder.write_text("""#!/bin/sh
while [ "$#" -gt 0 ]; do
  if [ "$1" = --ready ]; then shift; ready=$1; fi
  shift
done
trap 'exit "$MOCK_REC_RC"' TERM
: > "$ready"
while :; do sleep 0.05; done
""")
    recorder.chmod(0o755)
    # The runner uses fixed QNX paths. Relocate them to a test-owned temporary
    # directory without changing its control flow or exit handling.
    script = (ROOT / "scripts/run-estop.sh").read_text().replace("/tmp/dlab", str(tmp_path / "dlab"))
    local_script = tmp_path / "run-estop.sh"
    local_script.write_text(script)
    env = dict(os.environ, BIN=str(binaries), RECORD="1", TRIALS="1", PERIOD_MS="1",
               MOCK_REC_RC=str(recorder_exit), DLAB_SESSION=f"test{os.getpid()}")
    done = subprocess.run(["sh", str(local_script), "fixed"], env=env, capture_output=True, text=True, timeout=15)
    assert done.returncode == recorder_exit, done.stdout + done.stderr
    if recorder_exit:
        assert "do not use this recording" in done.stderr

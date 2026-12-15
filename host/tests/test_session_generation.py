"""Session creation must not reuse shell PIDs or continue without entropy."""

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def prepare(tmp_path, kind, od_mode=None):
    binaries = tmp_path / "bin"
    binaries.mkdir(parents=True)
    (binaries / "libdlab_preload.so").write_bytes(b"")
    for name in ("log-server", "estop-actuator", "estop-controller", "dlab-fault", "estop-sensor"):
        path = binaries / name
        path.write_text("#!/bin/sh\nexit 0\n")
        path.chmod(0o755)
    recorder = binaries / "dlab-recorder"
    recorder.write_text("""#!/bin/sh
printf '%s' "$DLAB_SESSION" > "$SESSION_LOG"
while [ "$#" -gt 0 ]; do
  if [ "$1" = --ready ]; then shift; ready=$1; fi
  shift
done
trap 'exit 0' TERM
: > "$ready"
while :; do sleep 0.05; done
""")
    recorder.chmod(0o755)
    if od_mode is not None:
        od = binaries / "od"
        od.write_text("""#!/bin/sh
: > "$OD_MARKER"
case "$MOCK_OD" in
  fail) exit 1 ;;
  short) printf '  01 02'; exit 0 ;;
  invalid) printf '  01 23 45 67 89 ab cd gg'; exit 0 ;;
esac
exit 1
""")
        od.chmod(0o755)
    env = dict(os.environ, DLAB=str(binaries), BIN=str(binaries), RECORD="1", TRIALS="1", PERIOD_MS="1",
               SESSION_LOG=str(tmp_path / "session"), OD_MARKER=str(tmp_path / "od-called"),
               PATH=str(binaries) + os.pathsep + os.environ.get("PATH", ""))
    env.pop("DLAB_SESSION", None)
    if od_mode is not None:
        env["MOCK_OD"] = od_mode
    original = ROOT / "scripts" / ("dlab-record.sh" if kind == "wrapper" else "run-estop.sh")
    script = tmp_path / original.name
    script.write_text(original.read_text().replace("/tmp/dlab", str(tmp_path / "dlab")))
    args = (["sh", str(script), "-o", str(tmp_path / "run.dlr"), "--", "/bin/true"]
            if kind == "wrapper" else ["sh", str(script), "fixed"])
    return args, env


@pytest.mark.parametrize("kind", ["wrapper", "estop"])
def test_automatic_session_uses_randomness(kind, tmp_path):
    values = []
    for i in range(2):
        run_dir = tmp_path / str(i)
        run_dir.mkdir()
        args, env = prepare(run_dir, kind)
        done = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
        assert done.returncode == 0, done.stdout + done.stderr
        session = (run_dir / "session").read_text()
        assert re.fullmatch(r"[0-9a-f]{16}", session)
        values.append(session)
    assert values[0] != values[1]


@pytest.mark.parametrize("kind", ["wrapper", "estop"])
@pytest.mark.parametrize("mode", ["fail", "short", "invalid"])
def test_entropy_failure_prevents_recording(kind, mode, tmp_path):
    args, env = prepare(tmp_path, kind, mode)
    done = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
    assert done.returncode != 0
    assert "cannot generate a recording session" in done.stderr
    assert (tmp_path / "od-called").exists()
    assert not (tmp_path / "session").exists()


@pytest.mark.parametrize("kind", ["wrapper", "estop"])
@pytest.mark.parametrize("session", ["explicit_1", ""])
def test_explicit_session_is_preserved_without_accessing_entropy(kind, session, tmp_path):
    args, env = prepare(tmp_path, kind, "fail")
    env["DLAB_SESSION"] = session
    done = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "session").read_text() == session
    assert not (tmp_path / "od-called").exists()


def test_unrecorded_estop_does_not_require_entropy(tmp_path):
    args, env = prepare(tmp_path, "estop", "fail")
    env["RECORD"] = "0"
    done = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
    assert done.returncode == 0, done.stdout + done.stderr
    assert not (tmp_path / "od-called").exists()

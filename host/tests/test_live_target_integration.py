"""Cross-process test of the Linux QNX-stub recorder and live host reader."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time

import pytest

from dlab.live_monitor import LiveMonitor
from dlab.recording import inspect, load_recording
from test_replay import host_tools  # noqa: F401 (build fixture)


@pytest.mark.skipif(os.name == "nt", reason="target stub process test runs on Linux")
def test_recorder_sidecar_and_sample_drive_live_analytics(tmp_path, host_tools):
    session = f"b{os.getpid():x}{time.monotonic_ns() % 100000:x}"[-16:]
    component = f"liveprobe{os.getpid()}"
    recording = tmp_path / "live-recording.dlr"
    status = tmp_path / "live-recording.dlr.live.json"
    ready = tmp_path / "ready"
    env = dict(os.environ, DLAB_SESSION=session)
    recorder = subprocess.Popen([str(host_tools / "dlab-recorder"), "--components", component,
                                 "--live", "--out", str(recording), "--ready", str(ready)],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    producer = None
    try:
        deadline = time.monotonic() + 8
        while not ready.exists():
            assert recorder.poll() is None and time.monotonic() < deadline, "recorder not ready"
            time.sleep(0.05)
        (tmp_path / "live-deadlines.toml").write_text(f'''[[deadline]]
name = "call"
budget_us = 1000000
pair = "call"
[deadline.start]
component = "{component}"
event = "send"
''')
        producer = subprocess.Popen([str(host_tools / "ring_producer"), component, "100", "1", "50000"],
                                    env=dict(env, DLAB_RECORD="1"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        monitor = LiveMonitor(tmp_path)
        end = time.monotonic() + 12
        observed = None
        while time.monotonic() < end:
            if status.is_file():
                try:
                    snapshot = json.loads(status.read_text(encoding="utf-8"))
                    (tmp_path / "live-status.json").write_text(json.dumps(snapshot), encoding="utf-8")
                    observed = monitor.read()
                    if (observed["state"] == "recording" and (observed["events"] or 0) > 0
                            and (observed["responses"] or 0) > 0):
                        break
                except (OSError, ValueError):
                    pass
            time.sleep(0.2)
        assert observed and observed["state"] == "recording", observed
        assert observed["source"] == "linux-test-build"
        assert observed["events"] > 0 and observed["responses"] > 0 and observed["provisional"]
        assert not observed["final_result_available"]
        assert producer.wait(timeout=12) == 0
        producer = None
        recorder.send_signal(signal.SIGTERM)
        _, stderr = recorder.communicate(timeout=8)
        assert recorder.returncode == 0, stderr
        assert inspect(load_recording(recording)).complete
    finally:
        if producer and producer.poll() is None:
            producer.kill()
            producer.wait(timeout=5)
        if recorder.poll() is None:
            recorder.terminate()
            recorder.communicate(timeout=8)

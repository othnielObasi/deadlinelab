import base64
import json
import threading
import urllib.error
import urllib.request

import pytest

from dlab.live_monitor import LiveMonitor, MAX_SAMPLE_BYTES
from dlab.serve import make_server
from dlab.web_auth import create_credentials


DEADLINE = '''[[deadline]]
name = "response"
budget_us = 1000
pair = "order"
[deadline.start]
component = "sensor"
event = "send"
type = 4097
[deadline.end]
component = "actuator"
event = "receive"
type = 4099
'''


def status(seq=1, **changes):
    value = {"kind": "recording-live-status", "version": 1, "source": "linux-test-build",
             "state": "recording", "label": "live-test", "session": "abc123", "started_at": 1000,
             "updated_at": 2000 + seq * 1000, "sequence": seq, "events": 4, "dropped": 0,
             "queued": 0, "coverage": "expected", "discovery_incomplete": False, "output_error": False,
             "components": [{"name": "sensor", "events": 2, "dropped": 0, "queued": 0, "opened": True},
                            {"name": "actuator", "events": 2, "dropped": 0, "queued": 0, "opened": True}],
             "provisional": True}
    value.update(changes)
    return value


def relay(state, session="abc123", detail=""):
    return {"kind": "recording-live-relay", "version": 1, "state": state, "session": session,
            "updated_at": 5000, "tail_truncated": False, "detail": detail}


def event(component, kind, seq, timestamp, payload):
    return {"c": component, "seq": seq, "t": timestamp, "pid": 1, "tid": 1, "k": kind,
            "id": 1, "st": 0, "len": len(payload), "full": len(payload), "p": payload.hex()}


def data(root, *, session="abc123", trailer=b""):
    meta = {"meta": {"kind": "recording", "version": 2, "source": "linux-test-build", "label": "live-test",
                     "session": session, "cycles_per_sec": 1_000_000, "components": []}}
    rows = [event("sensor", "send", 0, 1000, bytes.fromhex("0110")),
            event("actuator", "receive", 0, 1500, bytes.fromhex("0310")),
            event("sensor", "send", 1, 3000, bytes.fromhex("0110")),
            event("actuator", "receive", 1, 4500, bytes.fromhex("0310"))]
    (root / "live-status.json").write_text(json.dumps(status()), encoding="utf-8")
    (root / "live-deadlines.toml").write_text(DEADLINE, encoding="utf-8")
    (root / "live-recording.dlr").write_bytes(b"\n".join(json.dumps(x).encode() for x in [meta, *rows]) + b"\n" + trailer)


def test_snapshot_is_provisional_and_freshness_requires_advancing_sequence(tmp_path):
    data(tmp_path, trailer=b'{"partial"')
    clock = [0.0]
    monitor = LiveMonitor(tmp_path, clock=lambda: clock[0])
    first = monitor.read()
    assert first["state"] == "stale" and first["provisional"]
    assert first["responses"] == 2 and first["misses"] == 1
    assert first["deadlines"][0]["p50_us"] == 1000
    assert first["deadlines"][0]["unanswered"] is None
    assert not first["final_result_available"]
    assert "bounded sample" in first["coverage"]
    (tmp_path / "live-status.json").write_text(json.dumps(status(2)))
    clock[0] = 3
    assert monitor.read()["state"] == "recording"
    clock[0] = 14
    assert monitor.read()["state"] == "stale"
    (tmp_path / "live-status.json").write_text(json.dumps(status(1)))
    assert monitor.read()["state"] == "error"


def test_session_mismatch_and_bad_or_missing_input_never_look_like_results(tmp_path):
    data(tmp_path, session="different")
    monitor = LiveMonitor(tmp_path)
    result = monitor.read()
    assert result["responses"] is None and "does not match" in result["analytics_error"]
    (tmp_path / "live-status.json").write_text('{"kind":"recording-live-status","kind":"other"}')
    assert monitor.read()["state"] == "error"
    (tmp_path / "live-status.json").unlink()
    (tmp_path / "live-relay.json").write_text(json.dumps(relay("error", None, "transport failed")))
    assert monitor.read()["state"] == "error"


def test_unknown_loss_and_finished_are_never_a_final_verdict(tmp_path):
    data(tmp_path)
    value = status(dropped=None, queued=None, discovery_incomplete=True, state="stopped")
    (tmp_path / "live-status.json").write_text(json.dumps(value))
    (tmp_path / "live-relay.json").write_text(json.dumps(relay("finished", detail="done")))
    result = LiveMonitor(tmp_path).read()
    assert result["state"] == "finished" and result["loss_state"] == "unknown"
    assert result["dropped"] is None and result["queued"] is None
    assert not result["final_result_available"] and result["provisional"]


def test_output_failure_or_an_unopened_component_is_never_reported_loss_free(tmp_path):
    data(tmp_path)
    incomplete = status()
    incomplete["components"][1]["opened"] = False
    (tmp_path / "live-status.json").write_text(json.dumps(incomplete))
    assert LiveMonitor(tmp_path).read()["loss_state"] == "unknown"
    incomplete["output_error"] = True
    (tmp_path / "live-status.json").write_text(json.dumps(incomplete))
    result = LiveMonitor(tmp_path).read()
    assert result["state"] == "error" and result["loss_state"] == "unknown"
    incomplete["dropped"] = 5
    (tmp_path / "live-status.json").write_text(json.dumps(incomplete))
    assert LiveMonitor(tmp_path).read()["loss_state"] == "loss-detected"


def test_relay_termination_never_implies_the_recorder_stopped(tmp_path):
    data(tmp_path)
    (tmp_path / "live-relay.json").write_text(json.dumps(relay("finished")))
    result = LiveMonitor(tmp_path).read()
    assert result["state"] == "stale" and "not confirmed" in result["error"]
    value = status(state="stopped")
    (tmp_path / "live-status.json").write_text(json.dumps(value))
    (tmp_path / "live-relay.json").write_text(json.dumps(relay("finished", session="other")))
    result = LiveMonitor(tmp_path).read()
    assert result["state"] == "stale" and "do not match" in result["error"]


def test_invalid_sample_integers_or_clock_fail_closed(tmp_path):
    data(tmp_path)
    path = tmp_path / "live-recording.dlr"
    lines = path.read_text().splitlines()
    header = json.loads(lines[0])
    header["meta"]["cycles_per_sec"] = 10**400
    lines[0] = json.dumps(header)
    path.write_text("\n".join(lines) + "\n")
    result = LiveMonitor(tmp_path).read()
    assert result["responses"] is None and "clock" in result["analytics_error"]


def test_tail_analysis_is_bounded_and_does_not_claim_lifetime_totals(tmp_path):
    data(tmp_path)
    path = tmp_path / "live-recording.dlr"
    original = path.read_bytes()
    first, remainder = original.split(b"\n", 1)
    filler = json.dumps(event("irrelevant", "mark", 1, 2, b"")) .encode() + b"\n"
    path.write_bytes(first + b"\n" + filler * (MAX_SAMPLE_BYTES // len(filler) + 1) + remainder)
    result = LiveMonitor(tmp_path).read()
    assert result["responses"] is None and result["misses"] is None
    assert "truncat" in result["deadlines"][0]["error"].lower()
    assert "bounded sample" in result["coverage"]


def test_device_path_deadline_is_unavailable_when_history_may_be_missing(tmp_path):
    data(tmp_path)
    (tmp_path / "live-deadlines.toml").write_text('''[[deadline]]
name = "read"
budget_us = 1000
pair = "call"
[deadline.start]
component = "sensor"
event = "send"
io = "read"
path = "/dev/hd0"
''')
    result = LiveMonitor(tmp_path).read()
    assert result["responses"] is None
    assert "history" in result["deadlines"][0]["error"]


def test_live_endpoint_is_authenticated_like_other_routes(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    data(runs)
    page = tmp_path / "index.html"
    page.write_text('<meta name="dlab-mode" content="auto"><script></script>')
    auth = tmp_path / "auth.json"
    create_credentials(auth, "engineer", "a suitably long password")
    server = make_server(runs, "127.0.0.1", 0, page, auth_file=auth)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/live"
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(url, timeout=5)
        assert caught.value.code == 401
        token = base64.b64encode(b"engineer:a suitably long password").decode()
        request = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})
        with urllib.request.urlopen(request, timeout=5) as response:
            body = json.load(response)
        assert body["provisional"] and body["responses"] == 2
    finally:
        server.shutdown()
        thread.join()
        server.server_close()

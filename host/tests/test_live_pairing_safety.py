import json

import pytest

from dlab.live_monitor import LiveMonitor
from test_live_monitor import DEADLINE, data, event, relay, status
from test_live_analytics_upgrade import store_recording


def truncated_relay(tmp_path):
    value = relay("connected")
    value["tail_truncated"] = True
    (tmp_path / "live-relay.json").write_text(json.dumps(value))


def assert_unavailable(result, term):
    assert result["analytics_error"] is None
    row = result["deadlines"][0]
    assert term in row["error"].lower()
    assert row["responses"] is None and row["misses"] is None
    assert row["p50_us"] is None and row["p99_us"] is None
    assert row["points"] == [] and row["points_total"] is None


@pytest.mark.parametrize("pair", ["order", "id"])
def test_relay_truncated_tail_never_pairs_wrong_start_to_later_end(tmp_path, pair):
    data(tmp_path)
    spec = DEADLINE.replace('pair = "order"', f'pair = "{pair}"')
    if pair == "id":
        spec += '\n[deadline.id]\noffset = 2\nsize = 1\n'
    (tmp_path / "live-deadlines.toml").write_text(spec)
    rows = [event("sensor", "send", 0, 1000, bytes.fromhex("011001")),
            event("sensor", "send", 1, 2000, bytes.fromhex("011001")),
            event("actuator", "receive", 0, 3000, bytes.fromhex("031001"))]
    store_recording(tmp_path, rows)
    truncated_relay(tmp_path)
    assert_unavailable(LiveMonitor(tmp_path).read(), "truncat")


@pytest.mark.parametrize("limit", ["bytes", "events"])
def test_local_sample_cutoff_suppresses_order_pairing(tmp_path, monkeypatch, limit):
    data(tmp_path)
    if limit == "events":
        monkeypatch.setattr("dlab.live_monitor.MAX_EVENTS", 3)
    else:
        monkeypatch.setattr("dlab.live_monitor.MAX_SAMPLE_BYTES", 250)
    assert_unavailable(LiveMonitor(tmp_path).read(), "truncat")


@pytest.mark.parametrize("dropped", [None, 1])
def test_unknown_or_observed_loss_suppresses_metrics(tmp_path, dropped):
    data(tmp_path)
    (tmp_path / "live-status.json").write_text(json.dumps(status(dropped=dropped)))
    assert_unavailable(LiveMonitor(tmp_path).read(), "loss")


@pytest.mark.parametrize("mode", ["gap", "duplicate", "missing-prefix"])
def test_matching_component_sequence_is_contiguous(tmp_path, mode):
    data(tmp_path)
    sensor_seq = {"gap": (0, 2), "duplicate": (0, 0), "missing-prefix": (5, 6)}[mode]
    rows = [event("sensor", "send", sensor_seq[0], 1000, bytes.fromhex("0110")),
            event("actuator", "receive", 0, 1500, bytes.fromhex("0310")),
            event("sensor", "send", sensor_seq[1], 3000, bytes.fromhex("0110")),
            event("actuator", "receive", 1, 4500, bytes.fromhex("0310"))]
    store_recording(tmp_path, rows)
    assert_unavailable(LiveMonitor(tmp_path).read(), "sequence")


@pytest.mark.parametrize("mode", ["absent", "unopened", "unknown-drops", "discovery-incomplete", "output-error"])
def test_missing_relevant_coverage_or_recorder_error_suppresses_metrics(tmp_path, mode):
    data(tmp_path)
    current = status()
    if mode == "absent":
        current["components"].pop()
    elif mode == "unopened":
        current["components"][1]["opened"] = False
    elif mode == "unknown-drops":
        current["components"][1]["dropped"] = None
    elif mode == "discovery-incomplete":
        current["discovery_incomplete"] = True
    else:
        current["output_error"] = True
    (tmp_path / "live-status.json").write_text(json.dumps(current))
    assert_unavailable(LiveMonitor(tmp_path).read(), {"absent": "component", "unopened": "component",
        "unknown-drops": "loss", "discovery-incomplete": "discovery", "output-error": "output"}[mode])


def test_call_pairing_stays_available_after_cutoff_when_thread_and_component_sequence_are_intact(tmp_path):
    data(tmp_path)
    (tmp_path / "live-deadlines.toml").write_text('''[[deadline]]
name = "call"
budget_us = 1000
pair = "call"
[deadline.start]
component = "sensor"
event = "send"
type = 4097
''')
    rows = [event("sensor", "send", 30, 1000, bytes.fromhex("0110")),
            event("sensor", "send_done", 31, 1500, b"")]
    store_recording(tmp_path, rows)
    truncated_relay(tmp_path)
    row = LiveMonitor(tmp_path).read()["deadlines"][0]
    assert row["error"] is None and row["responses"] == 1
    assert "truncat" in row["pairing_caution"].lower()


def test_clean_discovery_with_relevant_components_still_shows_provisional_pairs(tmp_path):
    data(tmp_path)
    (tmp_path / "live-status.json").write_text(json.dumps(status(coverage="discovery")))
    result = LiveMonitor(tmp_path).read()
    assert result["provisional"] and result["deadlines"][0]["responses"] == 2


def test_relay_session_mismatch_never_returns_metrics(tmp_path):
    data(tmp_path)
    (tmp_path / "live-relay.json").write_text(json.dumps(relay("connected", session="another")))
    assert_unavailable(LiveMonitor(tmp_path).read(), "relay")

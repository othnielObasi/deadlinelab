import json

from dlab.live_monitor import LiveMonitor

from test_live_monitor import DEADLINE, data, event


def store_recording(root, rows, *, cps=1_000_000):
    meta = {"meta": {"kind": "recording", "version": 2, "source": "linux-test-build", "label": "live-test",
                     "session": "abc123", "cycles_per_sec": cps, "components": []}}
    content = b"\n".join(json.dumps(x, separators=(",", ":")).encode() for x in [meta, *rows]) + b"\n"
    (root / "live-recording.dlr").write_bytes(content)


def test_sample_over_event_limit_keeps_latest_and_marks_truncation(tmp_path, monkeypatch):
    data(tmp_path)
    monkeypatch.setattr("dlab.live_monitor.MAX_EVENTS", 100)
    filler = event("other", "mark", 0, 1, b"")
    rows = [filler] * 104 + [
        event("sensor", "send", 0, 1000, bytes.fromhex("0110")),
        event("actuator", "receive", 0, 1500, bytes.fromhex("0310")),
        event("sensor", "send", 1, 3000, bytes.fromhex("0110")),
        event("actuator", "receive", 1, 4500, bytes.fromhex("0310"))]
    store_recording(tmp_path, rows)
    observed = LiveMonitor(tmp_path).read()
    assert observed["analytics_error"] is None
    row = observed["deadlines"][0]
    assert row["responses"] is None and row["misses"] is None
    assert "truncat" in row["error"].lower()
    assert row["sample_events"] == 100 and row["sample_event_limit_truncated"]


def test_points_use_retained_sample_origin_and_include_small_sample_warning(tmp_path):
    data(tmp_path)
    row = LiveMonitor(tmp_path).read()["deadlines"][0]
    assert row["points_mode"] == "all" and row["points_total"] == 2
    assert row["sample_events"] == 4 and row["sample_span_us"] == 3500
    assert row["points"] == [{"t_us": 0, "response_us": 500, "late": False},
                             {"t_us": 2000, "response_us": 1500, "late": True}]
    assert "small" in row["p99_caution"].lower()
    assert row["unanswered"] is None and row["in_flight"] is None


def test_downsampling_retains_global_peak_and_original_counts(tmp_path):
    data(tmp_path)
    rows = []
    for i in range(600):
        t = i * 5000 + 1
        duration = 3000 if i == 423 else (1500 if i % 7 == 0 else 100)
        rows.extend([event("sensor", "send", i, t, bytes.fromhex("0110")),
                     event("actuator", "receive", i, t + duration, bytes.fromhex("0310"))])
    store_recording(tmp_path, rows)
    row = LiveMonitor(tmp_path).read()["deadlines"][0]
    assert row["responses"] == row["points_total"] == 600
    assert row["misses"] == sum(i % 7 == 0 or i == 423 for i in range(600))
    assert row["points_mode"] == "bucket_max" and 0 < len(row["points"]) <= 300
    assert max(point["response_us"] for point in row["points"]) == 3000
    assert [point["t_us"] for point in row["points"]] == sorted(point["t_us"] for point in row["points"])


def test_chart_preserves_submicrosecond_boundary_and_large_clock_value(tmp_path):
    data(tmp_path)
    (tmp_path / "live-deadlines.toml").write_text(DEADLINE.replace("budget_us = 1000", "budget_us = 1"))
    start = 2**62
    store_recording(tmp_path, [event("sensor", "send", 0, start, bytes.fromhex("0110")),
                              event("actuator", "receive", 0, start + 1001, bytes.fromhex("0310"))],
                    cps=1_000_000_000)
    row = LiveMonitor(tmp_path).read()["deadlines"][0]
    assert row["points"] == [{"t_us": 0, "response_us": 1.001, "late": True}]
    assert row["p99_us"] == 1.001 and row["misses"] == 1

import json

from dlab.live_monitor import LiveMonitor
from test_live_monitor import DEADLINE, data, event, status
from test_live_analytics_upgrade import store_recording


def configure(tmp_path):
    data(tmp_path)
    spec = DEADLINE.replace('component = "sensor"', 'component = "a"').replace('component = "actuator"', 'component = "z"')
    (tmp_path / "live-deadlines.toml").write_text(spec)
    current = status()
    current["components"][0]["name"] = "a"
    current["components"][1]["name"] = "z"
    (tmp_path / "live-status.json").write_text(json.dumps(current))


def record_durations(tmp_path, durations):
    rows = []
    for index, duration in enumerate(durations):
        tick = index * 10000 + 100
        rows.extend([event("a", "send", index, tick, bytes.fromhex("0110")),
                     event("z", "receive", index, tick + duration, bytes.fromhex("0310"))])
    store_recording(tmp_path, rows)


def test_histogram_partitions_zero_and_every_inclusive_threshold(tmp_path):
    configure(tmp_path)
    durations = [0, 249, 250, 251, 499, 500, 501, 749, 750, 751, 999, 1000,
                 1001, 1249, 1250, 1251, 1499, 1500, 1501, 1999, 2000, 2001]
    record_durations(tmp_path, durations)
    row = LiveMonitor(tmp_path).read()["deadlines"][0]
    hist = row["histogram"]
    assert hist["basis"] == "deadline_fraction" and hist["total"] == len(durations)
    assert [b["upper_fraction"] for b in hist["buckets"]] == [.25, .5, .75, 1, 1.25, 1.5, 2, None]
    assert [b["count"] for b in hist["buckets"]] == [3, 3, 3, 3, 3, 3, 3, 1]
    assert row["misses"] == sum(b["count"] for b in hist["buckets"][4:]) == 10


def test_histogram_uses_all_responses_not_only_downsampled_maxima(tmp_path):
    configure(tmp_path)
    record_durations(tmp_path, [100, 1500] * 300)
    row = LiveMonitor(tmp_path).read()["deadlines"][0]
    assert row["points_mode"] == "bucket_max" and len(row["points"]) == 300
    assert all(p["response_us"] == 1500 for p in row["points"])
    hist = row["histogram"]
    assert hist["total"] == 600 and [b["count"] for b in hist["buckets"]] == [300, 0, 0, 0, 0, 300, 0, 0]


def test_histogram_is_unknown_on_loss_and_empty_for_no_completed_responses(tmp_path):
    configure(tmp_path)
    store_recording(tmp_path, [event("a", "send", 0, 100, bytes.fromhex("0110"))])
    clean = LiveMonitor(tmp_path).read()["deadlines"][0]
    assert clean["histogram"]["total"] == 0 and all(b["count"] == 0 for b in clean["histogram"]["buckets"])
    current = json.loads((tmp_path / "live-status.json").read_text())
    current["dropped"] = 1
    (tmp_path / "live-status.json").write_text(json.dumps(current))
    lost = LiveMonitor(tmp_path).read()["deadlines"][0]
    assert lost["error"] and lost["histogram"] is None

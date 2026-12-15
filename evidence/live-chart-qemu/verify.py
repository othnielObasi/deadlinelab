"""Verify selected live chart observations against their full QNX recording.

Run from the repository root: python evidence/live-chart-qemu/verify.py
The test workload emits one mark stream, where each adjacent pair is one
configured deadline measurement. This verifier recomputes that stream directly
from the complete target recording, independently of the live chart code.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
import tarfile
import tomllib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "host"))
from dlab.recording import inspect, load_recording


def require(condition, message):
    if not condition:
        raise ValueError(message)


def close(actual, expected, message):
    require(type(actual) in (int, float) and math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-9), message)


def percentile(values, fraction):
    values = sorted(values)
    position = (len(values) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def verify(folder: Path) -> None:
    archive_path = ROOT / "evidence" / "live-recorder-qemu" / "source.tar.gz"
    archive_digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    require(archive_digest == (folder / "source-archive.sha256").read_text(encoding="utf-8").strip(),
            "referenced source archive hash differs")
    with tarfile.open(archive_path, "r:gz") as archive:
        original = archive.extractfile("native-producer.c").read().decode("utf-8")
    require(original.count("i < 200") == 1
            and (folder / "producer.c").read_text(encoding="utf-8") == original.replace("i < 200", "i < 1000"),
            "reconstructed producer differs from the documented loop-bound transformation")
    spec = tomllib.loads((folder / "live-deadlines.toml").read_text(encoding="utf-8"))["deadline"]
    require(len(spec) == 1, "expected one deadline")
    config = spec[0]
    expected_marker = {"component": "live-native", "event": "mark", "code": 77}
    require(config["pair"] == "order" and config["start"] == expected_marker and config["end"] == expected_marker,
            "unexpected deadline configuration")
    recording = load_recording(folder / "original.dlr")
    require(inspect(recording).complete, "the full recording is incomplete")
    require(recording.meta.get("source") == "qnx-target", "recording is not QNX-origin")
    require(len(recording.events) == 1000, "expected 1,000 recorded events")
    status = json.loads((folder / "live-status.json").read_text(encoding="utf-8"))
    relay = json.loads((folder / "live-relay.json").read_text(encoding="utf-8"))
    require(status.get("kind") == "recording-live-status" and status.get("state") == "stopped"
            and status.get("source") == recording.meta["source"]
            and status.get("session") == recording.meta["session"]
            and status.get("label") == recording.meta["label"] and status.get("events") == len(recording.events)
            and status.get("provisional") is True, "final recorder sidecar does not bind to the recording")
    require(relay.get("kind") == "recording-live-relay" and relay.get("state") == "finished"
            and relay.get("session") == recording.meta["session"] and relay.get("tail_truncated") is False,
            "final relay sidecar does not bind to the recording")
    events = recording.events
    require(all(e.component == "live-native" and e.kind == "mark" and e.id == 77 for e in events),
            "recording contains unexpected events")
    require([e.seq for e in events] == list(range(len(events))), "event sequence is not complete")
    require(all(a.t <= b.t for a, b in zip(events, events[1:])), "event timestamps are out of order")
    derived = json.loads((folder / "derived-histogram.json").read_text(encoding="utf-8"))
    require(derived.get("kind") == "derived-live-histogram" and derived.get("version") == 1
            and derived.get("derivation") == "offline-from-archived-complete-recording"
            and derived.get("recording") == "original.dlr" and derived.get("deadline") == config["name"]
            and derived.get("source") == recording.meta["source"]
            and derived.get("session") == recording.meta["session"]
            and derived.get("label") == recording.meta["label"], "derived histogram provenance differs")
    fractions = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
    counts = [0] * 8
    for start, end in zip(events, events[1:]):
        response = (end.t - start.t) * 1e6 / float(recording.meta["cycles_per_sec"])
        for index, upper in enumerate(fractions):
            if response <= config["budget_us"] * upper:
                counts[index] += 1
                break
        else:
            counts[-1] += 1
    expected = [{"upper_fraction": upper, "count": count}
                for upper, count in zip((*fractions, None), counts)]
    histogram = derived.get("histogram")
    require(isinstance(histogram, dict) and histogram.get("basis") == "deadline_fraction"
            and type(histogram.get("total")) is int and histogram["total"] == len(events) - 1
            and histogram.get("buckets") == expected, "derived histogram differs from the raw recording")
    snapshots = json.loads((folder / "observations.json").read_text(encoding="utf-8"))
    require(len(snapshots) == 3, "expected first, middle and final snapshots")
    require([s["state"] for s in snapshots] == ["recording", "recording", "finished"],
            "unexpected observed states")
    final = snapshots[-1]
    require(final["events"] == status["events"] and final["updated_at"] == status["updated_at"]
            and final["dropped"] == status["dropped"] and final["queued"] == status["queued"]
            and final["relay_state"] == relay["state"] and final["relay_updated_at"] == relay["updated_at"],
            "final observation does not match the retained sidecars")
    previous_count = 0
    cps = float(recording.meta["cycles_per_sec"])
    for i, snapshot in enumerate(snapshots):
        where = f"snapshot {i + 1}"
        require(snapshot["source"] == recording.meta["source"] and snapshot["session"] == recording.meta["session"]
                and snapshot["label"] == recording.meta["label"], f"{where}: source/session/label mismatch")
        require(snapshot["provisional"] is True and snapshot["final_result_available"] is False,
                f"{where}: live data presented as final")
        require(not snapshot.get("tail_truncated") and not snapshot["analytics_error"], f"{where}: incomplete sample")
        require(len(snapshot["deadlines"]) == 1, f"{where}: unexpected deadlines")
        row = snapshot["deadlines"][0]
        require(row["name"] == config["name"] and row["budget_us"] == config["budget_us"],
                f"{where}: deadline mismatch")
        require(not row["error"] and not row["sample_bytes_truncated"] and not row["sample_event_limit_truncated"],
                f"{where}: invalid or truncated chart")
        n = row["sample_events"]
        require(type(n) is int and previous_count < n <= len(events), f"{where}: bad sample count")
        previous_count = n
        sample = events[:n]
        origin = sample[0].t
        points = [{"t_us": (start.t - origin) * 1e6 / cps,
                   "response_us": (end.t - start.t) * 1e6 / cps,
                   "late": (end.t - start.t) * 1e6 / cps > config["budget_us"]}
                  for start, end in zip(sample, sample[1:])]
        responses = [p["response_us"] for p in points]
        require(row["responses"] == row["points_total"] == snapshot["responses"] == len(points),
                f"{where}: response count differs")
        require(row["misses"] == snapshot["misses"] == sum(p["late"] for p in points), f"{where}: miss count differs")
        close(row["sample_span_us"], (sample[-1].t - origin) * 1e6 / cps, f"{where}: sample span differs")
        close(row["p50_us"], percentile(responses, 0.50), f"{where}: p50 differs")
        close(row["p99_us"], percentile(responses, 0.99), f"{where}: p99 differs")
        if len(points) <= 300:
            expected, mode = points, "all"
        else:
            expected, mode = [None] * 300, "bucket_max"
            for index, point in enumerate(points):
                bucket = index * 300 // len(points)
                if expected[bucket] is None or point["response_us"] > expected[bucket]["response_us"]:
                    expected[bucket] = point
        require(row["points_mode"] == mode and len(row["points"]) == len(expected), f"{where}: chart mode/count differs")
        for j, (actual, wanted) in enumerate(zip(row["points"], expected)):
            close(actual["t_us"], wanted["t_us"], f"{where}: point {j} time differs")
            close(actual["response_us"], wanted["response_us"], f"{where}: point {j} response differs")
            require(actual["late"] is wanted["late"], f"{where}: point {j} miss differs")
        close(max(p["response_us"] for p in row["points"]), max(responses), f"{where}: maximum was not preserved")
    require(previous_count == len(events), "final sample does not cover all events")


if __name__ == "__main__":
    verify(Path(__file__).resolve().parent)
    print("QNX live chart evidence: all three snapshots recompute from the full recording")

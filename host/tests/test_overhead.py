import json

import pytest

from dlab.overhead import evaluate


def make_result(path, values, source="linux-test-build"):
    lines = [{"meta": {"deadline_us": 100, "cycles_per_sec": 1000000, "source": source}}]
    lines += [{"trial": i, "t_signal": 0, "t_arrive": v, "miss": v > 100} for i, v in enumerate(values)]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")


def make_recording(path, dropped=0):
    lines = [{"meta": {"kind": "recording", "version": 1, "source": "linux-test-build",
                         "cycles_per_sec": 1000000, "components": ["sender"]}},
             {"c": "sender", "seq": 0, "t": 1, "pid": 1, "tid": 1, "k": "send",
              "id": 1, "st": 0, "len": 2, "full": 2, "p": "0100"},
             {"summary": {"sender": {"events": 1, "dropped": dropped, "unread": 0, "opened": True}}}]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")


def build_manifest(tmp_path):
    pairs = []
    for i in range(2):
        base, after, rec = f"base-{i}.jsonl", f"after-{i}.jsonl", f"capture-{i}.dlr"
        make_result(tmp_path / base, [10, 20])
        make_result(tmp_path / after, [15, 25])
        make_recording(tmp_path / rec)
        pairs.append({"order": "baseline-first" if i == 0 else "recorded-first",
                      "baseline": base, "recorded": after, "recording": rec})
    manifest = {"version": 1, "application": "fixture", "target": "test stub", "revision": "test", "pairs": pairs}
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path, manifest


def test_paired_observations_and_source_are_preserved(tmp_path):
    path, _ = build_manifest(tmp_path)
    report = evaluate(path)
    assert report["source"] == "linux-test-build"
    assert report["median_delta_p50_us"] == pytest.approx(5)
    assert report["median_delta_p99_us"] == pytest.approx(5)
    assert report["pairs"][0]["recorded"]["samples"] == 2
    assert "not a general or causal" in report["interpretation"]


def test_incomplete_recordings_and_reused_files_are_rejected(tmp_path):
    path, manifest = build_manifest(tmp_path)
    make_recording(tmp_path / "capture-0.dlr", dropped=1)
    with pytest.raises(ValueError, match="recording incomplete"):
        evaluate(path)
    make_recording(tmp_path / "capture-0.dlr")
    manifest["pairs"][1]["baseline"] = manifest["pairs"][0]["baseline"]
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="reused"):
        evaluate(path)


def test_different_sources_are_not_combined(tmp_path):
    path, _ = build_manifest(tmp_path)
    make_result(tmp_path / "after-0.jsonl", [15, 25], source="qnx-target")
    with pytest.raises(ValueError, match="source mismatch"):
        evaluate(path)
